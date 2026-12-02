"""The account picker asks the service where every sign-in stands.

    uv run python -m pytest -q tests/test_limits_fresh.py

2 Dec 2026: the picker offered a sign-in as `104% used`. That was the five-hour
window its last turn reported the evening before; nothing had run on it since,
so nothing had asked again. `limits.get` with `fresh` asks the service first.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import accounts as acct  # noqa: E402
from divan import server as servermod  # noqa: E402
from divan.db import DB  # noqa: E402
from divan.server import Server  # noqa: E402


def test_fresh_asks_the_service_and_a_plain_read_does_not(monkeypatch):
    srv = Server.__new__(Server)
    srv.accounts = {"claude-a": acct.Account(id="claude-a", provider="claude", label="a"),
                    "codex-b": acct.Account(id="codex-b", provider="codex", label="b")}
    srv.limits = {"claude-a": {"five_hour": {"window": "five_hour", "utilization": 1.04,
                                             "status": "rejected", "resets_at": 1.0, "at": 1.0}}}
    srv._usage_asked = {}
    srv.db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
    srv._sweep_later = lambda key: None
    asked: list[str] = []

    def read(a):
        asked.append(a.id)
        return [{"window": "five_hour", "utilization": 0.1, "resets_at": 9e9}]
    monkeypatch.setattr(servermod.usagemod, "read", read)

    stale = asyncio.run(srv.h_limits_get(None, {}))
    assert asked == [] and stale["accounts"]["claude-a"][0]["utilization"] == 1.04

    fresh = asyncio.run(srv.h_limits_get(None, {"fresh": True}))
    assert asked == ["claude-a"]
    row = fresh["accounts"]["claude-a"][0]
    assert row["utilization"] == 0.1 and row["status"] == "allowed"


def test_the_loop_tells_the_devices_when_a_figure_moves(monkeypatch):
    """Every other sign-in used to keep its last turn's figure for as long as
    nothing ran on it. While a device is connected the loop asks for all of
    them, and says so only when one moved."""
    srv = Server.__new__(Server)
    srv.accounts = {"claude-a": acct.Account(id="claude-a", provider="claude", label="a")}
    srv.limits = {}
    srv._usage_asked = {}
    srv.db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
    srv._sweep_later = lambda key: None
    srv.draining = None
    srv.clients = {}
    srv.USAGE_POLL_S = 0
    srv.USAGE_EVERY_S = 0
    told: list[dict] = []
    passes = {"n": 0}

    def read(a):
        passes["n"] += 1
        return [{"window": "five_hour", "utilization": 0.2, "resets_at": 9e9}]
    monkeypatch.setattr(servermod.usagemod, "read", read)

    async def broadcast(ev):
        told.append(ev)
    srv.broadcast = broadcast

    # No device: no request at all.
    async def one_idle_pass():
        task = asyncio.create_task(srv.usage_loop())
        await asyncio.sleep(0.05)
        task.cancel()
    asyncio.run(one_idle_pass())
    assert passes["n"] == 0 and told == []

    srv.clients = {object(): None}

    async def three_passes():
        task = asyncio.create_task(srv.usage_loop())
        while passes["n"] < 3:
            await asyncio.sleep(0.01)
        task.cancel()
    asyncio.run(asyncio.wait_for(three_passes(), 5))
    # Asked every pass; told once, when the figure first appeared.
    assert passes["n"] >= 3
    assert [e["event"] for e in told] == ["limits.changed"]
    assert told[0]["data"]["accounts"]["claude-a"][0]["utilization"] == 0.2


def test_a_429_keeps_the_sign_in_quiet_for_ten_minutes(monkeypatch):
    """Usage tools that kept asking after a 429 were held at 429 for hours."""
    import importlib.util
    import urllib.error
    # conftest replaces `read` for every test; this one needs the real one.
    spec = importlib.util.spec_from_file_location(
        "divan._usage_under_test", Path(servermod.__file__).with_name("usage.py"))
    usage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(usage)
    a = acct.Account(id="claude-a", provider="claude", label="a")
    monkeypatch.setattr(usage, "_token", lambda a, now: "tok")
    calls: list[int] = []

    def refuse(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(usage.URL, 429, "Too Many Requests", {"retry-after": "0"}, None)
    monkeypatch.setattr(usage.urllib.request, "urlopen", refuse)
    clock = [1000.0]
    monkeypatch.setattr(usage.time, "time", lambda: clock[0])

    assert usage.read(a) == [] and len(calls) == 1
    clock[0] += usage.BACKOFF_S - 1
    assert usage.read(a) == [] and len(calls) == 1
    clock[0] += 2
    usage.read(a)
    assert len(calls) == 2
