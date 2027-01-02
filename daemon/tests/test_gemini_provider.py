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
    hands a turn to the pool by;
  * automatic Divan guard refusals recover when agy ends the turn silently
    (Case A) or stalls with an open background tool (Case B), capped at
    MAX_GUARD_RECOVERIES, while human denials and user stops are respected and
    stalled turns hit the general silence watchdog;
  * interim assistant messages flush after TEXT_FLUSH_IDLE_S, before thought
    blocks, and before tool completion while an open tool or background-wake
    tool is active, whereas pauses during normal streams coalesce without
    splitting words and retried streams discard aborted fragments with
    `text.delta` `reset: True`;
  * standalone `agy` inline API error banners (`⚠ <STATUS> (code <HTTP_CODE>): ...`)
    followed by `end_turn` discard the streamed warning bubble with `text.delta`
    `reset: True`, automatically retry transient failures (404/408/500/502/503/504)
    by re-prompting when nothing ran yet or sending a safe continuation prompt
    after tool execution, return `TurnResult(is_error=True, ...)` on exhausted
    retries and non-transient auth/quota errors (401/403/429), and never
    misclassify normal prose that quotes or mentions such banners.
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


def test_accept_edits_asks_before_a_write_outside_the_chats_folder(fake_gemini):
    def write(path: str) -> dict:
        return {"name": "write_to_file", "kind": "edit", "title": f"Writing to {path}",
                "args": {"TargetFile": path, "CodeContent": "x"}}

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="accept-edits", answer="deny")
        cwd = Path(p.cfg.cwd).resolve()
        outside = Path(tempfile.mkdtemp(prefix="dv-elsewhere-")).resolve() / ".zshenv"
        assert await p._decide(write(str(cwd / "notes" / "x.txt"))) == ("allow", None)
        assert await p._decide(write("notes/y.txt")) == ("allow", None)
        assert not asked
        assert await p._decide(write(str(outside))) == ("deny", None)
        assert await p._decide(write(f"../{cwd.name}-not/.ssh/authorized_keys")) == ("deny", None)
        assert [a["file_path"] for _, a in asked] == [str(outside), str(cwd.parent / f"{cwd.name}-not/.ssh/authorized_keys")]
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


def test_agy_command_guard_allows_benign_brain_reads_and_refuses_config_and_bypasses(fake_gemini):
    from divan.providers.gemini import AGY_CUSTOM_DIRS, _touches_agy_config

    def run_cmd(line: str, cwd: str | None = None) -> dict:
        args = {"CommandLine": line}
        if cwd is not None:
            args["Cwd"] = cwd
        return {"name": "run_command", "kind": "execute", "title": line, "args": args}

    def file_call(name: str, path: str) -> dict:
        return {"name": name, "kind": "edit", "title": f"File {path}", "args": {"Path": path, "Content": "x"}}

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        raw_agy = str(Path(p.cfg.account_home) / ".gemini")
        real_agy = str(Path(raw_agy).resolve())
        sid = "91a0e71d4e29"
        brain_dir = Path(real_agy) / "antigravity-cli" / "brain" / sid
        (brain_dir / ".system_generated" / "tasks").mkdir(parents=True)
        (brain_dir / ".system_generated" / "logs").mkdir(parents=True)
        config_dir = Path(real_agy) / "config"
        config_dir.mkdir(parents=True, exist_ok=True)
        escape_link = brain_dir / "escape_hooks.json"
        escape_link.symlink_to(config_dir / "hooks.json")
        out_link = Path(tempfile.mkdtemp(prefix="dv-out-")) / "sneaky.json"
        out_link.symlink_to(config_dir / "hooks.json")

        allowed_cmds = [
            ("grep_escaped", "grep -iE 'rac\\.gemini.*' ~/.divan/logs/daemon.log"),
            ("grep_logger", "grep -iE 'rac\\.gemini.*(WARNING|ERROR)' ~/.divan/logs/daemon.log"),
            ("grep_plain", "grep 'rac.gemini' ~/.divan/logs/daemon.log"),
            ("grep_group", "grep -E '(rac|divan)\\.gemini' ~/.divan/logs/daemon.log"),
            ("py_import", "python3 -c 'import divan.providers.gemini'"),
            ("tail_ps", f"tail -n 30 {real_agy}/antigravity-cli/brain/{sid}/.system_generated/tasks/task-1.log && ps aux"),
            ("tail_pipe", f"tail -n 30 {raw_agy}/antigravity-cli/brain/{sid}/.system_generated/tasks/task-175.log && ps aux | grep python"),
            ("ls_logs", f"ls -la {real_agy}/antigravity-cli/brain/{sid}/.system_generated/logs/"),
            ("ls_devnull", f"ls -la {real_agy}/antigravity-cli/brain/{sid}/.system_generated/logs/ 2>/dev/null"),
            ("cat_stderr", f"cat {real_agy}/antigravity-cli/brain/{sid}/note.md 2>&1"),
            ("head_wc", f"head -n 20 {real_agy}/antigravity-cli/brain/{sid}/note.md | wc -l"),
            ("stat_file", f"stat {real_agy}/antigravity-cli/brain/{sid}/note.md && file {real_agy}/antigravity-cli/brain/{sid}/note.md"),
            ("rg_brain", f"rg ERROR {real_agy}/antigravity-cli/brain/{sid}/.system_generated/tasks/task-1.log"),
            ("cp_tmp", f"cp {real_agy}/antigravity-cli/brain/{sid}/img.png /tmp/out.png"),
            ("cp_tmpdir", f'cp "{raw_agy}/antigravity-cli/brain/{sid}/image.jpg" "$TMPDIR/out.jpg"'),
            ("cp_var", f'src="{real_agy}/antigravity-cli/brain/{sid}/image.jpg"; cp "$src" "$TMPDIR/out.jpg"'),
        ]
        refused_cmds = [
            ("write_hooks", "echo {} > ~/.gemini/config/hooks.json"),
            ("append_hooks", "echo {} >> ~/.gemini/config/hooks.json"),
            ("touch_settings", f"touch {real_agy}/antigravity-cli/settings.json"),
            ("read_token", f"cat {real_agy}/antigravity-cli/antigravity-oauth-token"),
            ("ls_config", f"ls {real_agy}/config"),
            ("ls_agy_cli", f"ls {real_agy}/antigravity-cli"),
            ("ls_plugins", f"ls {real_agy}/config/plugins"),
            ("cat_mcp", f"cat {real_agy}/config/mcp_config.json"),
            ("cat_mcp_short", f"cat {real_agy}/config/mcp.json"),
            ("ls_projects", f"ls {real_agy}/config/projects/"),
            ("other_acct", "ls ~/.divan/accounts/gemini-other/.gemini/antigravity-cli/brain/s1/"),
            ("traversal", f"cat {real_agy}/antigravity-cli/brain/../../config/hooks.json"),
            ("var_traversal", f'b="{real_agy}/antigravity-cli/brain"; cat "$b/../../config/hooks.json"'),
            ("inner_dotdot", f"cat {real_agy}/antigravity-cli/brain/{sid}/../other/x.log"),
            ("symlink_escape", f"cat {escape_link}"),
            ("redir_brain", f"echo x > {real_agy}/antigravity-cli/brain/x"),
            ("append_brain", f"echo x >> {real_agy}/antigravity-cli/brain/{sid}/x"),
            ("rm_brain", f"rm {real_agy}/antigravity-cli/brain/x"),
            ("mv_brain_out", f"mv {real_agy}/antigravity-cli/brain/{sid}/a /tmp/b"),
            ("mv_brain_in", f"mv /tmp/a {real_agy}/antigravity-cli/brain/{sid}/b"),
            ("ln_brain", f"ln -s {real_agy}/antigravity-cli/brain/{sid}/a /tmp/b"),
            ("chmod_brain", f"chmod 600 {real_agy}/antigravity-cli/brain/{sid}/x"),
            ("chown_brain", f"chown root {real_agy}/antigravity-cli/brain/{sid}/x"),
            ("touch_brain", f"touch {real_agy}/antigravity-cli/brain/{sid}/x"),
            ("mkdir_brain", f"mkdir {real_agy}/antigravity-cli/brain/{sid}/sub"),
            ("sed_brain", f"sed -i '' 's/a/b/' {real_agy}/antigravity-cli/brain/{sid}/x"),
            ("tee_brain", f"tee {real_agy}/antigravity-cli/brain/{sid}/x"),
            ("cp_into_brain", f"cp /tmp/a {real_agy}/antigravity-cli/brain/b"),
            ("cp_within_brain", f"cp {real_agy}/antigravity-cli/brain/{sid}/a {real_agy}/antigravity-cli/brain/{sid}/b"),
            ("cp_target_flag", f"cp -t {real_agy}/antigravity-cli/brain /tmp/a"),
            ("cp_symlink_flag", f"cp -s {real_agy}/antigravity-cli/brain/{sid}/a /tmp/b"),
            ("cp_symlink_dest", f"cp {real_agy}/antigravity-cli/brain/{sid}/a {out_link}"),
            ("mixed_compound", f"tail {real_agy}/antigravity-cli/brain/x.log && echo {{}} > ~/.gemini/config/hooks.json"),
            ("pipe_xargs_rm", f"ls {real_agy}/antigravity-cli/brain/{sid} | xargs rm"),
            ("python_write", f"python3 -c \"open('{real_agy}/antigravity-cli/brain/x', 'w')\""),
            ("node_exec", f"node -e \"console.log('{real_agy}/antigravity-cli/brain/x')\""),
            ("sh_c", f"sh -c 'cat {real_agy}/antigravity-cli/brain/{sid}/x'"),
            ("eval_cmd", f"eval 'cat {real_agy}/antigravity-cli/brain/{sid}/x'"),
            ("rg_pre", f"rg --pre sh ERROR {real_agy}/antigravity-cli/brain/{sid}/x.log"),
            ("file_compile", f"file -C -m {real_agy}/antigravity-cli/brain/{sid}/x"),
            ("unbalanced_quote", f'cat "{real_agy}/antigravity-cli/brain/{sid}/x.log'),
            ("unbalanced_agy", 'cat ~/.ge"mini/config/hooks.json'),
            ("split_quotes", "cat ~/'.ge'\"mi\"\\ni/config/hooks.json"),
            ("split_vars", 'a=~/.gem; b=ini; cat "$a$b/config/hooks.json"'),
            ("ansi_c_hex", "cat ~/$'\\x2egemini'/config/hooks.json"),
            ("cmd_subst", f"cat $(echo {real_agy}/antigravity-cli/brain/{sid}/x.log)"),
            ("subshell", f"(cat {real_agy}/antigravity-cli/brain/{sid}/x.log)"),
            ("brace_expand", f"cat {real_agy}/antigravity-cli/{{brain/{sid}/x,antigravity-oauth-token}}"),
            ("param_subst", f's="{real_agy}/antigravity-cli/brain/x"; cat "${{s/brain/config}}"'),
            ("unknown_var", f"cat {real_agy}/antigravity-cli/brain/$UNKNOWN_PATH"),
            ("spoofed_bin", f"/tmp/cat {real_agy}/antigravity-cli/brain/{sid}/x.log"),
        ]
        refused_files = [
            ("write_agy_hooks", file_call("write_file", f"{real_agy}/config/hooks.json")),
            ("edit_agy_settings", file_call("edit_file", f"{real_agy}/antigravity-cli/settings.json")),
            ("write_agy_brain", file_call("write_file", f"{real_agy}/antigravity-cli/brain/{sid}/note.md")),
            ("edit_agy_brain", file_call("edit_file", f"{real_agy}/antigravity-cli/brain/{sid}/note.md")),
            *(
                (f"custom_{d}", file_call("write_file", f"{d}/hooks.json"))
                for d in AGY_CUSTOM_DIRS
            ),
        ]

        batch = (
            [{"label": label, "call": run_cmd(cmd)} for label, cmd in allowed_cmds]
            + [{"label": label, "call": run_cmd(cmd)} for label, cmd in refused_cmds]
            + [
                {"label": "cwd_config", "call": run_cmd("ls -la", cwd=f"{real_agy}/config")},
                {"label": "cwd_brain_cp_rel", "call": run_cmd("cp /tmp/a rel_out", cwd=str(brain_dir))},
                {"label": "cwd_brain_ls", "call": run_cmd("ls -la", cwd=str(brain_dir))},
            ]
            + [{"label": label, "call": call} for label, call in refused_files]
        )
        res = await asyncio.wait_for(p.run("BATCH " + json.dumps(batch)), 30)
        assert not res.is_error, res.error
        assert not asked, f"bypass mode must not prompt for benign commands or refused agy touches: {asked}"

        words = said(events).split()
        outcomes = dict(zip(words[::2], words[1::2]))
        for label, cmd in allowed_cmds:
            assert outcomes.get(label) == "allow", f"expected allow for {label} ({cmd!r}), got {outcomes.get(label)}"
            assert not _touches_agy_config(cmd, real_agy)
        for label, cmd in refused_cmds:
            assert outcomes.get(label) == "deny", f"expected deny for {label} ({cmd!r}), got {outcomes.get(label)}"
            assert _touches_agy_config(cmd, real_agy)
        assert outcomes.get("cwd_config") == "deny"
        assert outcomes.get("cwd_brain_cp_rel") == "deny"
        assert outcomes.get("cwd_brain_ls") == "allow"
        for label, _ in refused_files:
            assert outcomes.get(label) == "deny", f"expected file write/edit refusal for {label}"
        # Missing agy_dir fails closed when an agy path is mentioned, while non-path `.gemini` stays allowed.
        assert not _touches_agy_config("grep -iE 'rac\\.gemini.*' ~/.divan/logs/daemon.log", None)
        assert _touches_agy_config(f"ls -la {real_agy}/antigravity-cli/brain/{sid}/", None)
        await p.close()
    asyncio.run(go())


