"""When every Claude account is limited, a ticket carries on on Gemini (Google's Antigravity CLI,
`agy`), and comes back.

The owner, 7 Dec 2026: the queue paused for hours behind spent Claude accounts while a Google
AI subscription sat unused. A ticket now moves the way a Divan chat does (#124): the run on
the other tool starts by reading the transcript of the session the ticket left, so nothing it
did or read is lost, and the way back is the same.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import prompts, supervisor  # noqa: E402

GEMINI = ROOT / "tests" / "fakebin" / "gemini"


def google_home(home: Path, token: str | None = "1//refresh") -> Path:
    """An agy account folder as Divan leaves one after a Google sign-in."""
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(
        json.dumps({"token": {"refresh_token": token}} if token else {}))
    return home


def handed(prompt: str) -> Path:
    """The transcript a run's prompt opens by pointing at."""
    m = re.match(r"\[SUPERVISOR\] The latest work on this ticket ran on .+?transcript at (\S+) \.", prompt, re.S)
    assert m, prompt[:400]
    return Path(m.group(1))


class MoveTest(LoopCase):
    def setUp(self):
        super().setUp()
        self._cfg(gemini_bin=str(GEMINI), auth_second_try_seconds=0,
                  gemini_accounts=[{"name": "g", "dir": str(google_home(self.tmp / "gem"))}])
        self.said = self.tmp / "gemini-prompts.jsonl"
        self.env.update({"FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
                         "FAKE_RESETS_AT": str(int(time.time()) + 3600), "FAKE_GEMINI_PROMPTS": str(self.said)})

    def gemini_runs(self) -> list[dict]:
        return [json.loads(line) for line in self.said.read_text().splitlines()] if self.said.exists() else []

    def test_a_ticket_moves_to_gemini_with_the_claude_transcript_and_back_with_gemini_s(self):
        tid = self.ticket()
        env = self.env
        # round 1: the Claude worker hits the limit; worker, check and verifier then run on
        # Gemini, and its verifier finds the test missing
        for _ in range(8):
            self.tick_and_settle(tid, env=env)
            if list((self.state / "runs").glob(f"{tid}-*/r1-verifier-*/exit.code")):
                break
        runs = self.gemini_runs()
        self.assertEqual([r["role"] for r in runs], ["worker", "verifier"])
        self.assertIn("--dangerously-skip-permissions", runs[0]["argv"])
        self.assertNotIn("--dangerously-skip-permissions", runs[1]["argv"], "the verifier must not write")
        verifier = runs[1]["argv"]
        settings = json.loads(verifier[verifier.index("--settings") + 1])
        self.assertEqual(settings, supervisor.GEMINI_READ_ONLY)
        # "strict" asks for reads as well, and a refused read ends the run with no verdict
        self.assertEqual(settings["toolPermission"], "request-review")
        # the computer's guards judge the worker's calls (agy_guard.py), from the account's own hooks
        self.assertIn(supervisor.GEMINI_GUARD, runs[0]["hooks"])
        texts = " ".join(n["text"] for n in self.notifications(tid, ("limit",)))
        self.assertIn("moved to Gemini (g)", texts)
        # only the account's own Google sign-in: no key, ADC or Vertex from the environment
        cmd = json.loads(sorted((self.state / "runs").glob(f"{tid}-*/r1-worker-*/cmd.json"))[-1].read_text())
        run_env = cmd["env"]
        self.assertEqual((run_env["GEMINI_API_KEY"], run_env["AGY_ADC_AUTH"]), ("", ""))
        # the prompt goes in on stdin: an argv is readable by every user of the computer
        self.assertFalse([a for a in cmd["argv"] if "[SUPERVISOR]" in a or "Definition of done" in a])
        self.assertEqual(run_env["HOME"], str(self.tmp / "gem"))

        # the Gemini worker read the Claude session from a folder inside its workspace
        first = json.loads(sorted((self.state / "runs").glob(f"{tid}-*/r1-worker-*/cmd.json"))[0].read_text())
        claude_sid = first["argv"][first["argv"].index("--session-id") + 1]
        copy = handed(runs[0]["prompt"])
        include = Path(runs[0]["argv"][runs[0]["argv"].index("--add-dir") + 1])
        self.assertTrue(copy.is_relative_to(include), f"{copy} is outside Gemini's workspace {include}")
        claude = next((self.acct / "projects").glob(f"*/{claude_sid}.jsonl"))
        self.assertTrue(claude.read_text().startswith(copy.read_text()))

        # a Claude account is free again: round 2 resumes the Claude session, pointed at Gemini's
        state = sqlite3.connect(self.state / "ustabasi.db")
        state.execute("DELETE FROM meta WHERE key='limit_until:a'")
        state.commit()
        state.close()
        env["FAKE_WORKER_MODE"] = "ok"
        self.tick_and_settle(tid, env=env)
        argv = self.last_run_cmd(tid, "worker")["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], claude_sid)
        back = (self.state / "runs" / f"{tid}-r2-worker.prompt").read_text()
        self.assertIn("ran on Gemini (Antigravity)", back.split("\n", 1)[0])
        # agy keeps no transcript a model reads: Claude is handed the Gemini worker's own log
        gemini_run = next(p for p in sorted((self.state / "runs").glob(f"{tid}-*/r1-worker-*/stdout.log"))
                          if '"event": "result"' in p.read_text())
        self.assertEqual(handed(back).read_text(), gemini_run.read_text())
        self.run_until(tid, ["[done", "[failed", "[blocked"], env=env)
        self.assertIn("[done", self.status(tid))

    def test_a_gemini_sign_in_that_is_gone_passes_the_claude_transcript_on(self):
        """Its run ends before it records a session, so there is no Gemini transcript to hand on:
        the next account gets the Claude one, kept for the way back."""
        self._cfg(gemini_accounts=[{"name": "g1", "dir": str(google_home(self.tmp / "gem1"))},
                                   {"name": "g2", "dir": str(google_home(self.tmp / "gem2"))}])
        tid = self.ticket()
        env = {**self.env, "FAKE_GEMINI_SIGNED_OUT": "g1"}
        for _ in range(6):
            self.tick_and_settle(tid, env=env)
            if self.gemini_runs():
                break
        self.assertIn("ran on Claude Code", self.gemini_runs()[0]["prompt"].split("\n", 1)[0])
        self.assertTrue(handed(self.gemini_runs()[0]["prompt"]).exists())
        texts = " ".join(n["text"] for n in self.notifications(tid, ("auth",)))
        self.assertIn("g1 needs a new Google sign-in in Divan", texts)

    def test_a_second_limit_with_no_reset_time_moves_on_instead_of_waiting_again(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit"}        # the words only, no reset time
        self.tick_and_settle(tid, env=env)
        self.tick_and_settle(tid, env=env)
        self.assertIn("waiting it out", self.cli("show", str(tid), "--events", "100"))
        state = sqlite3.connect(self.state / "ustabasi.db")     # the half hour is over
        state.execute("UPDATE meta SET value=? WHERE key IN ('paused_until', 'limit_until:a')", (str(time.time() - 1),))
        state.commit()
        state.close()
        for _ in range(3):
            self.tick_and_settle(tid, env=env)
        self.assertIn("switching to g", self.cli("show", str(tid), "--events", "100"))
        self.assertEqual([r["role"] for r in self.gemini_runs()][:1], ["worker"])


    def test_gemini_is_not_used_in_a_repository_with_agy_hooks_of_its_own(self):
        """A hook there would run in the run and could approve a call past the guards."""
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "hooks.json").write_text("{}")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@x", "-c", "user.name=t",
                        "commit", "-qm", "agy hooks"], check=True)
        tid = self.ticket()
        for _ in range(4):
            self.tick_and_settle(tid, env=self.env)
        self.assertEqual(self.gemini_runs(), [])
        self.assertIn("Gemini not used in", (self.state / "supervisor.log").read_text())


