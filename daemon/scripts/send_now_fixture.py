#!/usr/bin/env python3
"""Emit real daemon `chat.send_now` timelines (steer + preempt) as JSON for
client tests (`web/scripts/test-send-now.mjs`, `app/scripts/test-send-now.cjs`)."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main(home: Path) -> None:
    from divan.config import Config
    from divan.db import DB
    from divan.providers.base import TurnResult
    from divan.server import Server
    from divan.session import SessionManager

    class GateProvider:
        def __init__(self, can_steer: bool):
            self.can_steer = can_steer
            self.calls: list[str] = []
            self.steered: list[str] = []
            self.gates = [asyncio.Event(), asyncio.Event(), asyncio.Event()]
            self._active: asyncio.Event | None = None
            self._interrupted = False

        async def run(self, prompt, attachments=None):
            self.calls.append(prompt)
            self._interrupted = False
            g = self.gates.pop(0)
            self._active = g
            await g.wait()
            self._active = None
            return TurnResult(None, None, {}, 1, 1,
                              stop_reason="interrupted" if self._interrupted else "end_turn")

        async def steer(self, prompt, attachments=None):
            if self.can_steer:
                self.steered.append(prompt)
                return "steered-turn"
            return False

        def has_pending(self):
            return False

        async def interrupt(self):
            self._interrupted = True
            if self._active is not None:
                self._active.set()

        async def close(self):
            pass

    out = {}
    for mode, can_steer in (("steer", True), ("preempt", False)):
        sub = home / mode
        sub.mkdir()
        live: list[dict] = []

        async def record(ev, bucket=live):
            if ev.get("seq") is not None:
                bucket.append(copy.deepcopy(ev))

        host = object.__new__(Server)
        host.db = DB(sub / "db.sqlite")
        host.cfg = Config()
        host.cfg.demo = True
        host.broadcast = record
        host.sessions = SessionManager(host.db, host.cfg, record, AsyncMock())
        host._sent, host._send_dispatches, host._send_locks = {}, {}, {}
        host._recovery, host.draining = None, None
        cid = host.db.create_chat(cwd=str(sub), title="Send now fixture")["id"]
        sess = host.sessions.get(cid)
        for fn in ("_recap_now", "_rename_if_due", "_review_if_due", "_note_skills"):
            setattr(sess, fn, lambda: None)
        prov = GateProvider(False)
        sess._build_provider = lambda _chat, p=prov: p
        await sess.send("First prompt", [], client_id="c0")
        while len(prov.calls) < 1:
            await asyncio.sleep(0)
        await sess.send("Waiter one", [], client_id="c1")
        prov.can_steer = can_steer
        await sess.send("Waiter two", [], client_id="c2")
        seqs = [e["seq"] for e in host.db.events(cid) if e["event"] == "message.user"]
        before = (await host.h_chat_get(None, {"chat_id": cid}))["events"]
        cursor = before[-1]["seq"]
        await host.h_chat_send_now(None, {"chat_id": cid, "seq": seqs[2]})
        if not can_steer:
            while len(prov.calls) < 2:
                await asyncio.sleep(0)
        live_after = copy.deepcopy(live)
        delta = [e for e in live_after if e["seq"] > cursor]
        reloaded = (await host.h_chat_get(None, {"chat_id": cid}))["events"]
        for g in list(prov.gates):
            g.set()
        if prov._active is not None:
            prov._active.set()
        await sess.running
        host.db._c.close()
        out[mode] = {
            "cid": cid, "seqs": seqs, "before": before,
            "delta": delta, "live": live_after, "reloaded": reloaded,
        }
    print(json.dumps(out))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="divan-send-now-") as d:
        os.environ["DIVAN_HOME"] = d
        asyncio.run(main(Path(d)))