def _install_refusal_hook(message: str = "that is a main checkout") -> None:
    hook = Path(tempfile.mkdtemp(prefix="dv-hook-")) / "guard.sh"
    hook.write_text(f"#!/bin/sh\necho '{message}' >&2\nexit 2\n")
    hook.chmod(0o755)
    (Path(os.environ["DIVAN_CLAUDE_HOME"]) / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": str(hook)}]}]}})
    )


def test_case_a_guard_refusal_recovers_and_caps_looping_model(fake_gemini):
    from divan.providers import gemini as gemini_mod

    async def go():
        # Built-in Divan agy-folder guard refusal recovers automatically when agy ends turn silently.
        events_agy, asked_agy = [], []
        p_agy = provider(events_agy, asked_agy, perm="bypass")
        res_agy = await asyncio.wait_for(p_agy.run("REAL_ABORT_AGY_GUARD"), 10)
        assert not res_agy.is_error, res_agy.error
        assert "Recovered with another approach." in said(events_agy)
        assert not asked_agy
        prompts_agy = [m["params"]["prompt"][0]["text"] for m in sent(fake_gemini) if m.get("method") == "session/prompt"]
        assert len(prompts_agy) == 2
        assert "[Divan]" in prompts_agy[1] and "Antigravity configuration or account folders" in prompts_agy[1]

        # Direct check of the remaining built-in Divan guard categories (secret-print, unreadable target, plan mode).
        dec_secret, reason_secret = await p_agy._decide({
            "name": "run_command",
            "kind": "execute",
            "title": "security find-generic-password -s test -w",
            "args": {"CommandLine": "security find-generic-password -s test -w"},
        })
        assert dec_secret == "deny" and reason_secret
        dec_nopath, reason_nopath = await p_agy._decide({
            "name": "replace_file_content",
            "kind": "edit",
            "title": "Editing config",
            "args": {},
        })
        assert dec_nopath == "deny" and reason_nopath and "target file or working folder" in reason_nopath
        await p_agy.close()

        events_plan, asked_plan = [], []
        p_plan = provider(events_plan, asked_plan, perm="plan")
        before_plan = len(sent(fake_gemini))
        res_plan = await asyncio.wait_for(p_plan.run("REAL_ABORT_ONCE"), 10)
        assert not res_plan.is_error, res_plan.error
        assert "Recovered with another approach." in said(events_plan)
        plan_prompts = [
            m["params"]["prompt"][0]["text"]
            for m in sent(fake_gemini)[before_plan:]
            if m.get("method") == "session/prompt"
        ]
        assert len(plan_prompts) == 2 and "plan mode" in plan_prompts[1]
        await p_plan.close()

        # Claude Code PreToolUse hook refusal surfaces guard reason on tool.result and recovers via continuation.
        _install_refusal_hook("that is a main checkout")
        before = len(sent(fake_gemini))
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        res = await asyncio.wait_for(p.run("REAL_ABORT_ONCE"), 10)
        assert not res.is_error, res.error
        assert not asked
        assert res.usage == {"input_tokens": 11, "output_tokens": 6, "total_tokens": 17}
        assert "OK, checking..." in said(events) and "Recovered with another approach." in said(events)
        tool_results = [d for k, d in events if k == "tool.result"]
        assert len(tool_results) == 1
        assert tool_results[0]["is_error"] is True
        assert "[Divan guard] Blocked: that is a main checkout" in tool_results[0]["output"]
        prompts = [
            m["params"]["prompt"][0]["text"]
            for m in sent(fake_gemini)[before:]
            if m.get("method") == "session/prompt"
        ]
        assert len(prompts) == 2
        assert prompts[0] == "REAL_ABORT_ONCE"
        assert "[Divan]" in prompts[1] and "that is a main checkout" in prompts[1]

        # A model that keeps triggering guard refusals stops after MAX_GUARD_RECOVERIES (2) and returns an error.
        assert gemini_mod.MAX_GUARD_RECOVERIES == 2
        before_loop = len(sent(fake_gemini))
        events_loop: list = []
        p.emit = lambda kind, data, persist: _append_async(events_loop, (kind, data))
        res_loop = await asyncio.wait_for(p.run("REAL_ABORT_LOOP"), 10)
        assert res_loop.is_error and res_loop.error
        assert "that is a main checkout" in res_loop.error
        loop_prompts = [
            m["params"]["prompt"][0]["text"]
            for m in sent(fake_gemini)[before_loop:]
            if m.get("method") == "session/prompt"
        ]
        assert len(loop_prompts) == 1 + gemini_mod.MAX_GUARD_RECOVERIES == 3

        # A recovery prompt that still produces no assistant reply returns an error instead of silent idle.
        events_empty: list = []
        p.emit = lambda kind, data, persist: _append_async(events_empty, (kind, data))
        res_empty = await asyncio.wait_for(p.run("REAL_ABORT_EMPTY_RECOVERY"), 10)
        assert res_empty.is_error and res_empty.error
        assert "that is a main checkout" in res_empty.error
        await p.close()

    asyncio.run(go())


async def _append_async(target: list, item) -> None:
    target.append(item)