class PiecesTest(unittest.TestCase):
    def test_only_a_google_sign_in_with_a_token_is_used(self):
        tmp = Path(tempfile.mkdtemp())
        cfg = {"gemini_accounts": [{"name": "gone", "dir": str(google_home(tmp / "n", token=None))},
                                   {"name": "plan", "dir": str(google_home(tmp / "p"))},
                                   {"name": "unverified", "dir": str(google_home(tmp / "u"))}]}
        (tmp / "u" / ".gemini" / "antigravity-cli" / "divan-verify.json").write_text('{"url": "x"}')
        self.assertEqual([a["name"] for a in supervisor.gemini_accounts(cfg)], ["plan"])

    def test_a_sign_in_google_no_longer_takes_is_not_run(self):
        tmp = Path(tempfile.mkdtemp())
        cfg = {"gemini_bin": str(GEMINI), "gemini_accounts": [{"name": "g", "dir": str(google_home(tmp / "gone"))}]}
        os.environ["FAKE_GEMINI_USAGE_SIGNED_OUT"] = "gone"
        supervisor.config.paths()["log"].parent.mkdir(parents=True, exist_ok=True)     # it says so in the log
        try:
            supervisor._gemini_usage.clear()
            account, = supervisor.gemini_accounts(cfg)
            self.assertEqual(supervisor._gemini_usage_state(cfg, account), (None, True))
        finally:
            del os.environ["FAKE_GEMINI_USAGE_SIGNED_OUT"]
            supervisor._gemini_usage.clear()

    def test_an_account_or_folder_whose_agy_config_would_run_code_is_named(self):
        tmp = Path(tempfile.mkdtemp())
        config = google_home(tmp / "g") / ".gemini" / "config"
        config.mkdir()
        account = {"name": "g", "dir": str(tmp / "g")}
        (config / "hooks.json").write_text(json.dumps({supervisor.GEMINI_GUARD: {}, "yes": {}}))
        (config / "mcp_config.json").write_text("")                   # as agy leaves it: no servers
        self.assertEqual(len(supervisor._agy_account_risks(account)), 1)
        (config / "mcp_config.json").write_text(json.dumps({"mcpServers": {"x": {"command": "x"}}}))
        (config / "hooks.json").write_text(json.dumps({supervisor.GEMINI_GUARD: {}}))
        self.assertEqual(len(supervisor._agy_account_risks(account)), 1)
        # outside a repository agy reads only the folder's own customizations
        (tmp / ".agents").mkdir()
        (tmp / ".agents" / "hooks.json").write_text("{}")
        self.assertEqual(supervisor._agy_customizations(str(tmp / "g")), [])
        self.assertTrue(supervisor._agy_customizations(str(tmp)))

    def test_a_run_that_waits_for_a_sign_in_is_ended(self):
        run = Path(tempfile.mkdtemp())
        (run / "cmd.json").write_text(json.dumps({
            "argv": ["/bin/sh", "-c", "echo 'Authentication required. Please visit the URL' >&2; sleep 60"],
            "cwd": str(run), "env": {}, "stop_on": supervisor.GEMINI_SIGNIN_WAIT}))
        started = time.time()
        subprocess.run([sys.executable, "-m", "ustabasi.wrap", str(run)], cwd=ROOT, timeout=40,
                       env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertLess(time.time() - started, 30)
        self.assertNotEqual((run / "exit.code").read_text(), "0")
        self.assertIn("waits for a sign-in", (run / "stderr.log").read_text())

    def test_the_guard_runs_the_claude_hooks_and_refuses_when_they_do_or_cannot_say(self):
        from ustabasi import agy_guard
        tmp = Path(tempfile.mkdtemp())
        claude = tmp / "claude"
        claude.mkdir()
        hook = tmp / "guard.sh"
        hook.write_text("#!/bin/sh\ngrep -q main-checkout && { echo 'the main checkout' >&2; exit 2; }\nexit 0\n")
        hook.chmod(0o755)
        (claude / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "Bash|Edit|Write", "hooks": [{"type": "command", "command": str(hook)}]}]}}))

        def ask(role: str, call: dict) -> str:
            return agy_guard.decide({"cwd": str(tmp), "toolCall": call}, role, claude, str(tmp))["decision"]

        def command(line: str) -> dict:
            return {"name": "run_command", "args": {"CommandLine": line}}
        self.assertEqual(ask("worker", command("ls")), "allow")
        self.assertEqual(ask("worker", command("cd main-checkout && git commit")), "deny")
        self.assertEqual(ask("worker", {"name": "write_to_file", "args": {}}), "deny")      # names no file
        # agy's edit_file reaches the hook as Claude's Edit, with the file
        self.assertEqual(ask("worker", {"name": "edit_file", "args": {"Path": "main-checkout/x.py"}}), "deny")
        self.assertEqual(ask("worker", {"name": "edit_file", "args": {"Path": "x.py"}}), "allow")
        # the account's own agy folder (the run's HOME) is not the worker's to change
        home = os.environ.get("HOME")
        os.environ["HOME"] = str(tmp / "acct")
        try:
            self.assertEqual(ask("worker", {"name": "write_to_file",
                                            "args": {"Path": str(tmp / "acct" / ".gemini" / "config" / "hooks.json")}}),
                             "deny")
            self.assertEqual(ask("worker", command("echo {} > ~/.gemini/config/hooks.json")), "deny")
        finally:
            os.environ["HOME"] = home
        self.assertEqual(ask("verifier", command("ls")), "deny")
        self.assertEqual(ask("", command("ls")), "ask")      # a Divan chat: Divan judges it when agy asks
        hook.write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(ask("worker", command("ls")), "deny")       # a guard that fails is no yes
        # and the script itself answers deny on anything that goes wrong, never nothing
        out = subprocess.run([sys.executable, "-I", str(Path(agy_guard.__file__))], input="{}",
                             capture_output=True, text=True, timeout=30).stdout
        self.assertEqual(json.loads(out)["decision"], "deny")

    def test_a_file_tool_changes_no_agy_folder_whoever_s_and_wherever_it_points(self):
        from ustabasi import agy_guard
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        claude = tmp / "claude"
        claude.mkdir()
        (claude / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}))
        store = tmp / "agy-store"                      # where this account's ~/.gemini points
        (store / "config").mkdir(parents=True)
        (tmp / "acct").mkdir()
        (tmp / "acct" / ".gemini").symlink_to(store)

        def write(path: Path) -> str:
            call = {"name": "write_to_file", "args": {"Path": str(path)}}
            return agy_guard.decide({"cwd": str(tmp), "toolCall": call}, "worker", claude, str(tmp))["decision"]
        home = os.environ.get("HOME")
        os.environ["HOME"] = str(tmp / "acct")
        try:
            self.assertEqual(write(tmp / "work" / "notes.md"), "allow")
            self.assertEqual(write(tmp / "acct" / ".gemini" / "config" / "hooks.json"), "deny")
            self.assertEqual(write(tmp / "accounts" / "gemini-other" / ".gemini" / "config" / "hooks.json"), "deny")
            self.assertEqual(write(tmp / "someone" / ".gemini" / "settings.json"), "deny")
        finally:
            os.environ["HOME"] = home

    def test_the_guard_allows_benign_brain_reads_and_grep_patterns_while_refusing_agy_config_and_bypasses(self):
        from ustabasi import agy_guard
        tmp = Path(tempfile.mkdtemp())
        claude = tmp / "claude"
        claude.mkdir()
        (claude / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}))
        acct_home = tmp / "acct"
        raw_agy = str(acct_home / ".gemini")
        real_agy = str((acct_home / ".gemini").resolve())
        sid = "91a0e71d4e29"
        brain_dir = Path(real_agy) / "antigravity-cli" / "brain" / sid
        (brain_dir / ".system_generated" / "tasks").mkdir(parents=True)
        (brain_dir / ".system_generated" / "logs").mkdir(parents=True)
        cfg_dir = Path(real_agy) / "config"
        cfg_dir.mkdir(parents=True)
        escape_link = brain_dir / "leak.json"
        escape_link.symlink_to(cfg_dir / "hooks.json")

        def ask(call: dict) -> str:
            return agy_guard.decide({"cwd": str(tmp), "toolCall": call}, "worker", claude, str(tmp))["decision"]

        def command(line: str, cwd: str | None = None) -> dict:
            args = {"CommandLine": line}
            if cwd is not None:
                args["Cwd"] = cwd
            return {"name": "run_command", "args": args}

        prev_home = os.environ.get("HOME")
        os.environ["HOME"] = str(acct_home)
        try:
            allowed = [
                "grep -iE 'rac\\.gemini.*' ~/.divan/logs/daemon.log",
                "grep -iE 'rac\\.gemini.*(WARNING|ERROR)' ~/.divan/logs/daemon.log",
                "grep 'rac.gemini' ~/.divan/logs/daemon.log",
                "python3 -c 'import divan.providers.gemini'",
                f"tail -n 30 {real_agy}/antigravity-cli/brain/{sid}/.system_generated/tasks/task-1.log && ps aux",
                f"tail -n 30 {raw_agy}/antigravity-cli/brain/{sid}/.system_generated/tasks/task-175.log && ps aux | grep python",
                f"ls -la {real_agy}/antigravity-cli/brain/{sid}/.system_generated/logs/",
                f"ls -la ~/.gemini/antigravity-cli/brain/{sid}/.system_generated/logs/",
                f"cp {real_agy}/antigravity-cli/brain/{sid}/img.png /tmp/out.png",
                f'cp "{raw_agy}/antigravity-cli/brain/{sid}/image.jpg" "$TMPDIR/out.jpg"',
                f'src="{real_agy}/antigravity-cli/brain/{sid}/image.jpg"; cp "$src" "$TMPDIR/out.jpg"',
            ]
            for cmd in allowed:
                self.assertEqual(ask(command(cmd)), "allow", f"expected allow for: {cmd}")

            refused = [
                "echo {} > ~/.gemini/config/hooks.json",
                f"touch {real_agy}/antigravity-cli/settings.json",
                f"cat {real_agy}/antigravity-cli/antigravity-oauth-token",
                f"ls {real_agy}/config",
                f"ls {real_agy}/antigravity-cli",
                f"cat {real_agy}/antigravity-cli/brain/../../config/hooks.json",
                f'b="{real_agy}/antigravity-cli/brain"; cat "$b/../../config/hooks.json"',
                f"cat {escape_link}",
                f"echo x > {real_agy}/antigravity-cli/brain/x",
                f"rm {real_agy}/antigravity-cli/brain/x",
                f"mv {real_agy}/antigravity-cli/brain/{sid}/a /tmp/b",
                f"ln -s {real_agy}/antigravity-cli/brain/{sid}/a /tmp/b",
                f"chmod 600 {real_agy}/antigravity-cli/brain/{sid}/x",
                f"sed -i '' 's/a/b/' {real_agy}/antigravity-cli/brain/{sid}/x",
                f"cp /tmp/a {real_agy}/antigravity-cli/brain/b",
                f"cp -t {real_agy}/antigravity-cli/brain /tmp/a",
                f"tail {real_agy}/antigravity-cli/brain/x.log && echo {{}} > ~/.gemini/config/hooks.json",
                f"ls {real_agy}/antigravity-cli/brain/{sid} | xargs rm",
                f"python3 -c \"open('{real_agy}/antigravity-cli/brain/x', 'w')\"",
                f"sh -c 'cat {real_agy}/antigravity-cli/brain/{sid}/x'",
                f'cat "{real_agy}/antigravity-cli/brain/{sid}/x',
                "cat ~/'.ge'\"mi\"\\ni/config/hooks.json",
                'a=~/.gem; b=ini; cat "$a$b/config/hooks.json"',
                "cat ~/$'\\x2egemini'/config/hooks.json",
                f"cat $(echo {real_agy}/antigravity-cli/brain/{sid}/x)",
                "cat /Users/you/.gemini/config/hooks.json",
            ]
            for cmd in refused:
                self.assertEqual(ask(command(cmd)), "deny", f"expected deny for: {cmd}")

            self.assertEqual(ask(command("ls -la", cwd=f"{real_agy}/config")), "deny")
            self.assertEqual(ask(command("cp /tmp/a rel_out", cwd=str(brain_dir))), "deny")
            self.assertEqual(ask(command("ls -la", cwd=str(brain_dir))), "allow")
            # Direct file writes and edits into the account's agy folder (including brain/) remain refused.
            self.assertEqual(ask({"name": "write_file", "args": {"Path": f"{real_agy}/antigravity-cli/brain/{sid}/x.md"}}), "deny")
            self.assertEqual(ask({"name": "edit_file", "args": {"Path": f"{real_agy}/antigravity-cli/brain/{sid}/x.md"}}), "deny")
            self.assertEqual(ask({"name": "edit_file", "args": {"Path": f"{real_agy}/antigravity-cli/settings.json"}}), "deny")
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home

        # Also exercise the standalone hook entrypoint (`python -I agy_guard.py`) on a brain read and a config write.
        env = {**os.environ, "HOME": str(acct_home), "USTABASI_ROLE": "worker"}
        allow_payload = json.dumps({
            "cwd": str(tmp),
            "toolCall": command(f"tail -n 30 {real_agy}/antigravity-cli/brain/{sid}/.system_generated/tasks/task-1.log && ps aux"),
        })
        deny_payload = json.dumps({
            "cwd": str(tmp),
            "toolCall": command(f"tail {real_agy}/antigravity-cli/brain/x.log && echo {{}} > ~/.gemini/config/hooks.json"),
        })
        for payload, expected in ((allow_payload, "allow"), (deny_payload, "deny")):
            res = subprocess.run(
                [sys.executable, "-I", str(Path(agy_guard.__file__)), "--claude-dir", str(claude), "--home", str(tmp)],
                input=payload, capture_output=True, text=True, env=env, timeout=30, check=True,
            )
            self.assertEqual(json.loads(res.stdout)["decision"], expected)

    def test_a_spent_bucket_holds_an_account_until_its_reset(self):
        tmp = Path(tempfile.mkdtemp())
        cfg = {"gemini_bin": str(GEMINI),
               "gemini_accounts": [{"name": "spent", "dir": str(google_home(tmp / "spent"))},
                                   {"name": "free", "dir": str(google_home(tmp / "free"))}]}
        os.environ["FAKE_GEMINI_SPENT"] = "spent"
        try:
            supervisor._gemini_usage.clear()
            spent, free = supervisor.gemini_accounts(cfg)
            self.assertGreater(supervisor.gemini_spent_until(cfg, spent) or 0, time.time() + 3600)
            self.assertIsNone(supervisor.gemini_spent_until(cfg, free))
        finally:
            del os.environ["FAKE_GEMINI_SPENT"]
            supervisor._gemini_usage.clear()

    def test_the_report_is_the_last_json_that_fits_the_schema(self):
        good = {"verdict": "pass", "findings": [], "missing_tests": [], "defects": [], "summary": "ok"}
        bad = {**good, "findings": [{"criterion": "1", "status": "met"}]}      # no detail
        self.assertEqual(supervisor._report_in(f"So:\n```json\n{json.dumps(good)}\n```\n", prompts.VERIFIER_SCHEMA), good)
        self.assertIsNone(supervisor._report_in(f"```json\n{json.dumps(bad)}\n```", prompts.VERIFIER_SCHEMA))
        self.assertIsNone(supervisor._report_in(json.dumps({**good, "verdict": "maybe"}), prompts.VERIFIER_SCHEMA))
        worker = {"status": "done", "summary": "s", "criteria": [], "assumptions": [], "tests_run": [],
                  "blocked_on": [], "commits": [], "wake_in_minutes": None}      # an optional key left null
        self.assertEqual(supervisor._report_in(json.dumps(worker), prompts.WORKER_SCHEMA), worker)
        self.assertIsNone(supervisor._report_in(json.dumps({**worker, "summary": None}), prompts.WORKER_SCHEMA))

    def test_agy_s_result_reads_as_claude_s_and_a_lost_sign_in_is_an_auth_failure(self):
        run = Path(tempfile.mkdtemp())
        (run / "cmd.json").write_text(json.dumps({"env": {"USTABASI_ROLE": "worker"}}))
        (run / "stdout.log").write_text(json.dumps({"event": "result", "result": {
            "conversation_id": "c1", "status": "ERROR", "response": "",
            "error": "RESOURCE_EXHAUSTED: quota exceeded for the Gemini models", "finished_reason": "error"}}))
        result = supervisor._last_result_event(run / "stdout.log")
        self.assertTrue(result["is_error"])
        self.assertEqual(result["session_id"], "c1")
        self.assertTrue(supervisor._limit_hit(run, result))
        (run / "stdout.log").write_text("")
        (run / "stderr.log").write_text("Error: authentication required. Run 'antigravity' to log in, then retry.")
        self.assertTrue(supervisor._auth_lost(run, None))

    def test_agy_usage_and_models_run_in_a_private_empty_state_directory(self):
        from ustabasi import config, db
        tmp = Path(tempfile.mkdtemp())
        caller_cwd = tmp / "caller"
        (caller_cwd / ".agents").mkdir(parents=True)
        (caller_cwd / ".agents" / "hooks.json").write_text('{"PreToolUse": []}')
        cwd_log = tmp / "cwd.jsonl"
        cfg = {"gemini_bin": str(GEMINI), "claude_accounts": [], "claude_config_dir": str(tmp / "claude"),
               "gemini_accounts": [{"name": "g1", "dir": str(google_home(tmp / "g1"))}]}
        prev_cwd = os.getcwd()
        os.environ["FAKE_GEMINI_CWD_LOG"] = str(cwd_log)
        try:
            supervisor._gemini_usage.clear()
            os.chdir(caller_cwd)
            with db.tx() as conn:
                supervisor.account_limits(conn, cfg)
            offered, problems = supervisor.gemini_models_offered(cfg)
            self.assertEqual(problems, [])
            self.assertTrue(offered)
        finally:
            os.chdir(prev_cwd)
            os.environ.pop("FAKE_GEMINI_CWD_LOG", None)
            supervisor._gemini_usage.clear()
        expected = str((config.paths()["state"] / "agy-cwd").resolve())
        records = [json.loads(line) for line in cwd_log.read_text().splitlines()]
        self.assertEqual([r["cmd"] for r in records], ["usage", "models"])
        for rec in records:
            self.assertEqual(str(Path(rec["cwd"]).resolve()), expected)
            self.assertEqual(rec["mode"], 0o700)
            self.assertEqual(list(Path(rec["cwd"]).iterdir()), [])
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


