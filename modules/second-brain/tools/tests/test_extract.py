from pathlib import Path

import pymupdf
import pytest

from second_brain import article, extract, pdf
from second_brain.common import Fetched


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(url):
        raise AssertionError(f"test tried to reach the network: {url}")

    for mod in (extract, article, pdf):
        for name in ("fetch", "content_type"):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, refuse)


def _pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "hello pdf " * 20)
    return doc.tobytes()


def _serve(monkeypatch, body: bytes, content_type: str, encoding: str | None = None):
    def fake_fetch(url):
        return Fetched(body=body, content_type=content_type, final_url=url, encoding=encoding)

    monkeypatch.setattr(article, "fetch", fake_fetch)
    monkeypatch.setattr(pdf, "fetch", fake_fetch)


@pytest.mark.parametrize(
    ("source", "kind"),
    [
        ("https://www.youtube.com/watch?v=fE0W9UGzZzk", "video"),
        ("https://youtu.be/fE0W9UGzZzk", "video"),
        ("https://m.youtube.com/watch?v=fE0W9UGzZzk", "video"),
        ("https://arxiv.org/pdf/1706.03762.pdf", "pdf"),
        ("/var/lib/hermes/.hermes/cache/documents/paper.PDF", "pdf"),
        ("/var/lib/hermes/.hermes/cache/documents/notes.md", "text"),
    ],
)
def test_detect_kind(source, kind):
    assert extract.detect_kind(source) == kind


def test_detect_kind_sniffs_content_type(monkeypatch):
    monkeypatch.setattr(extract, "content_type", lambda url: "application/pdf")
    assert extract.detect_kind("https://example.com/download?id=7") == "pdf"
    monkeypatch.setattr(extract, "content_type", lambda url: "text/html; charset=utf-8")
    assert extract.detect_kind("https://example.com/post") == "article"


def test_extract_saves_the_full_text_outside_the_vault(monkeypatch, cfg):
    monkeypatch.setattr(extract, "content_type", lambda url: "text/html")
    monkeypatch.setattr(
        extract.article,
        "extract_article",
        lambda url: {"title": "T", "text": "body text", "meta": {"type": "article", "source_url": "https://ex.com/a"}},
    )
    out = extract.extract(cfg, "https://ex.com/a?utm_source=x")
    raw = Path(out["raw_path"])
    assert raw.parent == cfg.raw_dir
    assert raw.read_text() == "# T\n\nSource: https://ex.com/a\n\nbody text\n"
    assert out["kind"] == "article" and out["chars"] == len("body text")
    assert not list(cfg.vault_dir.iterdir())
    assert [p.name for p in cfg.raw_dir.iterdir()] == [raw.name]  # no temp file left behind


def test_extract_overwrites_the_raw_file_for_the_same_source(monkeypatch, cfg):
    monkeypatch.setattr(extract, "content_type", lambda url: "text/html")
    texts = iter(["first version", "second version"])
    monkeypatch.setattr(
        extract.article,
        "extract_article",
        lambda url: {"title": "T", "text": next(texts), "meta": {"type": "article", "source_url": url}},
    )
    first = extract.extract(cfg, "https://ex.com/a")
    second = extract.extract(cfg, "https://ex.com/a")
    assert first["raw_path"] == second["raw_path"]
    assert Path(second["raw_path"]).read_text().endswith("second version\n")
    assert len(list(cfg.raw_dir.iterdir())) == 1


def test_extract_local_text_file(cfg, tmp_path):
    f = tmp_path / "notes.md"
    f.write_text("my notes\n")
    out = extract.extract(cfg, str(f))
    assert out["kind"] == "text" and out["title"] == "notes"


def test_extract_local_pdf(cfg, tmp_path):
    f = tmp_path / "paper.pdf"
    f.write_bytes(_pdf_bytes())
    out = extract.extract(cfg, str(f))
    assert out["kind"] == "pdf"
    assert "hello pdf" in Path(out["raw_path"]).read_text()


def test_pdf_without_pdf_path_behind_a_head_refusing_server(monkeypatch, cfg):
    # HEAD failed -> content_type() == "" -> routed to article; the body says PDF.
    monkeypatch.setattr(extract, "content_type", lambda url: "")
    fetches = []

    def fake_fetch(url):
        fetches.append(url)
        return Fetched(
            body=_pdf_bytes(),
            content_type="application/octet-stream",
            final_url="https://ex.com/download?id=7",
            encoding=None,
        )

    monkeypatch.setattr(article, "fetch", fake_fetch)
    monkeypatch.setattr(pdf, "fetch", fake_fetch)
    out = extract.extract(cfg, "https://ex.com/download?id=7")
    assert out["kind"] == "pdf"
    assert out["meta"]["type"] == "pdf"
    assert out["meta"]["source_url"] == "https://ex.com/download?id=7"
    assert "hello pdf" in Path(out["raw_path"]).read_text()
    assert len(fetches) == 1  # the bytes already downloaded are reused


def test_article_hands_a_pdf_content_type_to_the_pdf_extractor(monkeypatch):
    _serve(monkeypatch, _pdf_bytes(), "application/pdf")
    got = article.extract_article("https://ex.com/paper")
    assert got["meta"]["type"] == "pdf" and "hello pdf" in got["text"]


def test_pdf_url_is_fetched_once(monkeypatch):
    _serve(monkeypatch, _pdf_bytes(), "application/pdf")
    got = pdf.extract_pdf("https://ex.com/files/paper.pdf?x=1")
    assert got["meta"]["file_name"] == "paper.pdf"
    assert got["meta"]["source_url"] == "https://ex.com/files/paper.pdf?x=1"


PARAGRAPH = (
    "<p>Le café du coin sert le meilleur espresso de la ville, et chaque matin "
    "les habitués s'y retrouvent pour discuter des nouvelles du quartier.</p>"
)
LATIN1_PAGE = (
    '<html><head><meta charset="windows-1252"><title>Le café</title></head>'
    "<body><article><h1>Le café</h1>" + PARAGRAPH * 8 + "</article></body></html>"
).encode("windows-1252")


def test_article_without_http_charset_honours_the_page_encoding(monkeypatch):
    _serve(monkeypatch, LATIN1_PAGE, "text/html", encoding=None)
    got = article.extract_article("https://ex.com/cafe")
    assert "café" in got["text"]
    assert "caf�" not in got["text"]
    assert got["title"] == "Le café"


def test_article_with_http_charset_uses_it(monkeypatch):
    _serve(monkeypatch, LATIN1_PAGE, "text/html; charset=windows-1252", encoding="windows-1252")
    got = article.extract_article("https://ex.com/cafe")
    assert "café" in got["text"]