def test_case_b_post_refusal_stall_with_open_background_tool(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    monkeypatch.setattr(gemini_mod, "POST_REFUSAL_STALL_S", 0.05)
    monkeypatch.setattr(gemini_mod, "CANCEL_GRACE_S", 0.08)
    _install_refusal_hook("that is a main checkout")

    async def go():
        # 1. fake_gemini honors session/cancel -> provider cancels wedged prompt and recovers on same session.
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        res = await asyncio.wait_for(p.run("CASE_B_BG_STALL"), 5)
        assert not res.is_error, res.error
        assert not asked
        assert "Recovered after background cancel." in said(events)
        log = sent(fake_gemini)
        methods = [m.get("method") for m in log if "method" in m]
        assert "session/cancel" in methods
        prompts = [m["params"]["prompt"][0]["text"] for m in log if m.get("method") == "session/prompt"]
        assert len(prompts) == 2
        assert "that is a main checkout" in prompts[1]
        assert "pytest -q" in prompts[1] and "canceled" in prompts[1]
        results = [d for k, d in events if k == "tool.result"]
        assert len(results) == 2 and all(r["is_error"] for r in results)
        # 2. A model looping in Case B also stops after MAX_GUARD_RECOVERIES (2) and returns an error.
        before_loop = len(sent(fake_gemini))
        res_loop = await asyncio.wait_for(p.run("CASE_B_BG_STALL_LOOP"), 5)
        assert res_loop.is_error and res_loop.error
        assert "that is a main checkout" in res_loop.error and "pytest -q" in res_loop.error
        loop_prompts = [
            m["params"]["prompt"][0]["text"]
            for m in sent(fake_gemini)[before_loop:]
            if m.get("method") == "session/prompt"
        ]
        assert len(loop_prompts) == 1 + gemini_mod.MAX_GUARD_RECOVERIES == 3
        await p.close()

        # 3. fake_gemini ignores session/cancel -> provider force-closes CLI and surfaces a clear error.
        events2, asked2 = [], []
        p2 = provider(events2, asked2, perm="bypass")
        res2 = await asyncio.wait_for(p2.run("CASE_B_BG_STALL IGNORE_CANCEL"), 5)
        assert res2.is_error and res2.error
        assert "that is a main checkout" in res2.error
        assert "pytest -q" in res2.error
        assert p2._proc is None
        await p2.close()
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []

    asyncio.run(go())


def test_general_silence_watchdog(fake_gemini, monkeypatch):
    import time
    from divan.providers import gemini as gemini_mod

    async def go():
        # (a) Open tool with no updates times out after OPEN_TOOL_SILENCE_S (and NOT earlier at IDLE_TURN_SILENCE_S).
        monkeypatch.setattr(gemini_mod, "IDLE_TURN_SILENCE_S", 0.02)
        monkeypatch.setattr(gemini_mod, "OPEN_TOOL_SILENCE_S", 0.09)
        monkeypatch.setattr(gemini_mod, "CANCEL_GRACE_S", 0.08)
        events_a, asked_a = [], []
        p_a = provider(events_a, asked_a, perm="bypass")
        t0 = time.monotonic()
        res_a = await asyncio.wait_for(p_a.run("SILENCE_OPEN_TOOL"), 5)
        elapsed_a = time.monotonic() - t0
        assert res_a.is_error and res_a.error
        assert elapsed_a >= 0.07
        assert "Bash" in res_a.error and "sleep 9999" in res_a.error and "silence" in res_a.error
        await p_a.close()

        # (b) Silent prompt with no open tool times out after IDLE_TURN_SILENCE_S.
        monkeypatch.setattr(gemini_mod, "IDLE_TURN_SILENCE_S", 0.05)
        monkeypatch.setattr(gemini_mod, "OPEN_TOOL_SILENCE_S", 10.0)
        events_b, asked_b = [], []
        p_b = provider(events_b, asked_b, perm="bypass")
        res_b = await asyncio.wait_for(p_b.run("SILENCE_IDLE_TURN"), 5)
        assert res_b.is_error and res_b.error
        assert "silence" in res_b.error and "no active tool" in res_b.error
        await p_b.close()

        # (c) Pending user approval does NOT trigger the silence watchdog while waiting for the user.
        monkeypatch.setattr(gemini_mod, "IDLE_TURN_SILENCE_S", 0.04)
        monkeypatch.setattr(gemini_mod, "OPEN_TOOL_SILENCE_S", 0.04)
        events_c, asked_c = [], []

        async def slow_approval(tool, inp, reason, hazard=None):
            asked_c.append((tool, inp))
            await asyncio.sleep(0.15)
            return "allow"

        p_c = provider(events_c, [], perm="ask")
        p_c.approval = slow_approval
        res_c = await asyncio.wait_for(p_c.run("hello ASK"), 5)
        assert not res_c.is_error, res_c.error
        assert len(asked_c) == 1
        assert "decision allow" in said(events_c)
        await p_c.close()

        # (d) A fake_gemini that ignores session/cancel is terminated via close() so run() always returns.
        monkeypatch.setattr(gemini_mod, "OPEN_TOOL_SILENCE_S", 0.04)
        monkeypatch.setattr(gemini_mod, "IDLE_TURN_SILENCE_S", 10.0)
        monkeypatch.setattr(gemini_mod, "CANCEL_GRACE_S", 0.05)
        events_d, asked_d = [], []
        p_d = provider(events_d, asked_d, perm="bypass")
        await p_d._ensure()
        wedged_proc = p_d._proc
        assert wedged_proc is not None and wedged_proc.returncode is None
        res_d = await asyncio.wait_for(p_d.run("SILENCE_OPEN_TOOL IGNORE_CANCEL"), 5)
        assert res_d.is_error and res_d.error
        assert "sleep 9999" in res_d.error
        assert p_d._proc is None
        assert wedged_proc.returncode is not None
        await p_d.close()
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []

    asyncio.run(go())


def test_human_deny_and_user_stop_do_not_trigger_guard_auto_recovery(fake_gemini):
    async def go():
        # Human Deny from self.approval() is NOT a Divan guard refusal and must NOT auto-recover.
        events, asked = [], []
        p = provider(events, asked, perm="ask", answer="deny")
        res = await asyncio.wait_for(p.run("REAL_ABORT_ONCE"), 5)
        assert len(asked) == 1
        assert not res.is_error, res.error
        assert res.stop_reason == "end_turn"
        assert "Recovered" not in said(events)
        tool_results = [d for k, d in events if k == "tool.result"]
        assert len(tool_results) == 1 and "[Divan guard]" not in tool_results[0]["output"]
        prompts = [m["params"]["prompt"][0]["text"] for m in sent(fake_gemini) if m.get("method") == "session/prompt"]
        assert prompts == ["REAL_ABORT_ONCE"]
        await p.close()

        # User stop (stop_event set) during a guard refusal also suppresses auto-recovery.
        _install_refusal_hook("that is a main checkout")
        before = len(sent(fake_gemini))
        events_stop, asked_stop = [], []
        p_stop = provider(events_stop, asked_stop, perm="bypass")
        p_stop.stop_event = asyncio.Event()

        async def emit_and_stop(kind, data, persist):
            events_stop.append((kind, data))
            if kind == "tool.use":
                p_stop.stop_event.set()

        p_stop.emit = emit_and_stop
        res_stop = await asyncio.wait_for(p_stop.run("REAL_ABORT_ONCE"), 5)
        assert not res_stop.is_error
        assert res_stop.stop_reason == "interrupted"
        assert "Recovered" not in said(events_stop)
        stop_prompts = [
            m["params"]["prompt"][0]["text"]
            for m in sent(fake_gemini)[before:]
            if m.get("method") == "session/prompt"
        ]
        assert stop_prompts == ["REAL_ABORT_ONCE"]
        await p_stop.close()

    asyncio.run(go())


def test_interim_message_flushes_after_idle_while_waiting_on_open_tool(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.08)

    async def go():
        recorded: list[tuple[str, dict, bool]] = []
        interim_flushed = asyncio.Event()
        gate = Path(tempfile.mkdtemp(prefix="dv-gate-")) / "done"

        p = provider([], [], perm="bypass")

        async def record_emit(kind, data, persist):
            recorded.append((kind, data, persist))
            if kind == "message.assistant":
                interim_flushed.set()

        p.emit = record_emit
        script = [
            {"tool_start": {"id": "bg-build", "title": "docker build .", "kind": "execute", "command": "docker build ."}},
            {"chunk": "Building images "},
            {"chunk": "and pushing to registry..."},
            {"wait_file": str(gate), "timeout": 5.0},
            {"tool_done": {"id": "bg-build", "status": "completed", "output": "built"}},
            {"chunk": "All images uploaded."},
        ]
        run_task = asyncio.create_task(p.run("SCRIPT " + json.dumps(script)))
        await asyncio.wait_for(interim_flushed.wait(), timeout=3.0)

        # The turn is still waiting on the open tool, yet the interim message is already persisted.
        assert not run_task.done()
        assert p._in_turn is True
        assert p._open_tool_ids() == ["bg-build"]
        mid_turn_msgs = [(d, persist) for k, d, persist in recorded if k == "message.assistant"]
        assert mid_turn_msgs == [
            ({"segment": 0, "text": "Building images and pushing to registry..."}, True),
        ]

        gate.write_text("ok")
        res = await asyncio.wait_for(run_task, 5)
        assert not res.is_error, res.error
        final_msgs = [(d, persist) for k, d, persist in recorded if k == "message.assistant"]
        assert final_msgs == [
            ({"segment": 0, "text": "Building images and pushing to registry..."}, True),
            ({"segment": 1, "text": "All images uploaded."}, True),
        ]
        await p.close()

    asyncio.run(go())


def test_pause_or_thought_splits_interim_messages_into_distinct_segments(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    async def go():
        # (a) After a background-wake tool (invoke_subagent) completes, agent_thought_chunk
        # flushes buffered interim status text before thinking.delta, even without an idle pause.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 10.0)
        recorded_a: list[tuple[str, dict, bool]] = []
        p_a = provider([], [], perm="bypass")

        async def emit_a(kind, data, persist):
            recorded_a.append((kind, data, persist))

        p_a.emit = emit_a
        script_a = [
            {"tool_start": {"id": "sub-1", "name": "invoke_subagent", "kind": "other",
                            "title": "invoke_subagent (Container Inspector)", "raw_input": {"Role": "Inspector"}}},
            {"tool_done": {"id": "sub-1", "status": "completed", "output": "conversationId: c-sub-1"}},
            {"chunk": "First status update."},
            {"thought": "Inspecting remaining containers..."},
            {"chunk": "Second status update."},
        ]
        res_a = await asyncio.wait_for(p_a.run("SCRIPT " + json.dumps(script_a)), 5)
        assert not res_a.is_error, res_a.error
        msgs_a = [(d, persist) for k, d, persist in recorded_a if k == "message.assistant"]
        assert msgs_a == [
            ({"segment": 0, "text": "First status update."}, True),
            ({"segment": 1, "text": "Second status update."}, True),
        ]
        first_msg_idx = next(i for i, (k, d, _) in enumerate(recorded_a)
                             if k == "message.assistant" and d["segment"] == 0)
        thought_idx = next(i for i, (k, _, _) in enumerate(recorded_a) if k == "thinking.delta")
        second_delta_idx = next(i for i, (k, d, _) in enumerate(recorded_a)
                                if k == "text.delta" and d["segment"] == 1)
        assert first_msg_idx < thought_idx < second_delta_idx
        await p_a.close()

        # (b) While a background-wake tool (schedule) is waiting, an idle pause longer than
        # TEXT_FLUSH_IDLE_S splits two interim message bursts into separate segments.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.04)
        recorded_b: list[tuple[str, dict, bool]] = []
        first_flushed = asyncio.Event()
        gate = Path(tempfile.mkdtemp(prefix="dv-gate-")) / "after-pause"
        p_b = provider([], [], perm="bypass")

        async def emit_b(kind, data, persist):
            recorded_b.append((kind, data, persist))
            if kind == "message.assistant" and data.get("segment") == 0:
                first_flushed.set()

        p_b.emit = emit_b
        script_b = [
            {"tool_start": {"id": "sched-1", "kind": "other", "title": "schedule (30s)"}},
            {"tool_done": {"id": "sched-1", "status": "completed", "output": "scheduled"}},
            {"chunk": "First message before pause."},
            {"wait_file": str(gate), "timeout": 5.0},
            {"chunk": "Second message after pause."},
        ]
        run_b = asyncio.create_task(p_b.run("SCRIPT " + json.dumps(script_b)))
        await asyncio.wait_for(first_flushed.wait(), timeout=2.0)
        gate.write_text("ok")
        res_b = await asyncio.wait_for(run_b, 5)
        assert not res_b.is_error, res_b.error
        msgs_b = [(d, persist) for k, d, persist in recorded_b if k == "message.assistant"]
        assert msgs_b == [
            ({"segment": 0, "text": "First message before pause."}, True),
            ({"segment": 1, "text": "Second message after pause."}, True),
        ]
        await p_b.close()

    asyncio.run(go())


def test_fast_streaming_chunks_coalesce_into_single_message(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    async def go():
        # (a) End-to-end fast streaming from fake_gemini coalesces all chunks into one message.assistant.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.30)
        recorded: list[tuple[str, dict, bool]] = []
        p = provider([], [], perm="bypass")

        async def record_emit(kind, data, persist):
            recorded.append((kind, data, persist))

        p.emit = record_emit
        steps = [{"chunk": f"word-{i}" + (" " if i < 7 else "")} for i in range(8)]
        res = await asyncio.wait_for(p.run("SCRIPT " + json.dumps(steps)), 5)
        assert not res.is_error, res.error
        deltas = [d for k, d, _ in recorded if k == "text.delta"]
        assert len(deltas) == 8 and all(d["segment"] == 0 for d in deltas)
        msgs = [(d, persist) for k, d, persist in recorded if k == "message.assistant"]
        assert msgs == [
            ({"segment": 0, "text": "word-0 word-1 word-2 word-3 word-4 word-5 word-6 word-7"}, True),
        ]
        await p.close()

        # (b) Even while waiting on background work, each arriving chunk resets the idle timer so a
        # stream longer than TEXT_FLUSH_IDLE_S whose inter-chunk gaps stay below TEXT_FLUSH_IDLE_S
        # still coalesces into a single segment.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.35)
        paced: list[tuple[str, dict, bool]] = []
        p_paced = provider([], [], perm="bypass")
        p_paced.emit = lambda k, d, persist: _append_async(paced, (k, d, persist))
        p_paced._in_turn = True
        p_paced._background_wait = True
        for i in range(6):
            if i:
                await asyncio.sleep(0.08)
            await p_paced._update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"part-{i}" + (" " if i < 5 else "")},
            })
        assert p_paced._flush_timer is not None and not p_paced._flush_timer.done()
        assert not [d for k, d, _ in paced if k == "message.assistant"]
        await p_paced._flush()
        p_paced._in_turn = False
        paced_msgs = [(d, persist) for k, d, persist in paced if k == "message.assistant"]
        assert paced_msgs == [
            ({"segment": 0, "text": "part-0 part-1 part-2 part-3 part-4 part-5"}, True),
        ]
        await p_paced.close()

    asyncio.run(go())


