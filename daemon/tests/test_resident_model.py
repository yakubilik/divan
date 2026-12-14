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


def test_resident_list_concurrent_with_loop_reads(srv):
    """Many worker threads running resident.list while the event loop thread
    reads chats on the same DB must never interleave on the sqlite connection."""
    chat_ids = []
    seeded = [
        ("user:hermes", "Hermes", "engineer"),
        ("user:saglik-kocu", "Health Coach", "doctor"),
        ("project:reviewer", "Reviewer", "look-rev"),
        *((f"user:helper-{i}", f"Helper {i}", f"look-{i}") for i in range(6)),
    ]
    for i, (aid, label, look) in enumerate(seeded):
        ch = srv.db.create_chat(title=label, agent_id=aid, status="running" if i % 2 == 0 else "idle")
        chat_ids.append(ch["id"])
        srv.db.append_event(ch["id"], "tool.use", {"id": f"t{i}", "tool": "Read", "input": {"file_path": "/a.py"}})
        srv.db.residents.put_resident(aid, home_chat_id=ch["id"], label=label, character=look)
        srv.db.residents.add_routine(agent_id=aid, title="Check", prompt="Look", schedule="every 1h", kind="check")
    # Agentless routine residents and daemon-own residents stay filtered out of resident.list.
    plain = srv.db.create_chat(title="Plain chat")
    srv.db.residents.put_resident(f"chat:{plain['id']}", home_chat_id=plain["id"])
    srv.db.residents.put_resident("default", home_chat_id=plain["id"])
    srv.db.residents.put_resident("divan:memory-digest")
    expected = [aid for aid, _, _ in seeded]

    async def go():
        done = False

        async def worker(idx: int):
            for n in range(40):
                res = await srv.h_resident_list(None, {})
                ids = [r["agent_id"] for r in res["residents"]]
                assert ids == expected
                if (idx + n) % 4 == 0:
                    await asyncio.to_thread(srv.db.divan.snapshot, "test-mac")

        async def loop_reader():
            while not done:
                chats = srv.db.list_chats(include_archived=True)
                assert len(chats) == len(seeded) + 1
                for cid in chat_ids:
                    assert srv.db.get_chat(cid)["id"] == cid
                    srv.db.recent_events(cid, limit=20)
                await asyncio.sleep(0)

        reader = asyncio.create_task(loop_reader())
        try:
            await asyncio.gather(*(worker(i) for i in range(12)))
        finally:
            done = True
            await reader

    asyncio.run(go())

