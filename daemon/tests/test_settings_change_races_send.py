"""A message sent while a settings change is closing the old CLI runs on a new one.

    uv run python -m pytest -q tests/test_settings_change_races_send.py

30 Nov 2026 21:22: a chat stopped on its Fable limit; the owner switched it to
Opus and sent a message in the same second. The switch was still closing
the idle Fable CLI when the message arrived, so the turn found that provider
still set, opened on it (with Fable, the old model), and the close then killed
the process and left `provider` as None. The turn's retry crashed with
"'NoneType' object has no attribute 'run'", shown to the owner as the answer.

Guarded here: once a rebuild has started, a turn being prepared builds its own
provider from the new settings, and the rebuild finishing does not take it away.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.config import Config  # noqa: E402
from divan.db import DB  # noqa: E402
from divan.session import ChatSession  # noqa: E402


class SlowToClose:
    def __init__(self, gate: asyncio.Future):
        self.gate = gate

    async def close(self) -> None:
        await self.gate


def test_a_turn_prepared_during_a_rebuild_keeps_a_fresh_provider():
    async def go():
        async def nothing(*_a, **_k):
            pass
        db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
        chat = db.create_chat(provider="claude", model="fable", effort="high",
                              perm_mode="bypass", cwd=tempfile.mkdtemp())
        s = ChatSession(chat, db, Config(), nothing, nothing)
        gate = asyncio.get_running_loop().create_future()
        old = s.provider = SlowToClose(gate)
        built: list[str] = []

        def build(c):
            built.append(c["model"])
            return object()
        s._build_provider = build

        db.update_chat(s.chat_id, model="opus")
        closing = asyncio.create_task(s.reconfigure())
        await asyncio.sleep(0)                      # the old CLI is being closed
        await s._prepare("go on", None, announce=False)
        fresh = s.provider
        assert fresh is not old and built == ["opus"]
        gate.set_result(None)
        await closing
        assert s.provider is fresh
    asyncio.run(go())
