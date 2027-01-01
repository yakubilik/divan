"""What the daemon keeps is this user's alone, and keeps no key a tool was called with.

    .venv312/bin/python -m pytest -q tests/test_private_store.py

The home holds every chat, and the database holds their text. Both are made
owner-only whatever the umask, also when a folder or a file from before is
already there. A tool's input — a command, a diff, an argument — is stored and
sent with key-shaped values masked, as its output is. Every key is made up.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import __main__ as cli  # noqa: E402
from divan import config  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.db import DB  # noqa: E402
from divan.server import Server  # noqa: E402
from divan.session import ChatSession  # noqa: E402

KEY = "sk-" + "ant-api03-" + "FAKEfake0123456789abcdefghij"


def mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def umask_022():
    old = os.umask(0o022)
    yield
    os.umask(old)


def test_the_database_and_its_wal_are_owner_only(tmp_path, umask_022):
    home = tmp_path / "home"
    db = DB(home / "db.sqlite")
    db.create_chat(title="A chat")
    for name in ("db.sqlite", "db.sqlite-wal", "db.sqlite-shm"):
        assert mode(home / name) == 0o600, name
    assert mode(home) == 0o700
    db._c.close()


def test_a_database_from_before_is_made_owner_only(tmp_path, umask_022):
    DB(tmp_path / "db.sqlite")._c.close()
    for name in ("db.sqlite", "db.sqlite-wal", "db.sqlite-shm"):
        if (tmp_path / name).exists():
            os.chmod(tmp_path / name, 0o644)
    DB(tmp_path / "db.sqlite")._c.close()
    assert mode(tmp_path / "db.sqlite") == 0o600


def test_every_command_starts_from_a_home_only_its_user_reads(tmp_path, monkeypatch, umask_022):
    # The way an installer or an older daemon left it: readable by everyone.
    home = tmp_path / "home"
    (home / "logs").mkdir(parents=True)
    os.chmod(home, 0o755)
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(cli, "setup_logging", lambda *a: None)
    monkeypatch.setattr(cli, "cmd_uninstall", lambda a: None)
    monkeypatch.setattr(sys, "argv", ["divan", "uninstall"])
    cli.main()
    assert mode(home) == 0o700


class Clients:
    """Just enough of Server for `broadcast`: every frame a client would be sent."""

    broadcast = Server.broadcast

    def __init__(self):
        self.sent: list[str] = []
        self.outbox = {"phone": None}
        self.cfg = SimpleNamespace(office=False)
        self.talk = SimpleNamespace(observe=lambda _e: None)
        self._presence = False

    def _enqueue(self, _ws, msg, urgent=False, label="?"):
        self.sent.append(msg)


def test_a_key_in_a_tools_input_is_masked_where_it_is_kept_and_sent():
    async def go():
        clients = Clients()
        db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
        chat = db.create_chat(provider="codex", model="gpt-5", effort="high", perm_mode="bypass",
                              cwd=tempfile.mkdtemp())

        async def nothing(*_a, **_k):
            return None
        s = ChatSession(chat, db, Config(), clients.broadcast, nothing)
        await s.emit("tool.use", {"id": "c1", "tool": "Bash", "input": {
            "command": f"curl -H 'x-api-key: {KEY}' https://example.invalid",
            "changes": [{"path": "a.env", "diff": f"+KEY={KEY}"}]}}, True)
        raw = db._c.execute("SELECT payload FROM events WHERE chat_id=?", (s.chat_id,)).fetchall()
        assert raw and all(KEY not in r["payload"] for r in raw)
        stored = db.events(s.chat_id)[-1]["data"]["input"]
        assert stored["command"].startswith("curl -H 'x-api-key: ") and "https://example.invalid" in stored["command"]
        assert clients.sent and all(KEY not in m for m in clients.sent)
        assert json.loads(clients.sent[-1])["data"]["input"]["changes"][0]["path"] == "a.env"
        db._c.close()
    asyncio.run(go())
