import json

import pytest

from second_brain import attach, history
from second_brain.common import INVALID, ToolError

RID = "0123456789ab"
IMG = "https://img.example/lead.png"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 4096


@pytest.fixture
def img(web):
    web.host("img.example", "93.184.216.34")
    return web


def journaled(cfg):
    if not cfg.pending_file.exists():
        return []
    return [json.loads(ln)["path"] for ln in cfg.pending_file.read_text().split("\n") if ln]


@pytest.mark.parametrize(
    ("data", "ext"),
    [
        (b"\xff\xd8\xff\xe0rest", "jpg"),
        (b"\x89PNG\r\n\x1a\nrest", "png"),
        (b"GIF89arest", "gif"),
        (b"RIFF\0\0\0\0WEBPrest", "webp"),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", None),
        (b"<html>not an image</html>", None),
        (b"\0\0\0\x1cftypavif", None),
    ],
)
def test_sniff_trusts_bytes_not_names(data, ext):
    assert attach.sniff(data) == ext


def test_attach_saves_journals_and_is_part_of_the_capture(cfg, img):
    img.page(IMG, PNG, Content_Type="image/png")
    out = attach.attach(cfg, IMG, RID)
    rel = f"Sources/attachments/{RID}.png"
    assert out == {"path": rel, "embed": f"![[{rel}]]", "bytes": len(PNG), "existing": False}
    assert (cfg.vault_dir / rel).read_bytes() == PNG
    assert journaled(cfg) == [rel]
    done = history.commit(cfg, "Capture: lead image")
    assert done["files"] == [rel]
    history.undo(cfg, done["commit"])
    assert not (cfg.vault_dir / rel).exists()


def test_the_extension_follows_the_bytes(cfg, img):
    jpeg = b"\xff\xd8\xff\xe0" + b"\0" * 4096
    img.page(IMG, jpeg, Content_Type="image/png")  # the server's label is wrong
    assert attach.attach(cfg, IMG, RID)["path"] == f"Sources/attachments/{RID}.jpg"


def test_a_second_capture_reuses_the_image(cfg, img):
    img.page(IMG, PNG, Content_Type="image/png")
    attach.attach(cfg, IMG, RID)
    again = attach.attach(cfg, IMG, RID)
    assert again["existing"] is True
    assert journaled(cfg) == [f"Sources/attachments/{RID}.png"]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"<html><body>a login page</body></html>" * 100, INVALID),  # not an image
        (b"<svg xmlns='http://www.w3.org/2000/svg'>" + b" " * 4096, INVALID),
        (b"\x89PNG\r\n\x1a\n" + b"\0" * 100, INVALID),  # a tracking pixel
        (b"\x89PNG\r\n\x1a\n" + b"\0" * (attach.MAX_IMAGE_BYTES + 1), 1),  # too big
    ],
)
def test_refused_downloads_write_nothing(cfg, img, body, code):
    img.page(IMG, body, Content_Type="image/png")
    with pytest.raises(ToolError) as err:
        attach.attach(cfg, IMG, RID)
    assert err.value.code == code
    assert not (cfg.vault_dir / "Sources").exists()
    assert journaled(cfg) == []


def test_private_addresses_are_refused(cfg, web):
    web.host("img.example", "192.168.1.10")
    with pytest.raises(ToolError) as err:
        attach.attach(cfg, IMG, RID)
    assert err.value.code == INVALID
    assert web.requests == []


@pytest.mark.parametrize("rid", ["", "../../etc", "0123456789AB", "0123456789abc", "x" * 12])
def test_the_id_must_be_an_extract_id(cfg, img, rid):
    with pytest.raises(ToolError) as err:
        attach.attach(cfg, IMG, rid)
    assert err.value.code == INVALID
    assert img.requests == []