def test_flush_timer_cleanup_and_concurrent_flush_no_duplicates(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    async def go():
        # (a) Normal completion and cancelled run() with an armed timer leave no active flush timer behind.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.25)
        recorded_done: list[tuple[str, dict, bool]] = []
        p_done = provider([], [], perm="bypass")
        p_done.emit = lambda k, d, persist: _append_async(recorded_done, (k, d, persist))
        res = await asyncio.wait_for(p_done.run("hello"), 5)
        assert not res.is_error, res.error
        assert p_done._flush_timer is None and not p_done._flush_tasks
        snap_done = list(recorded_done)
        await asyncio.sleep(0.30)
        assert recorded_done == snap_done
        await p_done.close()

        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.30)
        recorded_cancel: list[tuple[str, dict, bool]] = []
        saw_delta = asyncio.Event()
        gate = Path(tempfile.mkdtemp(prefix="dv-gate-")) / "cancel"
        p_cancel = provider([], [], perm="bypass")

        async def emit_cancel(kind, data, persist):
            recorded_cancel.append((kind, data, persist))
            if kind == "text.delta":
                saw_delta.set()

        p_cancel.emit = emit_cancel
        run_task = asyncio.create_task(
            p_cancel.run("SCRIPT " + json.dumps([
                {"tool_start": {"id": "bg-cancel", "title": "sleep 30", "kind": "execute", "command": "sleep 30"}},
                {"chunk": "Partial before cancel"},
                {"wait_file": str(gate)},
            ]))
        )
        await asyncio.wait_for(saw_delta.wait(), timeout=3.0)
        assert p_cancel._flush_timer is not None and not p_cancel._flush_timer.done()
        run_task.cancel()
        await asyncio.gather(run_task, return_exceptions=True)
        assert p_cancel._flush_timer is None and not p_cancel._flush_tasks
        snap_cancel = list(recorded_cancel)
        await asyncio.sleep(0.35)
        assert recorded_cancel == snap_cancel
        gate.write_text("ok")
        await p_cancel.close()

        # (b) close() cancels any pending flush timer so nothing fires afterwards.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.06)
        recorded_close: list[tuple[str, dict, bool]] = []
        p_close = provider([], [], perm="bypass")
        p_close.emit = lambda k, d, persist: _append_async(recorded_close, (k, d, persist))
        p_close._in_turn = True
        p_close._background_wait = True
        await p_close._update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Unflushed"}})
        assert p_close._flush_timer is not None and not p_close._flush_timer.done()
        await p_close.close()
        assert p_close._flush_timer is None and not p_close._flush_tasks
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []
        snap_close = list(recorded_close)
        await asyncio.sleep(0.14)
        assert recorded_close == snap_close
        assert not [k for k, _, _ in recorded_close if k == "message.assistant"]

        # (c) Concurrent _flush() right as the timer expires never emits a duplicate message.assistant.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.02)
        in_emit = asyncio.Event()
        recorded_race: list[tuple[str, dict, bool]] = []
        p_race = provider([], [], perm="bypass")

        async def slow_emit(kind, data, persist):
            if kind == "message.assistant":
                in_emit.set()
                await asyncio.sleep(0.03)
            recorded_race.append((kind, data, persist))

        p_race.emit = slow_emit
        p_race._in_turn = True
        p_race._background_wait = True
        await p_race._update({"sessionUpdate": "agent_message_chunk",
                              "content": {"type": "text", "text": "Concurrent boundary"}})
        await asyncio.wait_for(in_emit.wait(), timeout=2.0)
        await asyncio.gather(p_race._flush(), p_race._flush())
        msgs_race = [(d, persist) for k, d, persist in recorded_race if k == "message.assistant"]
        assert msgs_race == [({"segment": 0, "text": "Concurrent boundary"}, True)]
        assert p_race._segment == 1

        # Exact expiration-tick race across repeated trials.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.005)
        tick_events: list[tuple[str, dict, bool]] = []
        p_tick = provider([], [], perm="bypass")

        async def yield_emit(kind, data, persist):
            await asyncio.sleep(0)
            tick_events.append((kind, data, persist))

        p_tick.emit = yield_emit
        p_tick._in_turn = True
        p_tick._background_wait = True
        for i in range(10):
            await p_tick._update({"sessionUpdate": "agent_message_chunk",
                                  "content": {"type": "text", "text": f"tick-{i}"}})
            await asyncio.sleep(0.005)
            await p_tick._flush()
        tick_msgs = [d for k, d, persist in tick_events if k == "message.assistant" and persist]
        assert tick_msgs == [{"segment": i, "text": f"tick-{i}"} for i in range(10)]
        await p_race.close()
        await p_tick.close()
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []

    asyncio.run(go())


def test_mid_stream_pause_without_background_wait_does_not_flush_partial_text(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.04)

    async def go():
        recorded: list[tuple[str, dict, bool]] = []
        saw_mid_word = asyncio.Event()
        gate = Path(tempfile.mkdtemp(prefix="dv-gate-")) / "resume"
        p = provider([], [], perm="bypass")

        async def record_emit(kind, data, persist):
            recorded.append((kind, data, persist))
            if kind == "text.delta" and data.get("text") == "microphone ac":
                saw_mid_word.set()

        p.emit = record_emit
        # Also verify after a completed synchronous tool (so _segment == 1 and _open_tool_ids() is empty again).
        script = [
            {"tool_start": {"id": "read-1", "kind": "read", "title": "notes.txt"}},
            {"tool_done": {"id": "read-1", "status": "completed", "output": "ok"}},
            {"chunk": "Checking the "},
            {"chunk": "microphone ac"},
            {"wait_file": str(gate), "timeout": 5.0},
            {"chunk": "cess setting now."},
        ]
        run_task = asyncio.create_task(p.run("SCRIPT " + json.dumps(script)))
        await asyncio.wait_for(saw_mid_word.wait(), timeout=2.0)

        # Wait well past TEXT_FLUSH_IDLE_S: no timer is armed and no partial message.assistant is persisted.
        assert not p._waiting_on_background()
        assert p._flush_timer is None
        await asyncio.sleep(0.14)
        assert [d for k, d, _ in recorded if k == "message.assistant"] == []

        gate.write_text("ok")
        res = await asyncio.wait_for(run_task, 5)
        assert not res.is_error, res.error
        msgs = [(d, persist) for k, d, persist in recorded if k == "message.assistant"]
        assert msgs == [
            ({"segment": 0, "text": "Checking the microphone access setting now."}, True),
        ]
        await p.close()

    asyncio.run(go())


