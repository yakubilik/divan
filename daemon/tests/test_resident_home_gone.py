"""An agent whose home chat was deleted has no home on the roster until
`resident.home` opens a new one, and its screens are told when it goes."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from divan import attachments, server
from divan.config import Config


@pytest.fixture
def srv(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(attachments, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(attachments, "VIEW_DIR", uploads / "shown")
    monkeypatch.setattr(server, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(server.Server, "_load_accounts", lambda self: None)
    s = server.Server(Config())
    yield s
    s.db._c.close()


def test_a_deleted_home_chat_is_no_home(srv, monkeypatch):
    home = srv.db.create_chat(title="Alpha", cwd="/tmp")
    other = srv.db.create_chat(title="Something else", cwd="/tmp")
    srv.db.residents.put_resident("user:alpha", label="Alpha", home_chat_id=home["id"])
    told: list = []
    monkeypatch.setattr(srv, "resident_changed", lambda agent_id=None: told.append(agent_id))
    monkeypatch.setattr(srv, "broadcast", AsyncMock())
    dev = SimpleNamespace(name="phone", id="dev-1")

    def row() -> dict:
        return asyncio.run(srv.h_resident_list(dev, {}))["residents"][0]

    assert row()["home_chat_id"] == home["id"]
    asyncio.run(srv.h_chat_delete(dev, {"chat_id": other["id"]}))
    assert told == []
    asyncio.run(srv.h_chat_delete(dev, {"chat_id": home["id"]}))
    assert told == ["user:alpha"]
    assert row()["home_chat_id"] is None
