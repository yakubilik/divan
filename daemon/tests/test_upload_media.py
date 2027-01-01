"""An upload is filed by what it is, a photo keeps its way up, and the file sent is kept.

    .venv312/bin/python -m pytest -q tests/test_upload_media.py

An MP4 container holds sound as often as pictures: a voice note recorded as a
plain MP4 says `M4A` only among its compatible brands, or only in its name,
and is filed as audio, so it is transcribed. A photo the daemon re-encodes is
turned the way its camera tag says. And the picture the model reads is a
smaller copy: the file as it was sent stays beside it, and the agent is told
where. No converter or transcriber runs here; every file is made up.
"""
from __future__ import annotations

import asyncio
import io
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import attachments, server  # noqa: E402
from divan.providers import claude  # noqa: E402


def ftyp(major: bytes, *compatible: bytes) -> bytes:
    brands = b"".join(compatible)
    size = 16 + len(brands)
    return size.to_bytes(4, "big") + b"ftyp" + major + b"\x00\x00\x00\x00" + brands + b"\x00" * 32


def upload(tmp_path, monkeypatch, body: bytes, name: str) -> dict:
    for module in (server, attachments):
        monkeypatch.setattr(module, "UPLOAD_DIR", tmp_path / "uploads")
    async def transcribe(path):
        return {"text": "hello"}
    monkeypatch.setattr(server, "transcribe", transcribe)
    srv = SimpleNamespace(_device=lambda *args: None)
    file = UploadFile(file=io.BytesIO(body), filename=name)
    try:
        return asyncio.run(server.Server.upload(srv, file, "chat", "dummy", None))
    finally:
        file.file.close()


@pytest.mark.parametrize("body, name, kind, ext", [
    (ftyp(b"isom", b"isom", b"iso2", b"M4A "), "rec.m4a", "audio", ".m4a"),   # said among the brands
    (ftyp(b"isom", b"isom", b"M4A "), "rec.mp4", "audio", ".m4a"),            # …whatever the name
    (ftyp(b"mp42", b"mp42", b"isom"), "voice.m4a", "audio", ".m4a"),          # said by the name alone
], ids=["compatible-brand", "brand-over-name", "name"])
def test_an_mp4_is_filed_by_the_sound_or_pictures_it_holds(tmp_path, monkeypatch, body, name, kind, ext):
    got = upload(tmp_path, monkeypatch, body, name)
    assert (got["kind"], Path(got["path"]).suffix) == (kind, ext)
    assert got["transcript"] == "hello"


def test_a_photo_is_turned_the_way_its_camera_says(tmp_path):
    src, dst = tmp_path / "portrait.jpg", tmp_path / "out.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6                       # Orientation: turn 90° clockwise to show
    Image.new("RGB", (40, 20), "white").save(src, exif=exif)
    assert attachments._pillow_resize(src, dst)
    with Image.open(dst) as out:
        assert out.size == (20, 40)


def test_the_picture_as_sent_stays_beside_the_copy_the_model_reads(tmp_path, monkeypatch):
    def shrink(src, dst):
        Image.new("RGB", (16, 8), "red").save(dst, "JPEG")
        return True
    monkeypatch.setattr(attachments, "_shrink", shrink)
    body = b"\x89PNG\r\n\x1a\n" + b"\x00" * (700 * 1024)
    got = upload(tmp_path, monkeypatch, body, "logo.png")
    assert got["path"].endswith("-web.jpg") and Path(got["path"]).is_file()
    assert Path(got["original"]).read_bytes() == body
    told = claude.describe_attachments([got])
    assert got["path"] in told and got["original"] in told
