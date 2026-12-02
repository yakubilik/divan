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
