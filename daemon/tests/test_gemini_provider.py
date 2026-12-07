"""The Gemini provider against a scripted `gemini --acp` (fake_gemini.py).

Guarded here:
  * a turn streams its answer, the preamble rides on a new session's first
    prompt only, and a shell command in "ask" mode goes to the phone and the
    phone's answer reaches the CLI as the option it offered;
  * a resumed session's replayed history is not shown as a new answer;
  * a spent plan is reported as the sign-in's limit, in the words the session
    hands a turn to the pool by.
"""
from __future__ import annotations

import asyncio
import json
import stat
import tempfile
from pathlib import Path

import pytest

from divan.providers.base import ProviderConfig
from divan.providers.gemini import GeminiProvider
from divan.session import LIMIT_BLIP_RE

FAKE = Path(__file__).with_name("fake_gemini.py")


@pytest.fixture()
def fake_gemini(monkeypatch):
    FAKE.chmod(FAKE.stat().st_mode | stat.S_IXUSR)
    logf = Path(tempfile.mkdtemp(prefix="dv-fakegm-")) / "cli.jsonl"
    monkeypatch.setenv("DIVAN_GEMINI_CLI", str(FAKE))
    monkeypatch.setenv("FAKE_LOG", str(logf))
    return logf


def provider(events: list, asked: list, perm: str = "ask", session_id=None) -> GeminiProvider:
    async def emit(kind, data, persist):
        events.append((kind, data))

    async def approval(tool, inp, reason, hazard=None):
        asked.append((tool, inp))
        return "allow"
    pc = ProviderConfig(model="auto", effort=None, perm_mode=perm, cwd=tempfile.mkdtemp(prefix="dv-cwd-"),
                        session_id=session_id, preamble="PREAMBLE",
                        account_home=tempfile.mkdtemp(prefix="dv-gemhome-"))
    return GeminiProvider(pc, emit, approval)


def said(events: list) -> str:
    return " ".join(d["text"] for k, d in events if k == "message.assistant")


def sent(logf: Path) -> list[dict]:
    return [json.loads(line) for line in logf.read_text().splitlines()]


def test_a_turn_streams_and_asks_before_a_command(fake_gemini):
    async def go():
        events, asked = [], []
        p = provider(events, asked)
        res = await asyncio.wait_for(p.run("hello ASK"), 20)
        assert not res.is_error, res.error
        assert res.session_id == "gs1" and res.usage["total_tokens"] == 10
        assert asked == [("Bash", {"command": "touch /tmp/fake-gemini", "cwd": p.cfg.cwd})]
        assert "decision proceed_once" in said(events)
        assert ("tool.use", {"id": "run-1", "tool": "Bash", "input": {"command": "touch /tmp/fake-gemini"}}) in events
        await asyncio.wait_for(p.run("again"), 20)
        prompts = [m["params"]["prompt"][0]["text"] for m in sent(fake_gemini) if m.get("method") == "session/prompt"]
        assert prompts[0].startswith("PREAMBLE") and prompts[1] == "again"
        assert "--approval-mode" in sent(fake_gemini)[0]["argv"]
        await p.close()

        events2: list = []
        p2 = provider(events2, asked, session_id="gs1")
        res = await asyncio.wait_for(p2.run("next"), 20)
        assert not res.is_error and "OLD ANSWER" not in said(events2), said(events2)
        assert not sent(fake_gemini)[-1]["params"]["prompt"][0]["text"].startswith("PREAMBLE")
        await p2.close()
    asyncio.run(go())


def test_a_spent_plan_is_the_sign_ins_limit(fake_gemini):
    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        res = await asyncio.wait_for(p.run("QUOTA"), 20)
        assert res.is_error and LIMIT_BLIP_RE.search(res.error), res.error
        limits = [d for k, d in events if k == "limits"]
        assert limits and limits[0]["status"] == "rejected" and limits[0]["resets_at"]
        await p.close()
    asyncio.run(go())
