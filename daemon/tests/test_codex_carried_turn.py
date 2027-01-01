"""A Codex turn that a daemon restart is in the middle of.

The app-server outlives the daemon (`held.py`): a tool call the old daemon
drew still gets its result from the new one.
"""
from __future__ import annotations

import asyncio

from divan.providers.base import ProviderConfig
from divan.providers.codex import CodexProvider


def _provider(tmp_path, events: list) -> CodexProvider:
    async def emit(kind, payload, persist):
        events.append((kind, payload))
    cfg = ProviderConfig(model="gpt", effort=None, perm_mode="auto-edit", cwd=str(tmp_path),
                         session_id="th1", chat_id="carried")
    return CodexProvider(cfg, emit, None)


def test_a_tool_call_drawn_before_the_restart_gets_its_result(tmp_path):
    events: list = []
    p = _provider(tmp_path, events)
    p._carried = True                    # as `attach(in_turn=True)` leaves it
    done = {"status": "completed", "error": None, "result": {"content": [{"type": "text", "text": "42"}]}}

    async def go():
        for iid, kind in (("m1", "mcpToolCall"), ("w1", "webSearch"), ("d1", "dynamicToolCall")):
            await p._item({"type": kind, "id": iid, "server": "tools", "tool": "answer", **done}, started=False)
    asyncio.run(go())
    results = [payload["id"] for kind, payload in events if kind == "tool.result"]
    assert results == ["m1", "w1", "d1"]
    # drawn once, by the daemon that saw it start
    assert not [payload for kind, payload in events if kind == "tool.use"]
