"""A subagent waits in steps shorter than its prompt cache lives."""
import asyncio

import pytest

from divan.providers.base import ProviderConfig
from divan.providers.claude import LONG_WAIT, ClaudeProvider

WAIT = "until grep -q done out.log; do sleep 15; done"


@pytest.mark.parametrize("agent, tool_input, refused", [
    ("a1", {"command": WAIT, "timeout": 600_000}, True),
    ("a1", {"command": WAIT, "timeout": 240_000}, False),
    ("a1", {"command": WAIT, "timeout": 600_000, "run_in_background": True}, False),
    ("a1", {"command": "make build; sleep 300; cat out.log", "timeout": 600_000}, True),
    ("a1", {"command": "sleep 5m", "timeout": 600_000}, True),
    ("a1", {"command": "make test", "timeout": 600_000}, False),   # work, not a wait
    ("a1", {"command": "docker compose up -d && sleep 2 && uv run pytest", "timeout": 600_000}, False),
    ("a1", {"command": "uv run pytest -k 'while and not sleep 90'", "timeout": 600_000}, False),
    (None, {"command": WAIT, "timeout": 600_000}, False),          # the chat itself: its cache lives an hour
])
def test_a_long_wait_is_refused_only_in_a_subagent(tmp_path, agent, tool_input, refused):
    async def never(*a, **k):
        raise AssertionError("nobody is asked about a wait")

    p = ClaudeProvider(ProviderConfig(model="m", effort=None, perm_mode="bypass", cwd=str(tmp_path),
                                      session_id=None, chat_id="c-1"), never, never)
    hook = {"tool_name": "Bash", "tool_input": tool_input, "cwd": str(tmp_path), **({"agent_id": agent} if agent else {})}
    out = asyncio.run(p._pre_tool_hook(hook, "t1", None)).get("hookSpecificOutput", {})
    assert (out.get("permissionDecisionReason") == LONG_WAIT and out["permissionDecision"] == "deny") is refused
