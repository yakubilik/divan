"""The Gemini provider against a scripted `agy acp` (fake_gemini.py).

Guarded here:
  * a turn streams its answer, the preamble rides in the session's system
    prompt and not in what the person said, agy is pointed at the account's
    folder, and a shell command in "ask" mode goes to the phone and the phone's
    answer reaches the CLI as the option it offered;
  * a session is resumed, and the chat's model set on it;
  * the CLI is only ever told "allow once": what a person allows for the
    session stays with Divan, and the computer's Claude Code hooks (the
    main-checkout guard) refuse a command before anybody is asked, told the
    folder it runs in, and a hook that fails refuses too;
  * plan is set on the session (the CLI ignores it as a flag in an untrusted
    folder) and commands are refused in it;
  * a spent plan is reported as the sign-in's limit, in the words the session
    hands a turn to the pool by.
"""
from __future__ import annotations

import asyncio
import json
import os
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
    # The computer's Claude folder (its hooks and CLAUDE.md), the tests' own.
    monkeypatch.setenv("DIVAN_CLAUDE_HOME", tempfile.mkdtemp(prefix="dv-claude-"))
    return logf


def provider(events: list, asked: list, perm: str = "ask", session_id=None,
             answer: str = "allow") -> GeminiProvider:
    async def emit(kind, data, persist):
        events.append((kind, data))

    async def approval(tool, inp, reason, hazard=None):
        asked.append((tool, inp))
        return answer
    home = Path(tempfile.mkdtemp(prefix="dv-gemhome-"))
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(
        json.dumps({"token": {"refresh_token": "1//test"}}))
    pc = ProviderConfig(model="gemini-4-neon-low", effort=None, perm_mode=perm, cwd=tempfile.mkdtemp(prefix="dv-cwd-"),
                        session_id=session_id, preamble="PREAMBLE", account_home=str(home))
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
        assert asked == [("Bash", {"command": "touch /tmp/fake-gemini", "cwd": str(Path(p.cfg.cwd).resolve())})]
        assert "decision allow" in said(events)
        assert ("tool.use", {"id": "run-1", "tool": "Bash", "input": {"command": "touch /tmp/fake-gemini"}}) in events
        log = sent(fake_gemini)
        new = next(m for m in log if m.get("method") == "session/new")
        assert new["params"]["_meta"]["antigravity"]["systemPrompt"]["append"].startswith("PREAMBLE")
        assert [m["params"]["prompt"][0]["text"] for m in log if m.get("method") == "session/prompt"] == ["hello ASK"]
        assert log[0]["argv"][:2] == ["acp", "--disable-telemetry"] and "--gemini-dir" in log[0]["argv"]
        await p.close()

        events2: list = []
        p2 = provider(events2, asked, session_id="gs1")
        res = await asyncio.wait_for(p2.run("next"), 20)
        assert not res.is_error, res.error
        methods = [m.get("method") for m in sent(fake_gemini)[len(log):]]
        assert "session/resume" in methods and "session/new" not in methods and "session/set_model" in methods
        await p2.close()
    asyncio.run(go())


def test_the_cli_is_only_told_allow_once_and_claude_hooks_guard_it(fake_gemini):
    async def go():
        events, asked = [], []
        p = provider(events, asked, answer="allow_session")
        await asyncio.wait_for(p.run("ASK"), 20)
        assert "decision allow" in said(events) and "Bash" not in p._session_allowed
        assert p._session_allow_cmds and len(asked) == 1
        await p.close()

        hook = Path(tempfile.mkdtemp(prefix="dv-hook-")) / "guard.sh"
        hook.write_text("#!/bin/sh\necho 'that is a main checkout' >&2\nexit 2\n")
        hook.chmod(0o755)
        (Path(os.environ["DIVAN_CLAUDE_HOME"]) / "settings.json").write_text(json.dumps(
            {"hooks": {"PreToolUse": [{"matcher": "Edit|Write|Bash",
                                       "hooks": [{"type": "command", "command": str(hook)}]}]}}))
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        await asyncio.wait_for(p.run("ASK"), 20)
        assert "decision deny" in said(events) and not asked
        await p.close()
    asyncio.run(go())


def test_a_hook_is_told_where_a_command_runs_and_one_that_fails_refuses(fake_gemini):
    async def go():
        seen = Path(tempfile.mkdtemp(prefix="dv-hook-")) / "seen.json"
        hook = seen.with_name("guard.sh")
        hook.write_text(f"#!/bin/sh\ncat > {seen}\nexit 1\n")
        hook.chmod(0o755)
        (Path(os.environ["DIVAN_CLAUDE_HOME"]) / "settings.json").write_text(json.dumps(
            {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": str(hook)}]}]}}))
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        await asyncio.wait_for(p.run("ASKIN"), 20)
        assert json.loads(seen.read_text())["cwd"] == str((Path(p.cfg.cwd) / "sub").resolve())
        assert "decision deny" in said(events) and not asked
        await p.close()
    asyncio.run(go())


def test_plan_is_set_on_the_session_and_refuses_commands(fake_gemini):
    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="plan")
        await asyncio.wait_for(p.run("ASK"), 20)
        modes = [m["params"]["modeId"] for m in sent(fake_gemini) if m.get("method") == "session/set_mode"]
        assert modes == ["plan"] and "decision deny" in said(events) and not asked
        await p.close()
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