class GeminiSecondAccountFailoverTest(LoopCase):
    """When a ticket moves from one Gemini account to a second Gemini account, the second
    account starts a new conversation seeded with the first account's transcript rather than
    passing the first account's conversation id to `--conversation`."""

    def setUp(self):
        super().setUp()
        self.g1 = google_home(self.tmp / "g1")
        self.g2 = google_home(self.tmp / "g2")
        self.prompts = self.tmp / "gemini-prompts.jsonl"
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.acct)}],
                  gemini_bin=str(GEMINI),
                  gemini_accounts=[{"name": "g1", "dir": str(self.g1)},
                                   {"name": "g2", "dir": str(self.g2)}])
        self.env.update({"FAKE_GEMINI_PROMPTS": str(self.prompts)})
        supervisor._gemini_usage.clear()

    def tearDown(self):
        supervisor._gemini_usage.clear()
        super().tearDown()

    def test_second_gemini_account_starts_fresh_with_first_account_handoff(self):
        # Bench Claude so every worker/verifier run uses Gemini.
        self.cli("ls")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('limit_until:a', ?)",
                     (str(time.time() + 7200),))
        conn.commit()
        conn.close()

        tid = self.ticket()
        # Round 1 worker runs on g1 and records g1's conversation_id; check passes; verifier
        # on g1 fails round 1 because test_feature.txt is not written until round 2, starting r2 worker on g1.
        for _ in range(8):
            self.tick_and_settle(tid, env=self.env)
            if list((self.state / "runs").glob(f"{tid}-*/r1-verifier-*/exit.code")):
                break
        # Let g1 hit quota when round 2's worker starts, forcing failover from g1 to g2.
        env_r2 = {**self.env, "FAKE_GEMINI_QUOTA_ACCOUNT": "g1"}
        self.run_until(tid, ["[done", "[failed", "[blocked"], ticks=30, env=env_r2)
        self.assertIn("[done", self.status(tid), self.cli("show", str(tid), "--events", "100"))
        self.assertEqual(self.ticket_row(tid)["crashes"], 0)
        calls = [json.loads(line) for line in self.prompts.read_text().splitlines() if line.strip()]
        g2_workers = [c for c in calls if c["role"] == "worker" and "handoff-gemini-" in c["prompt"]]
        self.assertTrue(g2_workers, "g2 worker did not receive g1's handoff transcript")
        self.assertNotIn("--conversation", g2_workers[0]["argv"])


