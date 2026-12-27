"""A file an agent names from its own chat's TMPDIR is shown; nothing else in the home is.

    uv run python -m pytest -q tests/test_scratch_attachments.py

Each chat runs with TMPDIR set to `<divan home>/scratch/<chat id>`, and the path
policy keeps the whole divan home out of what `/files` serves. So a screenshot an
agent wrote to its TMPDIR and named as `![shot](/abs/path.png)` was never lifted
into the message's attachments, and the web panel and the phone showed the raw
Markdown instead of the picture (5 Dec 2026). What is guarded here: the answering
chat's own scratch folder counts, as an attachment and over `/files`; another
chat's folder, the scratch root, and the rest of the home (config.toml, the db,
accounts) do not, however the path gets there (`..`, a symlink).
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from divan import attachments, config
from divan.config import Config
from divan.security import PathPolicy
from divan.server import Server
from divan.session import ChatSession


def png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), "red").save(path)
    return path


@pytest.fixture(scope="module")
def served():
    """A daemon on the throwaway home conftest made, with a project root beside it."""
    root = Path(tempfile.mkdtemp(prefix="divan-root-")).resolve()
    cfg = Config.load()
    cfg.allowed_roots = [str(root)]
    _, token = cfg.add_device("phone")
    cfg.save()
    srv = Server(Config.load())
    with TestClient(srv.app) as client:
        yield srv, client, token
    shutil.rmtree(root, ignore_errors=True)


def say(srv: Server, chat: dict, text: str) -> dict:
    """What the agent says, persisted the way a turn persists it; the stored event."""
    session = ChatSession(chat, srv.db, srv.cfg, AsyncMock(), AsyncMock())
    asyncio.run(session.emit("message.assistant", {"text": text}, True))
    return [e for e in srv.db.events(chat["id"]) if e["event"] == "message.assistant"][-1]


def get(client, token: str, path: str | Path):
    return client.get("/files", params={"path": str(path), "token": token})


def home_files() -> list[Path]:
    """The things under the home a chat must never be handed."""
    home = config.CONFIG_DIR
    out = [home / "config.toml"]
    for name, body in (("db.sqlite", b"SQLite format 3\x00"), ("accounts/claude-1/.credentials.json", b"{}")):
        p = home / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            p.write_bytes(body)
        out.append(p)
    return out


def test_a_picture_in_the_chats_own_tmpdir_is_an_attachment_and_is_served(served):
    srv, client, token = served
    chat = srv.db.create_chat(title="Shows a screenshot")
    shot = png(config.chat_scratch(chat["id"]) / "shot.png")
    notes = config.chat_scratch(chat["id"]) / "out" / "report.pdf"
    notes.parent.mkdir()
    notes.write_bytes(b"%PDF-1.4")

    ev = say(srv, chat, f"Here it is:\n\n![the page]({shot})\n\nand [the report]({notes})")
    atts = ev["data"].get("attachments") or []
    assert [a["path"] for a in atts] == [str(shot.resolve()), str(notes.resolve())]
    assert [a["kind"] for a in atts] == ["image", "file"]
    picture = atts[0]
    # The bubble draws from a copy under uploads, so it outlives the chat tidying its TMPDIR.
    view = Path(picture["view"])
    assert view.is_file() and attachments.VIEW_DIR.resolve() in view.resolve().parents

    # The panel and the phone fetch `path` (viewer, download, files) and `view` (bubble).
    for p in (picture["path"], picture["view"], atts[1]["path"]):
        r = get(client, token, p)
        assert r.status_code == 200, p
    assert get(client, token, picture["path"]).content == shot.read_bytes()
    assert get(client, token, atts[1]["path"]).content == b"%PDF-1.4"

    # Cleaned up by the agent: the bubble's copy still draws.
    shot.unlink()
    assert get(client, token, picture["view"]).status_code == 200


def test_another_chats_folder_and_the_rest_of_the_home_stay_out(served):
    srv, client, token = served
    mine = srv.db.create_chat(title="Mine")
    theirs = srv.db.create_chat(title="Theirs")
    own = config.chat_scratch(mine["id"])
    other = png(config.chat_scratch(theirs["id"]) / "secret.png")
    loose = png(config.SCRATCH_DIR / "loose.png")
    home = home_files()

    (own / "to-other.png").symlink_to(other)
    (own / "to-config.toml").symlink_to(home[0])
    (own / "to-home").symlink_to(config.CONFIG_DIR, target_is_directory=True)
    (own / ".env").write_text("TOKEN=1")
    named = [
        other, loose, *home,
        own / ".." / theirs["id"] / "secret.png",
        own / ".." / "loose.png",
        own / ".." / ".." / "config.toml",
        own / "to-other.png", own / "to-config.toml", own / "to-home" / "db.sqlite",
        own / ".env",
    ]
    ev = say(srv, mine, "\n".join(f"![x]({p})" for p in named))
    assert not ev["data"].get("attachments")

    # Nor does /files serve any of it, however it is spelled.
    for p in named:
        assert get(client, token, p).status_code == 404, p

    # Once the other chat shows its own file, that file is served, and only that.
    say(srv, theirs, f"![mine]({other})")
    assert get(client, token, other).status_code == 200
    for p in named:
        if p.resolve() != other.resolve():
            assert get(client, token, p).status_code == 404, p


def test_serving_a_shown_file_reads_only_its_own_chat(served):
    srv, client, token = served
    chat = srv.db.create_chat(title="Shows")
    shot = png(config.chat_scratch(chat["id"]) / "shot.png")
    say(srv, chat, f"![shot]({shot})")

    # Reading every chat's events here stopped the event loop for seconds (26 Dec 2026).
    asked: list[str] = []
    srv.db._c.set_trace_callback(asked.append)
    try:
        assert get(client, token, shot).status_code == 200
    finally:
        srv.db._c.set_trace_callback(None)
    reads = [q for q in asked if "FROM events" in q]
    assert reads and all(f"chat_id='{chat['id']}'" in q for q in reads)


def test_extract_takes_only_the_answering_chats_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SCRATCH_DIR", tmp_path / "scratch")
    pol = PathPolicy([str(tmp_path / "projects")], [str(tmp_path)])
    a = png(config.chat_scratch("a") / "shot.png")
    b = png(config.chat_scratch("b") / "shot.png")
    text = f"![a]({a}) ![b]({b})"
    assert [x["path"] for x in attachments.extract(text, pol, "a")] == [str(a.resolve())]
    assert [x["path"] for x in attachments.extract(text, pol, "b")] == [str(b.resolve())]
    assert attachments.extract(text, pol) == []
    # A chat id that would climb out of the scratch root names a folder inside it.
    assert attachments.extract(text, pol, "../a") == []

    # A chat folder that is itself a link out of the scratch root does not count.
    elsewhere = png(tmp_path / "elsewhere" / "x.png")
    (config.SCRATCH_DIR / "c").symlink_to(elsewhere.parent, target_is_directory=True)
    assert attachments.extract(f"![c]({config.SCRATCH_DIR / 'c' / 'x.png'})", pol, "c") == []
