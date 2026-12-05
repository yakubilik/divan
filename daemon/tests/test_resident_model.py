"""A resident agent's model and effort can be changed after it was made.

    uv run python -m pytest -q tests/test_resident_model.py

`divan resident set --model/--effort` sends `resident.set`, which checks the
pair the way the chat model picker does and refuses an unknown one without
touching the row. The next routine run of a routine with no model of its own
starts on the resident's new model.
"""
from __future__ import annotations

import asyncio
import sys

import pytest

from divan import __main__ as cli
from divan.config import Config
from divan.server import Err, ResidentHost, Server

AGENT = "user:health-coach"


@pytest.fixture
def srv():
    s = Server(Config.load())
    s.db.residents.put_resident(AGENT, provider="claude", model="sonnet", effort="low")
    yield s
    s.db.residents.drop_resident(AGENT)


def run_cli(monkeypatch, srv: Server, *argv: str) -> list[dict]:
    sent: list[dict] = []

    async def protocol(cfg, typ, data):
        assert typ == "resident.set"
        sent.append(data)
        return await srv.h_resident_set(None, data)
    monkeypatch.setattr(cli, "_protocol", protocol)
    monkeypatch.setattr(sys, "argv", ["divan", "resident", "set", "--agent", AGENT, *argv])
    monkeypatch.delenv("DIVAN_CHAT_ID", raising=False)
    cli.main()
    return sent


def test_cli_sets_model_and_next_run_starts_on_it(monkeypatch, srv, capsys):
    sent = run_cli(monkeypatch, srv, "--model", "opus", "--effort", "high")
    assert sent[0]["model"] == "opus" and sent[0]["effort"] == "high"
    row = srv.db.residents.resident(AGENT)
    assert (row["model"], row["effort"]) == ("opus", "high")
    assert "model opus (high effort)" in capsys.readouterr().out

    opened: list[dict] = []

    async def open_as_agent(spec):
        opened.append(spec)
        raise RuntimeError("stop before a real CLI starts")
    srv.open_as_agent = open_as_agent
    routine = {"title": "Morning check", "model": None, "cwd": None}
    with pytest.raises(RuntimeError):
        asyncio.run(ResidentHost(srv).start(row, routine, "check in", lambda cid: None))
    assert opened[0]["model"] == "opus" and opened[0]["effort"] == "high"
    # A routine's own model still wins.
    with pytest.raises(RuntimeError):
        asyncio.run(ResidentHost(srv).start(row, {**routine, "model": "haiku"}, "check in", lambda cid: None))
    assert opened[1]["model"] == "haiku"


def test_unknown_model_is_refused_and_row_unchanged(srv):
    before = dict(srv.db.residents.resident(AGENT))
    with pytest.raises(Err) as exc:
        asyncio.run(srv.h_resident_set(None, {"agent_id": AGENT, "model": "gpt-9000", "proactivity": "high"}))
    assert exc.value.code == "unknown_model"
    with pytest.raises(Err) as exc:
        asyncio.run(srv.h_resident_set(None, {"agent_id": AGENT, "model": "opus", "effort": "ludicrous"}))
    assert exc.value.code == "unknown_effort"
    assert srv.db.residents.resident(AGENT) == before


def test_model_alone_takes_that_models_default_effort(srv):
    r = asyncio.run(srv.h_resident_set(None, {"agent_id": AGENT, "model": "opus"}))["resident"]
    assert r["model"] == "opus" and r["effort"]
    listed = asyncio.run(srv.h_resident_list(None, {}))["residents"]
    assert next(x for x in listed if x["agent_id"] == AGENT)["model"] == "opus"