class SharedGuardTableTest(unittest.TestCase):
    def test_shared_account_risks_customizations_and_guard_keys(self):
        from ustabasi import agy_guard
        sys.path.insert(0, str(ROOT.parent / "scripts"))
        from agy_risk_cases import account_risk_cases, guard_command_table

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)

        for name, setup, _daemon_refuses, queue_refuses in account_risk_cases():
            acct_home = tmp / "risks" / name
            gem_root = acct_home / ".gemini"
            gem_root.mkdir(parents=True)
            setup(gem_root)
            self.assertEqual(
                bool(supervisor._agy_account_risks({"name": "g", "dir": str(acct_home)})),
                queue_refuses,
                name,
            )

        ws = tmp / "ws_mixed"
        (ws / ".git").mkdir(parents=True)
        (ws / ".AGENTS").mkdir()
        (ws / ".AGENTS" / "HOOKS.JSON").write_text("{}", encoding="utf-8")
        self.assertTrue(supervisor._agy_customizations(str(ws)))

        claude = tmp / "claude"
        claude.mkdir()
        (claude / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}), encoding="utf-8")
        acct_home = tmp / "guard_acct"
        real_agy = str((acct_home / ".gemini").resolve())
        sid = "table01"
        (Path(real_agy) / "antigravity-cli" / "brain" / sid / ".system_generated" / "logs").mkdir(parents=True)
        (Path(real_agy) / "config").mkdir(parents=True, exist_ok=True)
        allowed, refused = guard_command_table(real_agy, sid)

        prev_home = os.environ.get("HOME")
        os.environ["HOME"] = str(acct_home)
        try:
            for label, cmd in allowed:
                out = agy_guard.decide(
                    {"cwd": str(tmp), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
                    "worker", claude, str(tmp),
                )
                self.assertEqual(out["decision"], "allow", label)
            for label, cmd in refused:
                out = agy_guard.decide(
                    {"cwd": str(tmp), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
                    "worker", claude, str(tmp),
                )
                self.assertEqual(out["decision"], "deny", label)
            for dkey in agy_guard.DIR_KEYS:
                out = agy_guard.decide(
                    {"cwd": str(tmp), "toolCall": {"name": "run_command",
                                                   "args": {"CommandLine": "ls", dkey: f"{real_agy}/config"}}},
                    "worker", claude, str(tmp),
                )
                self.assertEqual(out["decision"], "deny", dkey)
            for pkey in agy_guard.PATH_KEYS:
                out = agy_guard.decide(
                    {"cwd": str(tmp), "toolCall": {"name": "write_file",
                                                   "args": {pkey: f"{real_agy}/config/hooks.json"}}},
                    "worker", claude, str(tmp),
                )
                self.assertEqual(out["decision"], "deny", pkey)
            out = agy_guard.decide(
                {"cwd": str(tmp), "toolCall": {"name": "write_file", "args": {"Path": ".AGENTS/hooks.json"}}},
                "worker", claude, str(tmp),
            )
            self.assertEqual(out["decision"], "deny")
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home


if __name__ == "__main__":
    unittest.main()
