import io
import zipfile
from pathlib import Path

import pymupdf
import pytest

from second_brain import article, extract, pdf
from second_brain.common import INVALID, Fetched, ToolError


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


def _serve(monkeypatch, body: bytes, content_type: str, encoding: str | None = None, final_url=None):
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return Fetched(body=body, content_type=content_type, final_url=final_url or url, encoding=encoding)

    monkeypatch.setattr(article, "fetch", fake_fetch)
    monkeypatch.setattr(pdf, "fetch", fake_fetch)
    return calls


PARAGRAPH = (
    "<p>Le café du coin sert le meilleur espresso de la ville, et chaque matin "
    "les habitués s'y retrouvent pour discuter des nouvelles du quartier.</p>"
)


def _page(head: str = "", encoding: str = "utf-8") -> bytes:
    return (
        f'<html><head><meta charset="{encoding}"><title>Le café</title>{head}</head>'
        "<body><article><h1>Le café</h1>" + PARAGRAPH * 8 + "</article></body></html>"
    ).encode(encoding)


LOGIN_PAGE = b"<html><head><title>Sign in</title></head><body><form>login</form></body></html>"


# --- routing -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "kind"),
    [
        ("https://www.youtube.com/watch?v=fE0W9UGzZzk", "video"),
        ("https://youtu.be/fE0W9UGzZzk", "video"),
        ("https://m.youtube.com/watch?v=fE0W9UGzZzk", "video"),
        ("HTTPS://www.YouTube.com/watch?v=fE0W9UGzZzk", "video"),
        ("https://arxiv.org/pdf/1706.03762.pdf", "pdf"),
        ("Https://arxiv.org/pdf/1706.03762.PDF", "pdf"),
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


def test_uppercase_scheme_is_fetched_as_a_url(monkeypatch, cfg):
    monkeypatch.setattr(extract, "content_type", lambda url: "text/html")
    seen = []

    def fake_article(url, solver_url=""):
        seen.append(url)
        return {"title": "T", "text": "body", "meta": {"type": "article", "source_url": url}}

    monkeypatch.setattr(extract.article, "extract_article", fake_article)
    assert extract.extract(cfg, "HTTPS://ex.com/a")["kind"] == "article"
    assert seen == ["HTTPS://ex.com/a"]


@pytest.mark.parametrize("source", ["ex.com/article", "www.ex.com", "ftp://ex.com/x", "nonexistent.md"])
def test_neither_url_nor_cached_file(cfg, source):
    with pytest.raises(ToolError, match="not a URL") as err:
        extract.extract(cfg, source)
    assert err.value.code == INVALID


# --- raw store ---------------------------------------------------------------


def test_extract_saves_the_full_text_outside_the_vault(monkeypatch, cfg):
    monkeypatch.setattr(extract, "content_type", lambda url: "text/html")
    monkeypatch.setattr(
        extract.article,
        "extract_article",
        lambda url, _solver: {"title": "T", "text": "body text", "meta": {"type": "article", "source_url": "https://ex.com/a"}},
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
        lambda url, _solver: {"title": "T", "text": next(texts), "meta": {"type": "article", "source_url": url}},
    )
    first = extract.extract(cfg, "https://ex.com/a")
    second = extract.extract(cfg, "https://ex.com/a")
    assert first["raw_path"] == second["raw_path"]
    assert Path(second["raw_path"]).read_text().endswith("second version\n")
    assert len(list(cfg.raw_dir.iterdir())) == 1


# --- local files -------------------------------------------------------------


def test_extract_local_text_file(cfg):
    f = cfg.document_dir / "notes.md"
    f.write_text("my notes\n")
    out = extract.extract(cfg, str(f))
    assert out["kind"] == "text" and out["title"] == "notes"


def test_local_title_drops_the_hermes_cache_prefix(cfg):
    f = cfg.document_dir / "doc_0123456789ab_reading list.md"
    f.write_text("my notes\n")
    assert extract.extract(cfg, str(f))["title"] == "reading list"


def test_extract_local_pdf(cfg):
    f = cfg.document_dir / "doc_0123456789ab_paper.pdf"
    f.write_bytes(_pdf_bytes())
    out = extract.extract(cfg, str(f))
    assert out["kind"] == "pdf"
    assert out["meta"]["file_name"] == "paper.pdf"
    assert "hello pdf" in Path(out["raw_path"]).read_text()


def test_local_pdf_is_recognised_by_content_not_name(cfg):
    f = cfg.document_dir / "x.bin"
    f.write_bytes(_pdf_bytes())
    out = extract.extract(cfg, str(f))
    assert out["kind"] == "pdf" and "hello pdf" in Path(out["raw_path"]).read_text()


def test_local_binary_file_is_refused(cfg):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document/>")
    f = cfg.document_dir / "report.docx"
    f.write_bytes(buf.getvalue())
    with pytest.raises(ToolError, match=r"unsupported file type \.docx") as err:
        extract.extract(cfg, str(f))
    assert err.value.code == INVALID


def test_local_non_utf8_file_is_refused(cfg):
    f = cfg.document_dir / "blob"
    f.write_bytes("café".encode("latin-1"))
    with pytest.raises(ToolError, match=r"unsupported file type \(none\)") as err:
        extract.extract(cfg, str(f))
    assert err.value.code == INVALID


def test_local_file_named_pdf_that_is_not_one(cfg):
    f = cfg.document_dir / "paper.pdf"
    f.write_bytes(LOGIN_PAGE)
    with pytest.raises(ToolError, match="not a PDF: paper.pdf") as err:
        extract.extract(cfg, str(f))
    assert err.value.code == INVALID


def test_files_outside_the_document_cache_are_refused(cfg, tmp_path):
    outside = tmp_path / "secret.md"
    outside.write_text("secret\n")
    link = cfg.document_dir / "innocent.md"
    link.symlink_to(outside)
    for source in (str(outside), str(link), str(cfg.document_dir / ".." / "secret.md")):
        with pytest.raises(ToolError, match="Telegram document cache") as err:
            extract.extract(cfg, source)
        assert err.value.code == INVALID


# --- PDFs over HTTP ----------------------------------------------------------


def test_pdf_without_pdf_path_behind_a_head_refusing_server(monkeypatch, cfg):
    # HEAD failed -> content_type() == "" -> routed to article; the body says PDF.
    monkeypatch.setattr(extract, "content_type", lambda url: "")
    calls = _serve(
        monkeypatch, _pdf_bytes(), "application/octet-stream", final_url="https://ex.com/download?id=7"
    )
    out = extract.extract(cfg, "https://ex.com/download?id=7")
    assert out["kind"] == "pdf"
    assert out["meta"]["type"] == "pdf"
    assert out["meta"]["source_url"] == "https://ex.com/download?id=7"
    assert "hello pdf" in Path(out["raw_path"]).read_text()
    assert len(calls) == 1  # the bytes already downloaded are reused


def test_pdf_header_may_follow_leading_junk(monkeypatch):
    _serve(monkeypatch, b"\n" * 500 + _pdf_bytes(), "application/octet-stream")
    assert article.extract_article("https://ex.com/download")["meta"]["type"] == "pdf"


def test_article_hands_a_pdf_content_type_to_the_pdf_extractor(monkeypatch):
    _serve(monkeypatch, _pdf_bytes(), "application/pdf")
    got = article.extract_article("https://ex.com/paper")
    assert got["meta"]["type"] == "pdf" and "hello pdf" in got["text"]


def test_pdf_url_is_fetched_once(monkeypatch):
    calls = _serve(monkeypatch, _pdf_bytes(), "application/pdf")
    got = pdf.extract_pdf("https://ex.com/files/paper.pdf?x=1")
    assert got["meta"]["file_name"] == "paper.pdf"
    assert got["meta"]["source_url"] == "https://ex.com/files/paper.pdf?x=1"
    assert len(calls) == 1


def test_html_served_as_pdf_is_read_as_html():
    got = pdf.extract_pdf_bytes(_page(), "https://ex.com/paper.pdf")
    assert got["meta"]["type"] == "article" and "café" in got["text"]


def test_login_page_served_as_pdf_is_not_called_scanned():
    with pytest.raises(ToolError, match="no readable article text"):
        pdf.extract_pdf_bytes(LOGIN_PAGE, "https://ex.com/paper.pdf")


def test_pdf_url_answering_html_is_not_fetched_twice(monkeypatch, cfg):
    calls = _serve(monkeypatch, _page(), "application/pdf")
    out = extract.extract(cfg, "https://ex.com/paper.pdf")
    assert out["kind"] == "article" and len(calls) == 1


# --- articles ----------------------------------------------------------------


def test_article_without_http_charset_detects_the_encoding(monkeypatch):
    _serve(monkeypatch, _page(encoding="windows-1252"), "text/html", encoding=None)
    got = article.extract_article("https://ex.com/cafe")
    assert "café" in got["text"]
    assert "caf�" not in got["text"]
    assert got["title"] == "Le café"


def test_article_with_http_charset_uses_it(monkeypatch):
    _serve(monkeypatch, _page(encoding="windows-1252"), "text/html; charset=windows-1252", "windows-1252")
    got = article.extract_article("https://ex.com/cafe")
    assert "café" in got["text"]


def test_article_identity_is_the_fetched_url_not_the_canonical_claim(monkeypatch):
    head = '<link rel="canonical" href="https://elsewhere.example/claimed">'
    _serve(monkeypatch, _page(head), "text/html", final_url="https://ex.com/real")
    got = article.extract_article("https://ex.com/r")
    assert got["meta"]["source_url"] == "https://ex.com/real"
    assert got["meta"]["canonical_url"] == "https://elsewhere.example/claimed"
    assert got["meta"]["requested_url"] == "https://ex.com/r"


@pytest.mark.parametrize(
    ("head", "image"),
    [
        ('<meta property="og:image" content="/img/lead.jpg">', "https://ex.com/img/lead.jpg"),
        ('<meta property="og:image" content="https://cdn.example/a.png">', "https://cdn.example/a.png"),
        ('<meta property="og:image" content="javascript:alert(1)">', None),
        ("", None),
    ],
)
def test_article_lead_image_is_absolute_http(monkeypatch, head, image):
    _serve(monkeypatch, _page(head), "text/html", final_url="https://ex.com/real")
    assert article.extract_article("https://ex.com/real")["meta"]["image"] == image


def test_article_canonical_url_omitted_when_it_matches(monkeypatch):
    head = '<link rel="canonical" href="https://ex.com/real">'
    _serve(monkeypatch, _page(head), "text/html", final_url="https://ex.com/real")
    assert article.extract_article("https://ex.com/real")["meta"]["canonical_url"] is None


def test_raw_id_follows_the_fetched_url(monkeypatch, cfg):
    monkeypatch.setattr(extract, "content_type", lambda url: "text/html")
    _serve(monkeypatch, _page('<link rel="canonical" href="https://elsewhere.example/x">'), "text/html")
    a = extract.extract(cfg, "https://ex.com/a")
    b = extract.extract(cfg, "https://ex.com/b")
    assert a["id"] != b["id"]
