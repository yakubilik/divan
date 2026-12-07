"""A resident's model and effort: set over the protocol and the CLI, kept by
its home chat, and used by a routine with no model of its own."""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import AsyncMock, Mock

import pytest

from divan import __main__ as cli, server
from divan.config import Config
from divan.errors import Err


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(server.Server, "_load_accounts", lambda self: None)
    s = server.Server(Config())
    yield s
    s.db._c.close()


AGENT = "chat:dummy"


def setr(srv, **d):
    async def go():
        return (await srv.h_resident_set(None, {"agent_id": AGENT, **d}))["resident"]
    return asyncio.run(go())


def test_resident_set_model_and_effort(srv):
    r = setr(srv, model="opus", effort="low")
    assert (r["model"], r["effort"]) == ("opus", "low")
    row = srv.db.residents.resident(AGENT)
    assert (row["model"], row["effort"]) == ("opus", "low")

    with pytest.raises(Err) as exc:
        setr(srv, model="no-such-model")
    assert exc.value.code == "unknown_model"
    with pytest.raises(Err) as exc:
        setr(srv, effort="turbo")
    assert exc.value.code == "unknown_effort"
    row = srv.db.residents.resident(AGENT)
    assert (row["model"], row["effort"]) == ("opus", "low")

    # A model without that effort does not keep one every run would refuse.
    r = setr(srv, model="haiku")
    assert (r["model"], r["effort"]) == ("haiku", None)

    r = setr(srv, model="sonnet", effort="max")
    assert (r["model"], r["effort"]) == ("sonnet", "max")
    r = setr(srv, model="", effort="")
    assert (r["model"], r["effort"]) == (None, None)
    row = srv.db.residents.resident(AGENT)
    assert (row["model"], row["effort"]) == (None, None)


def test_routine_without_model_runs_on_the_residents(srv):
    setr(srv, model="opus", effort="high")
    store = srv.db.residents
    routine = store.add_routine(agent_id=AGENT, title="Look", prompt="Dummy task", schedule="every 1h",
                                kind="check", model=None)
    seen = []

    async def opened(spec):
        seen.append(spec)
        raise RuntimeError("stop here")

    srv.open_as_agent = opened
    with pytest.raises(RuntimeError):
        asyncio.run(server.ResidentHost(srv).start(store.resident(AGENT), routine, "Dummy task", Mock()))
    assert seen[0]["model"] == "opus" and seen[0]["effort"] == "high"


def test_reopened_home_keeps_model_and_effort(srv):
    store = srv.db.residents
    srv.open_as_agent = AsyncMock(return_value={"id": "home2", "provider": "claude", "model": "sonnet",
                                                "effort": "medium", "cwd": "/w"})
    setr(srv, model="opus", effort="low")
    asyncio.run(srv.resident_home(store.resident(AGENT)))
    row = store.resident(AGENT)
    assert (row["home_chat_id"], row["model"], row["effort"]) == ("home2", "opus", "low")
    assert srv.open_as_agent.await_args.args[0]["effort"] == "low"

    # A resident with none takes the chat's, effort included.
    store.put_resident(AGENT, model=None, effort=None, home_chat_id=None)
    asyncio.run(srv.resident_home(store.resident(AGENT)))
    row = store.resident(AGENT)
    assert (row["model"], row["effort"]) == ("sonnet", "medium")


def test_cli_resident_set_and_show(monkeypatch, capsys):
    calls = []
    shown = {"agent_id": AGENT, "proactivity": "normal", "model": "opus", "effort": "max",
             "presence": {"state": "idle"}, "home_chat_id": "home"}

    async def protocol(cfg, typ, data):
        calls.append((typ, data))
        return {"resident": shown}

    monkeypatch.setattr(cli, "_protocol", protocol)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: None))
    monkeypatch.delenv("DIVAN_CHAT_ID", raising=False)
    for argv in (["resident", "set", "--agent", AGENT, "--model", "opus", "--effort", "max"],
                 ["resident", "show", "--agent", AGENT],
                 ["resident", "set", "--agent", AGENT, "--model", ""]):
        monkeypatch.setattr(sys, "argv", ["divan", *argv])
        cli.main()
    assert calls[0] == ("resident.set", {"agent_id": AGENT, "model": "opus", "effort": "max"})
    assert calls[1][0] == "resident.home"
    assert calls[2] == ("resident.set", {"agent_id": AGENT, "model": ""})
    out = capsys.readouterr().out
    assert "model opus, effort max" in out
