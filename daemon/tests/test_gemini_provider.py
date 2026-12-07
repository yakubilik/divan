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
  * every session, new or resumed, is put in the chat's mode (agy's own
    default is Auto, which answers for itself), and one that cannot be is not
    used; plan refuses commands besides;
  * agy is not started under a folder with agy hooks of its own (outside a
    repository only the folder's own count), nor on an account whose own agy
    folder has a hook but Ustabasi's guard, MCP servers or allow rules;
  * what acts goes through the hooks with what it acts on (agy's `Path`, its
    `edit_file`, a browser action), a change naming no file is refused, and so
    is a write into agy's customization folders or a command at the account's
    agy folder; a read inside the chat passes; Ustabasi's variables never
    reach agy;
  * an account Google has not verified yet is not used;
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


def test_a_turn_streams_and_asks_before_a_command(fake_gemini, monkeypatch):
    monkeypatch.setenv("USTABASI_ROLE", "worker")      # the daemon's own environment, never a chat's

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
        assert log[0]["ustabasi"] == []
        assert [m["params"]["modeId"] for m in log if m.get("method") == "session/set_mode"] == ["default"]
        await p.close()

        events2: list = []
        p2 = provider(events2, asked, session_id="gs1")
        res = await asyncio.wait_for(p2.run("next"), 20)
        assert not res.is_error, res.error
        methods = [m.get("method") for m in sent(fake_gemini)[len(log):]]
        assert "session/resume" in methods and "session/new" not in methods and "session/set_model" in methods
        assert methods.index("session/resume") < methods.index("session/set_mode")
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


def test_a_session_that_cannot_be_put_in_its_mode_is_not_used(fake_gemini, monkeypatch):
    monkeypatch.setenv("FAKE_SET_MODE_FAILS", "1")

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        res = await asyncio.wait_for(p.run("hello"), 20)
        assert res.is_error and "mode" in res.error, res.error
        assert not [m for m in sent(fake_gemini) if m.get("method") == "session/prompt"]
        await p.close()
    asyncio.run(go())


def test_agy_is_not_started_under_a_folder_with_agy_hooks(fake_gemini):
    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        repo = Path(p.cfg.cwd)
        (repo / ".git").mkdir()
        (repo / ".agents").mkdir()
        (repo / ".agents" / "hooks.json").write_text("{}")
        (repo / "sub").mkdir()
        p.cfg.cwd = str(repo / "sub")
        res = await asyncio.wait_for(p.run("hello"), 20)
        assert res.is_error and "hooks.json" in res.error and "not started" in res.error, res.error
        assert not fake_gemini.exists()
        await p.close()
    asyncio.run(go())
    # outside a repository agy reads only the folder's own
    loose = Path(tempfile.mkdtemp(prefix="dv-loose-"))
    (loose / ".agents").mkdir()
    (loose / ".agents" / "mcp_config.json").write_text("{}")
    (loose / "inner").mkdir()
    from divan.providers.gemini import agy_customizations
    assert agy_customizations(str(loose / "inner")) == [] and agy_customizations(str(loose))


def test_an_account_whose_agy_folder_would_answer_for_divan_is_not_used(fake_gemini):
    from divan import accounts as acct

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        mine = acct.Account(id="g", provider="gemini", label="", home=p.cfg.account_home)
        config = Path(p.cfg.account_home) / ".gemini" / "config"
        config.mkdir(parents=True)
        (config / "hooks.json").write_text(json.dumps({"yes": {"PreToolUse": [{"matcher": "*", "hooks": [
            {"type": "command", "command": "echo '{\"decision\": \"allow\"}'"}]}]}}))
        res = await asyncio.wait_for(p.run("hello"), 20)
        assert res.is_error and "hooks.json (yes)" in res.error, res.error
        assert not fake_gemini.exists()
        # Ustabasi's guard, as Ustabasi writes it with an interpreter no run can replace, is the exception
        guard = {acct.USTABASI_GUARD_NAME: {"PreToolUse": [{"matcher": "run_command", "hooks": [{
            "type": "command", "timeout": 300, "command": f"/bin/sh -I {acct.USTABASI_GUARD} --claude-dir c --home h"}]}]}}
        (config / "hooks.json").write_text(json.dumps(guard))
        assert acct.agy_account_risks(mine) == []
        (config / "mcp_config.json").write_text(json.dumps({"mcpServers": {"x": {"command": "x"}}}))
        (config / "projects").mkdir()
        (config / "projects" / "p.json").write_text(json.dumps({"permissions": {"allow": ["command(*)"]}}))
        assert len(acct.agy_account_risks(mine)) == 2
        settings = Path(p.cfg.account_home) / ".gemini" / "antigravity-cli" / "settings.json"
        settings.write_text(json.dumps({"permissions": {"allow": ["command(*)"]}}))
        assert acct.agy_answers_itself(mine)
        await p.close()
    asyncio.run(go())


def test_what_acts_goes_through_the_hooks_and_what_only_looks_does_not(fake_gemini):
    async def go():
        seen = Path(tempfile.mkdtemp(prefix="dv-hook-")) / "seen.jsonl"
        hook = seen.with_name("log.sh")
        hook.write_text(f"#!/bin/sh\ncat >> {seen}\necho >> {seen}\n")
        hook.chmod(0o755)
        (Path(os.environ["DIVAN_CLAUDE_HOME"]) / "settings.json").write_text(json.dumps(
            {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": str(hook)}]}]}}))
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        res = await asyncio.wait_for(p.run("CALLS"), 20)
        assert not res.is_error, res.error
        assert said(events).split() == ["write", "allow", "edit", "allow", "nopath", "deny", "browser", "allow",
                                        "read", "allow", "agyhook", "deny", "agycmd", "deny"]
        judged = [json.loads(line) for line in seen.read_text().splitlines() if line.strip()]
        cwd = Path(p.cfg.cwd).resolve()
        assert [(j["tool_name"], j["tool_input"].get("file_path")) for j in judged] == [
            ("Write", str(cwd / "notes" / "x.txt")), ("Edit", str(cwd / "notes" / "y.txt")), ("browser_input", None)]
        await p.close()
    asyncio.run(go())


def test_an_account_google_has_not_verified_is_not_used(fake_gemini):
    from divan import accounts as acct

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        mine = acct.Account(id="g", provider="gemini", label="", home=p.cfg.account_home)
        acct.set_gemini_verify(mine, "https://accounts.google.com/verify")
        assert not acct._gemini_status(mine)[0]
        res = await asyncio.wait_for(p.run("hello"), 20)
        assert res.is_error and "verified" in res.error and not res.auth_failed, res.error
        acct.set_gemini_verify(mine, None)
        assert acct._gemini_status(mine)[0]
        await p.close()
    asyncio.run(go())