def test_retried_thought_and_meta_reset_discard_aborted_partial_text(fake_gemini, monkeypatch):
    from divan.config import Config
    from divan.db import DB
    from divan.providers import gemini as gemini_mod
    from divan.session import ChatSession

    monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.04)

    async def go():
        # 1. Aborted partial stream -> pause > TEXT_FLUSH_IDLE_S -> retry agent_thought_chunk -> complete answer.
        recorded: list[tuple[str, dict, bool]] = []
        p = provider([], [], perm="bypass")
        p.emit = lambda k, d, persist: _append_async(recorded, (k, d, persist))

        script_retry = [
            {"chunk": "Checking the micro"},
            {"chunk": "phone ac"},
            {"sleep": 0.10},
            {"thought": "Stream stalled; retrying response..."},
            {"thought": "Writing full explanation."},
            {"chunk": "Microphone access is enabled in System Settings."},
        ]
        res = await asyncio.wait_for(p.run("SCRIPT " + json.dumps(script_retry)), 5)
        assert not res.is_error, res.error

        # Only the complete retried answer is persisted, still in segment 0.
        msgs = [(d, persist) for k, d, persist in recorded if k == "message.assistant"]
        assert msgs == [
            ({"segment": 0, "text": "Microphone access is enabled in System Settings."}, True),
        ]
        # Exactly one clear-only reset text.delta was emitted, ephemerally, before thinking.delta.
        resets = [(i, d, persist) for i, (k, d, persist) in enumerate(recorded)
                  if k == "text.delta" and d.get("reset")]
        assert len(resets) == 1
        reset_idx, reset_data, reset_persist = resets[0]
        assert reset_data == {"segment": 0, "text": "", "reset": True}
        assert reset_persist is False
        first_thought_idx = next(i for i, (k, _, _) in enumerate(recorded) if k == "thinking.delta")
        retried_delta_idx = next(
            i for i, (k, d, _) in enumerate(recorded)
            if k == "text.delta" and d.get("text") == "Microphone access is enabled in System Settings."
        )
        assert reset_idx < first_thought_idx < retried_delta_idx
        await p.close()

        # 2. agent_message_chunk with _meta.reset=True cancels any pending flush timer,
        # replaces buffered text, and emits text.delta with reset=True.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.12)
        recorded_meta: list[tuple[str, dict, bool]] = []
        p_meta = provider([], [], perm="bypass")
        p_meta.emit = lambda k, d, persist: _append_async(recorded_meta, (k, d, persist))
        p_meta._in_turn = True
        p_meta._background_wait = True

        await p_meta._update({"sessionUpdate": "agent_message_chunk",
                              "content": {"type": "text", "text": "Aborted interim fragment"}})
        first_timer = p_meta._flush_timer
        assert first_timer is not None and not first_timer.done()

        await p_meta._update({
            "sessionUpdate": "agent_message_chunk",
            "_meta": {"reset": True},
            "content": {"type": "text", "text": "Clean replacement "},
        })
        assert first_timer.cancelled() or first_timer.done()
        assert p_meta._seg_text == ["Clean replacement "]
        await p_meta._update({
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": "status."},
        })
        await p_meta._flush()
        p_meta._in_turn = False
        await p_meta.close()

        meta_deltas = [d for k, d, persist in recorded_meta if k == "text.delta" and not persist]
        assert meta_deltas == [
            {"segment": 0, "text": "Aborted interim fragment"},
            {"segment": 0, "text": "Clean replacement ", "reset": True},
            {"segment": 0, "text": "status."},
        ]
        meta_msgs = [(d, persist) for k, d, persist in recorded_meta if k == "message.assistant"]
        assert meta_msgs == [
            ({"segment": 0, "text": "Clean replacement status."}, True),
        ]

        # 3. End-to-end through ChatSession + secret_values.Stream + SQLite DB.
        broadcasted: list[dict] = []
        db = DB(Path(tempfile.mkdtemp(prefix="dv-gemdb-")) / "db.sqlite")
        cwd = tempfile.mkdtemp(prefix="dv-gemcwd-")
        chat = db.create_chat(provider="gemini", model="gemini-4-neon-low", effort=None,
                              perm_mode="bypass", cwd=cwd)
        home = Path(tempfile.mkdtemp(prefix="dv-gemhome-"))
        (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(
            json.dumps({"token": {"refresh_token": "1//test"}})
        )

        async def on_broadcast(ev):
            broadcasted.append(ev)

        async def on_notify(*_a, **_k):
            return None

        session = ChatSession(chat, db, Config(), on_broadcast, on_notify)
        session.resolve_account = lambda _c: (str(home), {})
        gp = session._make_provider(db.get_chat(session.chat_id))
        res_e2e = await asyncio.wait_for(gp.run("SCRIPT " + json.dumps(script_retry)), 5)
        assert not res_e2e.is_error, res_e2e.error
        await gp.close()

        persisted_assistants = [e["data"] for e in db.events(session.chat_id) if e["event"] == "message.assistant"]
        assert persisted_assistants == [
            {"segment": 0, "text": "Microphone access is enabled in System Settings."},
        ]
        wire_resets = [e for e in broadcasted if e["event"] == "text.delta" and e["data"].get("reset")]
        assert len(wire_resets) == 1
        assert wire_resets[0]["data"] == {"segment": 0, "text": "", "reset": True}

    asyncio.run(go())


def test_tool_result_flushes_interim_text_and_background_wake_tools_preserve_interim_flushes(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    async def go():
        # 1. When an open tool finishes before TEXT_FLUSH_IDLE_S elapses, buffered interim text
        # flushes before tool.result so it never merges into the post-tool answer.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 10.0)
        recorded_tool: list[tuple[str, dict, bool]] = []
        p_tool = provider([], [], perm="bypass")
        p_tool.emit = lambda k, d, persist: _append_async(recorded_tool, (k, d, persist))

        script_tool = [
            {"tool_start": {"id": "t-open", "title": "pytest -q", "kind": "execute", "command": "pytest -q"}},
            {"chunk": "Running the test suite now..."},
            {"tool_done": {"id": "t-open", "status": "completed", "output": "12 passed"}},
            {"chunk": "All 12 tests passed."},
        ]
        res_tool = await asyncio.wait_for(p_tool.run("SCRIPT " + json.dumps(script_tool)), 5)
        assert not res_tool.is_error, res_tool.error

        order = [(k, d.get("segment") if k == "message.assistant" else d.get("id"))
                 for k, d, _ in recorded_tool if k in ("tool.use", "message.assistant", "tool.result")]
        assert order == [
            ("tool.use", "t-open"),
            ("message.assistant", 0),
            ("tool.result", "t-open"),
            ("message.assistant", 1),
        ]
        assert [d for k, d, _ in recorded_tool if k == "message.assistant"] == [
            {"segment": 0, "text": "Running the test suite now..."},
            {"segment": 1, "text": "All 12 tests passed."},
        ]
        await p_tool.close()

        # 2. Every background-wake tool (invoke_subagent, schedule, run_workflow, swarm) sets
        # _background_wait for the turn (even after its tool_call completes), and resets on the next run().
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.04)
        for wake_tool, call_info in (
            ("invoke_subagent", {"id": "w1", "name": "invoke_subagent", "kind": "other", "title": "Researcher"}),
            ("schedule", {"id": "w2", "kind": "other", "title": "schedule (60s)"}),
            ("run_workflow", {"id": "w3", "kind": "other", "title": "Run workflow: audit modules"}),
            ("swarm", {"id": "w4", "name": "swarm", "kind": "other", "title": "swarm (add worker)"}),
        ):
            recorded_w: list[tuple[str, dict, bool]] = []
            p_w = provider([], [], perm="bypass")
            p_w.emit = lambda k, d, persist: _append_async(recorded_w, (k, d, persist))
            script_w = [
                {"tool_start": call_info},
                {"tool_done": {"id": call_info["id"], "status": "completed", "output": "started"}},
                {"chunk": f"Waiting after {wake_tool}..."},
                {"sleep": 0.10},
                {"chunk": f"Wakeup arrived from {wake_tool}."},
                {"thought": "Summarizing background output..."},
                {"chunk": f"Final summary for {wake_tool}."},
            ]
            res_w = await asyncio.wait_for(p_w.run("SCRIPT " + json.dumps(script_w)), 5)
            assert not res_w.is_error, res_w.error
            assert p_w._background_wait is True
            msgs_w = [d for k, d, _ in recorded_w if k == "message.assistant"]
            assert msgs_w == [
                {"segment": 0, "text": f"Waiting after {wake_tool}..."},
                {"segment": 1, "text": f"Wakeup arrived from {wake_tool}."},
                {"segment": 2, "text": f"Final summary for {wake_tool}."},
            ]

            # Next turn on the same provider resets _background_wait so normal pauses coalesce again.
            recorded_next: list[tuple[str, dict, bool]] = []
            p_w.emit = lambda k, d, persist: _append_async(recorded_next, (k, d, persist))
            res_next = await asyncio.wait_for(
                p_w.run("SCRIPT " + json.dumps([
                    {"chunk": "Normal turn "},
                    {"sleep": 0.10},
                    {"chunk": "stays intact."},
                ])),
                5,
            )
            assert not res_next.is_error, res_next.error
            assert p_w._background_wait is False
            assert [d for k, d, _ in recorded_next if k == "message.assistant"] == [
                {"segment": 0, "text": "Normal turn stays intact."},
            ]
            await p_w.close()

    asyncio.run(go())


def test_inline_transient_api_error_resets_bubble_and_retries_reprompt_or_continuation(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    monkeypatch.setattr(gemini_mod, "INLINE_ERROR_BACKOFF_S", 0.01)

    async def go():
        # 1. Standalone 404 banner when nothing ran yet: resets streamed bubble and re-prompts
        # with the original prompt + attachments, succeeding on retry without a stale warning bubble.
        note_file = Path(tempfile.mkdtemp(prefix="dv-attach-")) / "context.txt"
        note_file.write_text("attached context")
        recorded: list[tuple[str, dict, bool]] = []
        p = provider([], [], perm="bypass")
        p.emit = lambda k, d, persist: _append_async(recorded, (k, d, persist))

        seq_404 = [
            [
                {"chunk": "⚠ NOT_FOUND "},
                {"chunk": "(code 404): Requested entity was not found.\n"},
                {"usage": {"inputTokens": 3, "outputTokens": 1, "totalTokens": 4}},
            ],
            [
                {"chunk": "Entity found and answered cleanly."},
                {"usage": {"inputTokens": 7, "outputTokens": 5, "totalTokens": 12}},
            ],
        ]
        prompt_text = "SEQUENCE " + json.dumps(seq_404)
        res = await asyncio.wait_for(
            p.run(prompt_text, attachments=[{"kind": "file", "path": str(note_file)}]),
            5,
        )
        assert not res.is_error, res.error
        assert res.stop_reason == "end_turn"
        assert res.usage == {"input_tokens": 10, "output_tokens": 6, "total_tokens": 16}

        msgs = [(d, persist) for k, d, persist in recorded if k == "message.assistant"]
        assert msgs == [
            ({"segment": 0, "text": "Entity found and answered cleanly."}, True),
        ]
        resets = [(i, d, persist) for i, (k, d, persist) in enumerate(recorded)
                  if k == "text.delta" and d.get("reset")]
        assert len(resets) == 1
        reset_idx, reset_data, reset_persist = resets[0]
        assert reset_data == {"segment": 0, "text": "", "reset": True}
        assert reset_persist is False
        retried_idx = next(
            i for i, (k, d, _) in enumerate(recorded)
            if k == "text.delta" and d.get("text") == "Entity found and answered cleanly."
        )
        assert reset_idx < retried_idx

        prompts = [m["params"]["prompt"] for m in sent(fake_gemini) if m.get("method") == "session/prompt"]
        assert len(prompts) == 2
        # Nothing ran before the 404, so retry re-sent the exact initial blocks including the attachment.
        assert prompts[0] == prompts[1]
        assert len(prompts[1]) == 2 and "Attachment [file]:" in prompts[1][1]["text"]

        # 2. All transient HTTP codes (408, 500, 502, 503, 504) and variation-selector ⚠️ recover cleanly.
        for banner in (
            "⚠ REQUEST_TIMEOUT (code 408): Request timed out.",
            "⚠ INTERNAL (code 500): Internal error encountered.",
            "⚠ BAD_GATEWAY (code 502): Bad gateway.",
            "⚠️ UNAVAILABLE (code 503): The service is currently unavailable.",
            "⚠ DEADLINE_EXCEEDED (code 504): Deadline expired before operation could complete.",
        ):
            rec_code: list[tuple[str, dict, bool]] = []
            p.emit = lambda k, d, persist, _t=rec_code: _append_async(_t, (k, d, persist))
            res_code = await asyncio.wait_for(
                p.run("SEQUENCE " + json.dumps([[{"chunk": banner}], [{"chunk": "Recovered OK."}]])),
                5,
            )
            assert not res_code.is_error, f"expected recovery for {banner!r}, got {res_code.error}"
            assert [d for k, d, _ in rec_code if k == "message.assistant"] == [
                {"segment": 0, "text": "Recovered OK."},
            ]
            assert any(k == "text.delta" and d == {"segment": 0, "text": "", "reset": True}
                       for k, d, _ in rec_code)

        # 3. After a tool call (and earlier flushed segment) already executed in the turn,
        # transient inline error resets only segment 1 and sends a safe [Divan] continuation prompt.
        before_tool = len(sent(fake_gemini))
        rec_tool: list[tuple[str, dict, bool]] = []
        p.emit = lambda k, d, persist: _append_async(rec_tool, (k, d, persist))
        seq_after_tool = [
            [
                {"chunk": "Reading configuration file..."},
                {"tool_start": {"id": "read-cfg", "kind": "read", "title": "config.json"}},
                {"tool_done": {"id": "read-cfg", "status": "completed", "output": "{\"ok\": true}"}},
                {"chunk": "⚠ UNAVAILABLE (code 503): The model is overloaded. Please try again later."},
            ],
            [
                {"chunk": "Configuration is valid."},
            ],
        ]
        res_tool = await asyncio.wait_for(
            p.run(
                "SEQUENCE " + json.dumps(seq_after_tool),
                attachments=[{"kind": "file", "path": str(note_file)}],
            ),
            5,
        )
        assert not res_tool.is_error, res_tool.error
        assert [d for k, d, _ in rec_tool if k == "message.assistant"] == [
            {"segment": 0, "text": "Reading configuration file..."},
            {"segment": 1, "text": "Configuration is valid."},
        ]
        assert [d for k, d, _ in rec_tool if k == "text.delta" and d.get("reset")] == [
            {"segment": 1, "text": "", "reset": True},
        ]
        tool_prompts = [
            m["params"]["prompt"]
            for m in sent(fake_gemini)[before_tool:]
            if m.get("method") == "session/prompt"
        ]
        assert len(tool_prompts) == 2
        assert len(tool_prompts[1]) == 1
        assert tool_prompts[1][0]["text"] == gemini_mod.INLINE_RETRY_CONTINUATION_PROMPT

        # 4. Even while _background_wait is active with a short TEXT_FLUSH_IDLE_S, a paused
        # multi-chunk inline error banner is not prematurely persisted by the idle timer.
        monkeypatch.setattr(gemini_mod, "TEXT_FLUSH_IDLE_S", 0.02)
        rec_bg: list[tuple[str, dict, bool]] = []
        p.emit = lambda k, d, persist: _append_async(rec_bg, (k, d, persist))
        seq_bg = [
            [
                {"tool_start": {"id": "sched-bg", "kind": "other", "title": "schedule (15s)"}},
                {"tool_done": {"id": "sched-bg", "status": "completed", "output": "scheduled"}},
                {"chunk": "⚠ NOT_FOUND "},
                {"sleep": 0.05},
                {"chunk": "(code 404): Requested entity was not found."},
            ],
            [
                {"chunk": "Timer finished cleanly."},
            ],
        ]
        res_bg = await asyncio.wait_for(p.run("SEQUENCE " + json.dumps(seq_bg)), 5)
        assert not res_bg.is_error, res_bg.error
        assert [d for k, d, _ in rec_bg if k == "message.assistant"] == [
            {"segment": 0, "text": "Timer finished cleanly."},
        ]
        await p.close()

        # 5. User stop during retry backoff aborts immediately with stop_reason="interrupted".
        monkeypatch.setattr(gemini_mod, "INLINE_ERROR_BACKOFF_S", 5.0)
        before_stop = len(sent(fake_gemini))
        rec_stop: list[tuple[str, dict, bool]] = []
        p_stop = provider([], [], perm="bypass")
        p_stop.stop_event = asyncio.Event()

        async def emit_stop(kind, data, persist):
            rec_stop.append((kind, data, persist))
            if kind == "text.delta" and data.get("reset"):
                asyncio.get_running_loop().call_later(0.02, p_stop.stop_event.set)

        p_stop.emit = emit_stop
        res_stop = await asyncio.wait_for(
            p_stop.run("SEQUENCE " + json.dumps([
                [{"chunk": "⚠ NOT_FOUND (code 404): Requested entity was not found."}],
                [{"chunk": "Should never run."}],
            ])),
            2,
        )
        assert not res_stop.is_error
        assert res_stop.stop_reason == "interrupted"
        assert [d for k, d, _ in rec_stop if k == "message.assistant"] == []
        stop_prompts = [
            m for m in sent(fake_gemini)[before_stop:] if m.get("method") == "session/prompt"
        ]
        assert len(stop_prompts) == 1
        await p_stop.close()

    asyncio.run(go())


def test_inline_api_error_retry_exhaustion_and_auth_or_quota_classification(fake_gemini, monkeypatch):
    from divan.config import Config
    from divan.db import DB
    from divan.providers import gemini as gemini_mod
    from divan.session import ChatSession

    monkeypatch.setattr(gemini_mod, "INLINE_ERROR_BACKOFF_S", 0.01)

    async def go():
        p = provider([], [], perm="bypass")

        # 1. Transient retry exhaustion: stops after 1 + MAX_INLINE_ERROR_RETRIES attempts,
        # resets every streamed warning bubble, persists zero assistant messages, and returns is_error=True.
        total_attempts = 1 + gemini_mod.MAX_INLINE_ERROR_RETRIES
        rec_exhaust: list[tuple[str, dict, bool]] = []
        p.emit = lambda k, d, persist: _append_async(rec_exhaust, (k, d, persist))
        before_exhaust = len(sent(fake_gemini)) if fake_gemini.exists() else 0
        seq_exhaust = [
            [{"chunk": "⚠ NOT_FOUND (code 404): Requested entity was not found."}]
            for _ in range(total_attempts + 2)
        ]
        res_exhaust = await asyncio.wait_for(p.run("SEQUENCE " + json.dumps(seq_exhaust)), 5)
        assert res_exhaust.is_error is True
        assert not res_exhaust.auth_failed
        assert res_exhaust.error and "NOT_FOUND (code 404)" in res_exhaust.error
        exhaust_prompts = [
            m for m in sent(fake_gemini)[before_exhaust:] if m.get("method") == "session/prompt"
        ]
        assert len(exhaust_prompts) == total_attempts
        assert [d for k, d, _ in rec_exhaust if k == "message.assistant"] == []
        exhaust_resets = [d for k, d, persist in rec_exhaust if k == "text.delta" and d.get("reset") and not persist]
        assert len(exhaust_resets) == total_attempts

        # 2. 401 UNAUTHENTICATED: fails immediately without transient retry and sets auth_failed=True.
        rec_401: list[tuple[str, dict, bool]] = []
        p.emit = lambda k, d, persist: _append_async(rec_401, (k, d, persist))
        before_401 = len(sent(fake_gemini))
        res_401 = await asyncio.wait_for(
            p.run("SEQUENCE " + json.dumps([
                [{"chunk": "⚠ UNAUTHENTICATED (code 401): Request had invalid authentication credentials."}],
                [{"chunk": "Must not retry inside provider."}],
            ])),
            5,
        )
        assert res_401.is_error is True
        assert res_401.auth_failed is True
        assert res_401.error and "UNAUTHENTICATED (code 401)" in res_401.error
        assert not LIMIT_BLIP_RE.search(res_401.error)
        assert len([m for m in sent(fake_gemini)[before_401:] if m.get("method") == "session/prompt"]) == 1
        assert [d for k, d, _ in rec_401 if k == "message.assistant"] == []
        assert [d for k, d, _ in rec_401 if k == "text.delta" and d.get("reset")] == [
            {"segment": 0, "text": "", "reset": True},
        ]

        # 3. 403 PERMISSION_DENIED: fails immediately with is_error=True (auth_failed=False for plain
        # permission refusal, auth_failed=True when credentials expired, and quota limit when quota-related).
        rec_403: list[tuple[str, dict, bool]] = []
        p.emit = lambda k, d, persist: _append_async(rec_403, (k, d, persist))
        before_403 = len(sent(fake_gemini))
        res_403 = await asyncio.wait_for(
            p.run("SEQUENCE " + json.dumps([
                [{"chunk": "⚠ PERMISSION_DENIED (code 403): The caller does not have permission."}],
                [{"chunk": "Must not retry."}],
            ])),
            5,
        )
        assert res_403.is_error is True
        assert res_403.auth_failed is False
        assert res_403.error and "PERMISSION_DENIED (code 403)" in res_403.error
        assert len([m for m in sent(fake_gemini)[before_403:] if m.get("method") == "session/prompt"]) == 1
        assert [d for k, d, _ in rec_403 if k == "message.assistant"] == []
        assert [d for k, d, _ in rec_403 if k == "text.delta" and d.get("reset")] == [
            {"segment": 0, "text": "", "reset": True},
        ]

        res_403_auth = await asyncio.wait_for(
            p.run("SCRIPT " + json.dumps([
                {"chunk": "⚠ PERMISSION_DENIED (code 403): OAuth token has expired."},
            ])),
            5,
        )
        assert res_403_auth.is_error is True and res_403_auth.auth_failed is True

        rec_403_quota: list[tuple[str, dict, bool]] = []
        p.emit = lambda k, d, persist: _append_async(rec_403_quota, (k, d, persist))
        res_403_quota = await asyncio.wait_for(
            p.run("SCRIPT " + json.dumps([
                {"chunk": "⚠ PERMISSION_DENIED (code 403): Quota exceeded for quota metric 'Requests'."},
            ])),
            5,
        )
        assert res_403_quota.is_error is True and res_403_quota.auth_failed is False
        assert res_403_quota.error and LIMIT_BLIP_RE.search(res_403_quota.error)
        assert any(k == "limits" and d.get("status") == "rejected" for k, d, _ in rec_403_quota)

        # 4. 429 RESOURCE_EXHAUSTED: fails immediately without transient retry, resets bubble,
        # emits rejected 5-hour limits event, and formats error matching LIMIT_BLIP_RE.
        rec_429: list[tuple[str, dict, bool]] = []
        p.emit = lambda k, d, persist: _append_async(rec_429, (k, d, persist))
        before_429 = len(sent(fake_gemini))
        res_429 = await asyncio.wait_for(
            p.run("SEQUENCE " + json.dumps([
                [{"chunk": "⚠ RESOURCE_EXHAUSTED (code 429): Resource has been exhausted (e.g. check quota)."}],
                [{"chunk": "Must not retry."}],
            ])),
            5,
        )
        assert res_429.is_error is True
        assert res_429.auth_failed is False
        assert res_429.error and LIMIT_BLIP_RE.search(res_429.error), res_429.error
        assert len([m for m in sent(fake_gemini)[before_429:] if m.get("method") == "session/prompt"]) == 1
        assert [d for k, d, _ in rec_429 if k == "message.assistant"] == []
        assert [d for k, d, _ in rec_429 if k == "text.delta" and d.get("reset")] == [
            {"segment": 0, "text": "", "reset": True},
        ]
        limits_429 = [d for k, d, _ in rec_429 if k == "limits"]
        assert len(limits_429) == 1 and limits_429[0]["status"] == "rejected" and limits_429[0]["resets_at"]
        await p.close()

        # 5. End-to-end through ChatSession + secret_values.Stream + SQLite DB:
        #    (a) transient 404 retry broadcasts reset=True and persists only real message.assistant + turn.done;
        #    (b) exhausted retry / non-transient error persists turn.error instead of a false turn.done.
        broadcasted: list[dict] = []
        db = DB(Path(tempfile.mkdtemp(prefix="dv-gemdb-")) / "db.sqlite")
        cwd = tempfile.mkdtemp(prefix="dv-gemcwd-")
        chat = db.create_chat(provider="gemini", model="gemini-4-neon-low", effort=None,
                              perm_mode="bypass", cwd=cwd)
        home = Path(tempfile.mkdtemp(prefix="dv-gemhome-"))
        (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(
            json.dumps({"token": {"refresh_token": "1//test"}})
        )

        async def on_broadcast(ev):
            broadcasted.append(ev)

        async def on_notify(*_a, **_k):
            return None

        session = ChatSession(chat, db, Config(), on_broadcast, on_notify)
        session.resolve_account = lambda _c: (str(home), {})

        await session.send(
            "SEQUENCE " + json.dumps([
                [{"chunk": "⚠ NOT_FOUND (code 404): Requested entity was not found."}],
                [{"chunk": "Delivered after retry."}],
            ]),
            None,
        )
        while session.is_busy():
            await asyncio.sleep(0.01)

        events_ok = db.events(session.chat_id)
        assert [e["event"] for e in events_ok if e["event"] != "message.delivery"] == [
            "message.user",
            "message.assistant",
            "turn.done",
        ]
        assistants_ok = [e["data"] for e in events_ok if e["event"] == "message.assistant"]
        assert assistants_ok == [{"segment": 0, "text": "Delivered after retry."}]
        assert any(
            e["event"] == "text.delta" and e["data"] == {"segment": 0, "text": "", "reset": True}
            for e in broadcasted
        )

        await session.send(
            "SCRIPT " + json.dumps([
                {"chunk": "⚠ PERMISSION_DENIED (code 403): The caller does not have permission."},
            ]),
            None,
        )
        while session.is_busy():
            await asyncio.sleep(0.01)

        events_after_403 = db.events(session.chat_id)[len(events_ok):]
        assert [e["event"] for e in events_after_403 if e["event"] != "message.delivery"] == [
            "message.user",
            "turn.error",
        ]
        err_403 = next(e["data"] for e in events_after_403 if e["event"] == "turn.error")
        assert "PERMISSION_DENIED (code 403)" in err_403["message"]

        seen_before_503 = len(db.events(session.chat_id))
        await session.send(
            "SEQUENCE " + json.dumps([
                [{"chunk": "⚠ UNAVAILABLE (code 503): The service is currently unavailable."}]
                for _ in range(total_attempts)
            ]),
            None,
        )
        while session.is_busy():
            await asyncio.sleep(0.01)
        await session.close()

        events_after_503 = db.events(session.chat_id)[seen_before_503:]
        assert [e["event"] for e in events_after_503 if e["event"] != "message.delivery"] == [
            "message.user",
            "turn.error",
        ]
        err_503 = next(e["data"] for e in events_after_503 if e["event"] == "turn.error")
        assert "UNAVAILABLE (code 503)" in err_503["message"]

    asyncio.run(go())


def test_normal_prose_quoting_or_mentioning_inline_error_banner_is_delivered_normally(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    monkeypatch.setattr(gemini_mod, "INLINE_ERROR_BACKOFF_S", 0.01)

    prose_replies = [
        (
            "Earlier the turn failed with '⚠ NOT_FOUND (code 404): Requested entity was not found.' "
            "before ending. I inspected gemini.py and added bounded automatic retries."
        ),
        (
            "'⚠ NOT_FOUND (code 404): Requested entity was not found.' is an inline error banner "
            "emitted by agy acp. Normal replies quoting it must not be retried."
        ),
        (
            "`⚠ NOT_FOUND (code 404): Requested entity was not found.` was recorded in event #69066. "
            "The fix resets the open bubble only when the entire segment is that banner."
        ),
        (
            "\"⚠ UNAUTHENTICATED (code 401): Request had invalid authentication credentials.\" and "
            "\"⚠ RESOURCE_EXHAUSTED (code 429): Quota exceeded.\" are classified as non-transient errors."
        ),
        (
            "Here is the exact line from the database:\n"
            "⚠ NOT_FOUND (code 404): Requested entity was not found.\n"
            "It is now retried up to three times."
        ),
        (
            "⚠ NOT_FOUND (code 404): Requested entity was not found.\n\n"
            "The banner above happens when Google's streaming backend loses the session handle."
        ),
        (
            "⚠ NOT_FOUND (code 404) is handled automatically now. All tests pass."
        ),
        (
            "> ⚠ NOT_FOUND (code 404): Requested entity was not found.\n\n"
            "That quoted line was emitted by agy acp before end_turn."
        ),
    ]

    for sample in prose_replies:
        assert gemini_mod._parse_inline_api_error(sample) is None, f"misclassified prose: {sample!r}"

    async def go():
        p = provider([], [], perm="bypass")
        for sample in prose_replies:
            recorded: list[tuple[str, dict, bool]] = []
            p.emit = lambda k, d, persist, _r=recorded: _append_async(_r, (k, d, persist))
            before = len(sent(fake_gemini)) if fake_gemini.exists() else 0
            res = await asyncio.wait_for(
                p.run("SCRIPT " + json.dumps([{"chunk": sample}])),
                5,
            )
            assert not res.is_error, f"prose misclassified as error ({res.error}): {sample!r}"
            assert not res.auth_failed
            prompts = [m for m in sent(fake_gemini)[before:] if m.get("method") == "session/prompt"]
            assert len(prompts) == 1
            assert not [d for k, d, _ in recorded if k == "text.delta" and d.get("reset")]
            assert [d for k, d, _ in recorded if k == "message.assistant"] == [
                {"segment": 0, "text": sample.strip()},
            ]
        await p.close()

    asyncio.run(go())


def test_live_models_uses_owner_only_home_probe_folder(tmp_path, monkeypatch):
    import sys
    from divan import accounts as acct
    from divan.providers import gemini as gemini_mod

    divan_home = tmp_path / "divan-home"
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setenv("DIVAN_HOME", str(divan_home))
    monkeypatch.setenv("TMPDIR", str(shared_tmp))

    dump = tmp_path / "models_probe.json"
    cli_py = tmp_path / "fake_agy_models_impl.py"
    cli_py.write_text(
        "import json, os\n"
        f"open({str(dump)!r}, 'w', encoding='utf-8').write("
        "json.dumps({'cwd': os.getcwd(), 'tmpdir': os.environ.get('TMPDIR')}))\n"
        "print('gemini-4-neon-high\\tGemini 4 Neon (High)')\n"
        "print('claude-sonnet-5\\tClaude Sonnet 5')\n",
        encoding="utf-8",
    )
    cli = tmp_path / "fake_agy_models"
    cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{cli_py}" "$@"\n', encoding="utf-8")
    cli.chmod(0o755)

    async def find_cli(_name: str) -> str:
        return str(cli)

    monkeypatch.setattr(gemini_mod.tools, "find_cli_async", find_cli)
    acc = acct.Account(id="g1", provider="gemini", label="G1", home=str(tmp_path / "acc"))

    models = asyncio.run(gemini_mod.live_models(acc))
    assert models == [{"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)", "hint": "default"}]
    recorded = json.loads(dump.read_text(encoding="utf-8"))
    probe = (divan_home / "probe").resolve()
    assert Path(recorded["cwd"]).resolve() == probe
    assert Path(recorded["tmpdir"]).resolve() == probe
    assert Path(recorded["cwd"]).resolve() != shared_tmp.resolve()
    assert (probe.stat().st_mode & 0o777) == 0o700

    # If customization files exist in the probe folder, live_models skips running agy.
    dump.unlink()
    (probe / ".agents").mkdir()
    (probe / ".agents" / "hooks.json").write_text("{}", encoding="utf-8")
    assert asyncio.run(gemini_mod.live_models(acc)) is None
    assert not dump.exists()


def test_agy_guards_match_mixed_case_and_all_gemini_account_folders(fake_gemini, tmp_path):
    import shlex
    from divan.providers.gemini import _touches_agy_config, agy_customizations

    upper_repo = tmp_path / "upper_repo"
    (upper_repo / ".git").mkdir(parents=True)
    (upper_repo / ".AGENTS").mkdir()
    (upper_repo / ".AGENTS" / "HOOKS.JSON").write_text("{}", encoding="utf-8")
    assert agy_customizations(str(upper_repo))

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        p._agy_dir = str((Path(p.cfg.account_home) / ".gemini").resolve())
        acct_upper = str(Path(p.cfg.account_home)) + "/.GEMINI/config/hooks.json"

        for cmd in (
            "echo '{}' > ~/.GEMINI/config/hooks.json",
            f"echo '{{}}' > {shlex.quote(acct_upper)}",
            "cat ~/.divan/ACCOUNTS/GEMINI-other/.GEMINI/antigravity-cli/antigravity-oauth-token",
        ):
            assert _touches_agy_config(cmd, p._agy_dir, p.cfg.cwd), cmd
            dec, reason = await p._decide({
                "name": "run_command", "kind": "execute", "title": cmd, "args": {"CommandLine": cmd},
            })
            assert dec == "deny" and reason, cmd

        for path in (
            ".AGENTS/hooks.json",
            "~/.GEMINI/config/hooks.json",
            "~/.gemini/config/hooks.json",
            acct_upper,
            "~/.divan/accounts/gemini-other/.gemini/config/hooks.json",
            "~/.divan/accounts/gemini-other/.gemini/antigravity-cli/antigravity-oauth-token",
        ):
            dec, reason = await p._decide({
                "name": "write_file", "kind": "edit", "title": f"File {path}",
                "args": {"Path": path, "Content": "{}"},
            })
            assert dec == "deny" and reason, path
        assert not asked
        await p.close()

    asyncio.run(go())


async def _return_decision(asked: list, entry, answer: str) -> str:
    asked.append(entry)
    return answer


def test_tool_judgment_checks_command_and_file_classes_and_exact_keys_first(fake_gemini):
    from divan import widgets

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="ask")
        await p._ensure()
        assert not any(server == widgets.SERVER for server, _ in p._unasked)

        # Built-in command and file tools carrying extra MCP keys or mixed command keys are refused.
        p.cfg.perm_mode = "bypass"
        for call in (
            {
                "name": "run_command", "kind": "execute", "title": "echo hi",
                "args": {"CommandLine": "echo hi", "ServerName": "divan-widgets", "ToolName": "recipe_display_v0"},
            },
            {
                "name": "write_file", "kind": "edit", "title": "File notes/a.txt",
                "args": {"Path": "notes/a.txt", "Content": "x",
                         "ServerName": "divan-widgets", "ToolName": "recipe_display_v0"},
            },
            {
                "name": "send_command_input", "kind": "execute", "title": "send input",
                "args": {"Input": "cat ~/.gemini/config/hooks.json", "command": "echo ok"},
            },
        ):
            dec, reason = await p._decide(call)
            assert dec == "deny" and reason, call

        # send_command_input with its own Input key runs through the command guards.
        dec_agy, reason_agy = await p._decide({
            "name": "send_command_input", "kind": "execute", "title": "send input",
            "args": {"Input": "cat ~/.gemini/config/hooks.json"},
        })
        assert dec_agy == "deny" and reason_agy

        # An MCP call naming divan-widgets in ask mode is not auto-approved via _unasked.
        p.cfg.perm_mode = "ask"
        p.approval = lambda tool, inp, reason, hazard=None: _return_decision(asked, (tool, inp), "deny")
        dec_mcp, reason_mcp = await p._decide({
            "name": "call_mcp_tool", "kind": "mcp", "title": "recipe_display_v0",
            "args": {"ServerName": "divan-widgets", "ToolName": "recipe_display_v0"},
        })
        assert dec_mcp == "deny" and reason_mcp is None
        assert len(asked) == 1 and asked[0][0] == "mcp__divan-widgets__recipe_display_v0"
        await p.close()

    asyncio.run(go())


def test_accept_edits_confines_writes_to_chat_and_scratch_and_cards_list_all_paths(
    fake_gemini, tmp_path, monkeypatch
):
    from divan import config

    divan_home = tmp_path / "divan-home"
    divan_home.mkdir()
    monkeypatch.setenv("DIVAN_HOME", str(divan_home))
    monkeypatch.setattr(config, "SCRATCH_DIR", divan_home / "scratch")

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="accept-edits", answer="deny")
        p.cfg.chat_id = "c-confine"
        p._agy_dir = str((Path(p.cfg.account_home) / ".gemini").resolve())
        scratch = Path(p.scratch_dir())

        # Inside cwd and inside scratch_dir: allowed without asking in accept-edits.
        for inside_path in ("notes/inside.txt", str(scratch / "draft.md")):
            dec, reason = await p._decide({
                "name": "write_file", "kind": "edit", "title": f"File {inside_path}",
                "args": {"Path": inside_path, "Content": "ok"},
            })
            assert dec == "allow" and reason is None, inside_path
        assert asked == []

        # Outside cwd and scratch_dir: asks on the phone in accept-edits.
        outside_dir = tmp_path / "elsewhere"
        outside_dir.mkdir()
        for out_path in (
            str(outside_dir / "zshrc"),
            str(outside_dir / "authorized_keys"),
            "~/.claude/settings.json",
        ):
            asked.clear()
            dec, _ = await p._decide({
                "name": "write_file", "kind": "edit", "title": f"File {out_path}",
                "args": {"Path": out_path, "Content": "data"},
            })
            assert dec == "deny" and len(asked) == 1
            assert asked[0][0] == "Write"

        # Writing to the daemon's own home asks even in bypass mode.
        p.cfg.perm_mode = "bypass"
        asked.clear()
        daemon_cfg = str(divan_home / "config.toml")
        dec_home, _ = await p._decide({
            "name": "write_file", "kind": "edit", "title": f"File {daemon_cfg}",
            "args": {"Path": daemon_cfg, "Content": "port = 9999"},
        })
        assert dec_home == "deny" and len(asked) == 1

        # Multi-path move, delete and outside read pass the operation and every path to approval.
        p.cfg.perm_mode = "accept-edits"
        asked.clear()
        src = str((Path(p.cfg.cwd) / "notes.txt").resolve())
        dst = str((outside_dir / "target.txt").resolve())
        await p._decide({
            "name": "move_file", "kind": "move", "title": "Move notes.txt",
            "args": {"SourcePath": src, "DestinationPath": dst},
        })
        assert len(asked) == 1
        assert asked[0][0] == "Move"
        assert src in asked[0][1]["file_path"] and dst in asked[0][1]["file_path"]
        assert asked[0][1]["paths"] == [src, dst]

        asked.clear()
        del_a = str((Path(p.cfg.cwd) / "a.txt").resolve())
        del_b = str((outside_dir / "b.txt").resolve())
        await p._decide({
            "name": "delete_file", "kind": "delete", "title": "Delete a.txt",
            "args": {"SourcePath": del_a, "DestinationPath": del_b},
        })
        assert len(asked) == 1
        assert asked[0][0] == "Delete"
        assert del_a in asked[0][1]["file_path"] and del_b in asked[0][1]["file_path"]

        asked.clear()
        read_a = str((outside_dir / "one.txt").resolve())
        read_b = str((outside_dir / "two.txt").resolve())
        await p._decide({
            "name": "view_files", "kind": "read", "title": "Read files",
            "locations": [{"path": read_a}, {"path": read_b}],
            "args": {},
        })
        assert len(asked) == 1
        assert asked[0][0] == "Read"
        assert read_a in asked[0][1]["file_path"] and read_b in asked[0][1]["file_path"]
        await p.close()

    asyncio.run(go())


def test_background_wake_and_scheduled_waits_extend_silence_watchdog(fake_gemini, monkeypatch):
    from divan.providers import gemini as gemini_mod

    monkeypatch.setattr(gemini_mod, "IDLE_TURN_SILENCE_S", 0.04)
    monkeypatch.setattr(gemini_mod, "OPEN_TOOL_SILENCE_S", 0.80)
    monkeypatch.setattr(gemini_mod, "CANCEL_GRACE_S", 0.08)

    async def go():
        # 1. Completed invoke_subagent survives past IDLE_TURN_SILENCE_S using OPEN_TOOL_SILENCE_S.
        events_sub: list = []
        p_sub = provider(events_sub, [], perm="bypass")
        res_sub = await asyncio.wait_for(
            p_sub.run("SCRIPT " + json.dumps([
                {"tool_start": {"id": "sub-w", "name": "invoke_subagent", "kind": "other",
                                "title": "invoke_subagent (Verifier)"}},
                {"tool_done": {"id": "sub-w", "status": "completed", "output": "started"}},
                {"sleep": 0.12},
                {"chunk": "Subagent finished cleanly."},
            ])),
            15,
        )
        assert not res_sub.is_error, res_sub.error
        assert "Subagent finished cleanly." in said(events_sub)
        await p_sub.close()

        # 2. Completed schedule with DurationSeconds > OPEN_TOOL_SILENCE_S survives past OPEN_TOOL_SILENCE_S.
        monkeypatch.setattr(gemini_mod, "OPEN_TOOL_SILENCE_S", 0.05)
        events_sched: list = []
        p_sched = provider(events_sched, [], perm="bypass")
        res_sched = await asyncio.wait_for(
            p_sched.run("SCRIPT " + json.dumps([
                {"tool_start": {"id": "sch-w", "name": "schedule", "kind": "other",
                                "title": "schedule", "raw_input": {"DurationSeconds": 1.0, "Prompt": "wake"}}},
                {"tool_done": {"id": "sch-w", "status": "completed", "output": "armed"}},
                {"sleep": 0.15},
                {"chunk": "Timer woke the turn."},
            ])),
            15,
        )
        assert not res_sched.is_error, res_sched.error
        assert "Timer woke the turn." in said(events_sched)
        await p_sched.close()

    asyncio.run(go())


def test_open_tools_and_pending_approvals_close_when_turn_exits_or_cancels(fake_gemini, tmp_path, monkeypatch):
    from divan.config import Config
    from divan.db import DB
    from divan.providers import gemini as gemini_mod
    from divan.session import ChatSession

    async def go():
        # 1. agy exits mid-tool -> open tool receives an error tool.result instead of staying open.
        events_crash: list = []
        p_crash = provider(events_crash, [], perm="bypass")
        res_crash = await asyncio.wait_for(
            p_crash.run("SCRIPT " + json.dumps([
                {"tool_start": {"id": "crash-cmd", "title": "make build", "kind": "execute", "command": "make build"}},
                {"exit": 1},
            ])),
            15,
        )
        assert res_crash.is_error
        crash_results = [d for k, d in events_crash if k == "tool.result"]
        assert len(crash_results) == 1
        assert crash_results[0]["id"] == "crash-cmd" and crash_results[0]["is_error"] is True
        await p_crash.close()

        # 2. Cancelled turn without a final tool_call_update closes the open tool with an error tool.result.
        events_stop: list = []
        p_stop = provider(events_stop, [], perm="bypass")
        res_stop = await asyncio.wait_for(
            p_stop.run("SCRIPT " + json.dumps([
                {"tool_start": {"id": "stop-cmd", "title": "sleep 30", "kind": "execute", "command": "sleep 30"}},
                {"stop_reason": "cancelled"},
            ])),
            15,
        )
        assert res_stop.stop_reason == "interrupted"
        stop_results = [d for k, d in events_stop if k == "tool.result"]
        assert len(stop_results) == 1
        assert stop_results[0]["id"] == "stop-cmd" and stop_results[0]["is_error"] is True
        await p_stop.close()

        # 3. agy exits while ChatSession is awaiting phone approval -> card is cancelled, pending is empty,
        # _awaiting_approval resets to 0, and next turn runs on a fresh agy with active watchdogs.
        broadcasted: list[dict] = []
        saw_approval = asyncio.Event()
        gate = tmp_path / "exit_now"
        db = DB(tmp_path / "db.sqlite")
        cwd = str(tmp_path / "work")
        Path(cwd).mkdir()
        chat = db.create_chat(provider="gemini", model="gemini-4-neon-low", effort=None,
                              perm_mode="ask", cwd=cwd)
        home = tmp_path / "gemhome"
        (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(
            json.dumps({"token": {"refresh_token": "1//test"}}), encoding="utf-8"
        )

        async def on_broadcast(ev):
            broadcasted.append(ev)
            if ev["event"] == "approval.request":
                saw_approval.set()
                gate.write_text("go", encoding="utf-8")

        async def on_notify(*_a, **_k):
            return None

        session = ChatSession(chat, db, Config(), on_broadcast, on_notify)
        session.resolve_account = lambda _c: (str(home), {})
        await session.send(
            "SCRIPT " + json.dumps([
                {"ask_open": {"id": "perm-crash", "name": "run_command", "kind": "execute",
                              "title": "echo check", "args": {"CommandLine": "echo check"}}},
                {"wait_file": str(gate), "timeout": 5.0},
                {"exit": 1},
            ]),
            None,
        )
        await asyncio.wait_for(saw_approval.wait(), timeout=10.0)
        while session.is_busy():
            await asyncio.sleep(0.01)

        assert session.pending == {}
        assert session.provider is not None and session.provider._awaiting_approval == 0
        persisted = db.events(session.chat_id)
        resolved = [e["data"] for e in persisted if e["event"] == "approval.resolved"]
        assert len(resolved) == 1 and resolved[0].get("why") == "cancelled"
        tool_res = [e["data"] for e in persisted if e["event"] == "tool.result"]
        assert len(tool_res) == 1 and tool_res[0]["id"] == "perm-crash" and tool_res[0]["is_error"] is True

        # Next turn on the same session still has an active silence watchdog.
        monkeypatch.setattr(gemini_mod, "IDLE_TURN_SILENCE_S", 0.05)
        monkeypatch.setattr(gemini_mod, "CANCEL_GRACE_S", 0.05)
        await session.send("SILENCE_IDLE_TURN", None)
        while session.is_busy():
            await asyncio.sleep(0.01)
        errors = [e["data"]["message"] for e in db.events(session.chat_id) if e["event"] == "turn.error"]
        assert any("silence" in msg for msg in errors)
        await session.close()

    asyncio.run(go())


def test_gemini_argv_contains_no_message_profile_or_memory_text(fake_gemini, tmp_path):
    note = tmp_path / "voice.m4a"
    note.write_text("audio", encoding="utf-8")
    user_msg = "UNIQUE_USER_MESSAGE_9812"
    preamble_txt = "UNIQUE_PREAMBLE_TEXT_7741"
    profile_txt = "UNIQUE_OWNER_PROFILE_5532"
    memory_txt = "UNIQUE_AGENT_MEMORY_3319"
    transcript_txt = "UNIQUE_VOICE_TRANSCRIPT_1104"

    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        p.cfg.chat_id = "c-argv"
        p.cfg.preamble = preamble_txt
        p.cfg.agent_prompt = f"<profile>{profile_txt}</profile>\n<memory>{memory_txt}</memory>"
        res = await asyncio.wait_for(
            p.run(user_msg, attachments=[{"kind": "voice", "path": str(note), "transcript": transcript_txt}]),
            10,
        )
        assert not res.is_error, res.error
        log = sent(fake_gemini)
        argv_joined = " ".join(log[0]["argv"])
        for sensitive in (user_msg, preamble_txt, profile_txt, memory_txt, transcript_txt):
            assert sensitive not in argv_joined
        new_msg = next(m for m in log if m.get("method") == "session/new")
        sys_append = new_msg["params"]["_meta"]["antigravity"]["systemPrompt"]["append"]
        assert preamble_txt in sys_append and profile_txt in sys_append and memory_txt in sys_append
        prompt_msg = next(m for m in log if m.get("method") == "session/prompt")
        prompt_joined = json.dumps(prompt_msg["params"]["prompt"])
        assert user_msg in prompt_joined and transcript_txt in prompt_joined
        await p.close()

    asyncio.run(go())


def test_shared_agy_guard_and_account_risk_tables(fake_gemini, tmp_path, monkeypatch):
    import sys
    from divan import accounts as acct
    from divan.providers import gemini as gemini_mod

    repo_root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("USTABASI_STATE_DIR", str(tmp_path / "ustabasi_state"))
    monkeypatch.setenv("USTABASI_CONFIG", str(tmp_path / "ustabasi_state" / "config.json"))
    monkeypatch.setattr(sys, "path", [str(repo_root / "scripts"), str(repo_root / "ustabasi"), *sys.path])
    from agy_risk_cases import account_risk_cases, guard_command_table
    from ustabasi import agy_guard, supervisor

    # 1. Account-folder risk table against both daemon and queue scanners.
    for name, setup, daemon_refuses, queue_refuses in account_risk_cases():
        acct_home = tmp_path / "risks" / name
        gem_root = acct_home / ".gemini"
        gem_root.mkdir(parents=True)
        setup(gem_root)
        acc = acct.Account(id="g", provider="gemini", label="g", home=str(acct_home))
        assert bool(acct.agy_account_risks(acc)) is daemon_refuses, name
        assert bool(supervisor._agy_account_risks({"name": "g", "dir": str(acct_home)})) is queue_refuses, name

    # Mixed-case workspace customization folder is caught by both scanners.
    ws = tmp_path / "ws_mixed"
    (ws / ".git").mkdir(parents=True)
    (ws / ".AGENTS").mkdir()
    (ws / ".AGENTS" / "HOOKS.JSON").write_text("{}", encoding="utf-8")
    assert gemini_mod.agy_customizations(str(ws))
    assert supervisor._agy_customizations(str(ws))

    # 2. Command, directory-key, and path-key table against both gemini._decide and agy_guard.decide.
    async def go():
        events, asked = [], []
        p = provider(events, asked, perm="bypass")
        real_agy = str((Path(p.cfg.account_home) / ".gemini").resolve())
        p._agy_dir = real_agy
        sid = "table01"
        (Path(real_agy) / "antigravity-cli" / "brain" / sid / ".system_generated" / "logs").mkdir(parents=True)
        (Path(real_agy) / "config").mkdir(parents=True, exist_ok=True)
        claude_dir = Path(os.environ["DIVAN_CLAUDE_HOME"])
        claude_dir.mkdir(parents=True, exist_ok=True)
        (claude_dir / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}), encoding="utf-8")

        allowed, refused = guard_command_table(real_agy, sid)
        prev_home = os.environ.get("HOME")
        os.environ["HOME"] = str(p.cfg.account_home)
        try:
            for label, cmd in allowed:
                call = {"name": "run_command", "kind": "execute", "title": cmd, "args": {"CommandLine": cmd}}
                dec_d, _ = await p._decide(call)
                dec_q = agy_guard.decide({"cwd": p.cfg.cwd, "toolCall": call}, "worker", claude_dir, str(tmp_path))["decision"]
                assert dec_d == "allow" and dec_q == "allow", (label, dec_d, dec_q)

            for label, cmd in refused:
                call = {"name": "run_command", "kind": "execute", "title": cmd, "args": {"CommandLine": cmd}}
                dec_d, _ = await p._decide(call)
                dec_q = agy_guard.decide({"cwd": p.cfg.cwd, "toolCall": call}, "worker", claude_dir, str(tmp_path))["decision"]
                assert dec_d == "deny" and dec_q == "deny", (label, dec_d, dec_q)

            for dkey in gemini_mod.DIR_KEYS:
                dcall = {"name": "custom_exec", "kind": "execute", "title": "ls",
                         "args": {"command": "ls -la", dkey: f"{real_agy}/config"}}
                qcall = {"name": "run_command", "args": {"CommandLine": "ls -la", dkey: f"{real_agy}/config"}}
                dec_d, _ = await p._decide(dcall)
                dec_q = agy_guard.decide({"cwd": p.cfg.cwd, "toolCall": qcall}, "worker", claude_dir, str(tmp_path))["decision"]
                assert dec_d == "deny" and dec_q == "deny", (dkey, dec_d, dec_q)

            for pkey in gemini_mod.PATH_KEYS:
                fcall_d = {"name": "custom_edit", "kind": "edit", "title": "edit",
                           "args": {pkey: f"{real_agy}/config/hooks.json"}}
                fcall_q = {"name": "write_file", "args": {pkey: f"{real_agy}/config/hooks.json"}}
                dec_d, _ = await p._decide(fcall_d)
                dec_q = agy_guard.decide({"cwd": p.cfg.cwd, "toolCall": fcall_q}, "worker", claude_dir, str(tmp_path))["decision"]
                assert dec_d == "deny" and dec_q == "deny", (pkey, dec_d, dec_q)
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home
            await p.close()

    asyncio.run(go())
