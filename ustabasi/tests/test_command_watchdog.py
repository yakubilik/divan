"""Per-command watchdog: kill a hung tool command's process tree so the worker carries on.

On 14 Dec 2026 (#182) an agy worker ran `node shot-before.mjs`, the `run_command` step stayed
`ACTIVE` in `stdout.log` with no `DONE`, and only the whole-run stale check caught it 20
minutes later — throwing the run away, and a CPU-burning hang would have run until the
180-minute ceiling. The supervisor now detects an open `agy` `run_command` step or an open
Claude `Bash` `tool_use`, kills only that command's process tree (browsers included) after
`command_timeout_minutes` (or `long_command_timeout_minutes` for `verify_cmd` and known
test/build runners), logs and records the event through `words.py`, and tells the model via
`_say` to use a timeout or a different approach.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import signal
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
import fakechrome  # noqa: E402
from test_gemini import GEMINI, google_home  # noqa: E402
from test_loop import LoopCase  # noqa: E402
from test_reap import alive, gone_soon  # noqa: E402

from ustabasi import config, reap, supervisor, words  # noqa: E402


class WatchdogCase(LoopCase):
    def setUp(self):
        super().setUp()
        self.extra_pids: list[int] = []

    def tearDown(self):
        for pid in self.extra_pids:
            for killer in (lambda p: os.killpg(p, signal.SIGKILL), lambda p: os.kill(p, signal.SIGKILL)):
                try:
                    killer(pid)
                except OSError:
                    pass
        super().tearDown()

    def wait_pids(self, path: Path, timeout: float = 20) -> list[int]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if path.exists():
                vals = [int(x) for x in path.read_text().split() if x.strip().isdigit()]
                if vals:
                    self.extra_pids.extend(vals)
                    return vals
            time.sleep(0.05)
        self.fail(f"{path} never appeared")

    def ticket_events(self, tid: int, kind: str | None = None) -> list[tuple[str, str]]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        sql = "SELECT kind, msg FROM events WHERE ticket_id=?" + (" AND kind=?" if kind else "") + " ORDER BY id"
        args = (tid, kind) if kind else (tid,)
        rows = list(conn.execute(sql, args))
        conn.close()
        return rows

    def latest_stdout(self, tid: int, stage: str = "worker") -> Path:
        found = sorted((self.state / "runs").glob(f"{tid}-*/r*-{stage}-*/stdout.log"))
        self.assertTrue(found, f"no stdout.log for #{tid}")
        return found[-1]


class AgyCommandWatchdogTest(WatchdogCase):
    """Done criterion 1: fake agy worker with an ACTIVE run_command step (sleeping and busy)."""

    def setUp(self):
        super().setUp()
        self._cfg(
            gemini_bin=str(GEMINI),
            gemini_accounts=[{"name": "g", "dir": str(google_home(self.tmp / "gem"))}],
            command_timeout_minutes=0.02,
            long_command_timeout_minutes=10,
            stale_minutes=15,
        )

    def _run_agy_case(self, kind: str, command: str = "node shot-before.mjs",
                      with_browser: bool = False) -> None:
        child_pf = self.tmp / f"agy-child-{kind}.pids"
        agent_pf = self.tmp / f"agy-agent-{kind}.pid"
        hold = self.tmp / f"agy-hold-{kind}"
        hold.write_text("hold\n")

        outside_browser = None
        browser = None
        if with_browser:
            browser = fakechrome.chrome(self.tmp / "fake-browser-bin")
            outside_browser = subprocess.Popen([*browser, "300"], start_new_session=True)
            self.extra_pids.append(outside_browser.pid)
            self.addCleanup(outside_browser.wait)
            time.sleep(1.1)

        # Install a pack in DIVAN_LANG_DIR to verify words.py renders the event through the pack too.
        lang_dir = self.tmp / "lang"
        (lang_dir / "xx" / "ustabasi").mkdir(parents=True, exist_ok=True)
        (lang_dir / "xx" / "ustabasi" / "events.json").write_text(
            json.dumps({"command_killed": "PACKED hung command after {minutes}m: {command}"}))
        self._cfg(owner_language="xx")
        words._cache.clear()

        tid = self.ticket(models={"worker": "gemini-4-neon-xhigh"})
        env = {
            **self.env,
            "DIVAN_LANG_DIR": str(lang_dir),
            "FAKE_GEMINI_MODE": "hung_command",
            "FAKE_HUNG_COMMAND": command,
            "FAKE_HUNG_KIND": kind,
            "FAKE_HUNG_PIDFILE": str(child_pf),
            "FAKE_HUNG_AGENT_PIDFILE": str(agent_pf),
            "FAKE_HUNG_HOLD": str(hold),
        }
        if browser:
            env["FAKE_HUNG_BROWSER"] = json.dumps(browser)

        self.cli("tick", env=env)
        agent_pid = self.wait_pids(agent_pf)[0]
        spawned = self.wait_pids(child_pf)
        child_pid = spawned[0]
        wrap_pid = self.ticket_row(tid)["pid"]

        # stdout.log shows the run_command step ACTIVE with no matching DONE yet.
        stdout_path = self.latest_stdout(tid)
        self.assertEqual(supervisor.active_tool_command(stdout_path), ("agy:1", command))
        self.assertTrue(alive(child_pid))
        self.assertTrue(alive(agent_pid))

        # Wait past command_timeout_minutes (0.02 min = 1.2 s), then tick.
        time.sleep(1.5)
        self.cli("tick", env=env)

        # Only the hung command's process tree was killed; the worker and wrapper stayed alive.
        for pid in spawned:
            self.assertTrue(gone_soon(pid, timeout=5), f"hung command pid {pid} survived watchdog")
        self.assertTrue(alive(agent_pid), "fake agy worker process must stay alive")
        self.assertTrue(alive(wrap_pid), "run wrapper process must stay alive")
        if outside_browser is not None:
            self.assertIsNone(outside_browser.poll(), "browser started outside the run was touched")
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "running")
        self.assertEqual(row["crashes"], 0)

        # Both the ticket event (via words.py) and supervisor.log name the killed command.
        wd_events = [msg for _, msg in self.ticket_events(tid, "watchdog")]
        self.assertEqual(len(wd_events), 1, wd_events)
        self.assertIn("PACKED hung command after", wd_events[0])
        self.assertIn(command, wd_events[0])
        sup_log = (self.state / "supervisor.log").read_text()
        self.assertIn(f"#{tid} worker", sup_log)
        self.assertIn(command, sup_log)

        # Release the hold so the live agy worker finishes the turn and the ticket completes.
        hold.unlink()
        self.wait_for_run_to_end(tid, "worker")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[done", head, self.cli("show", str(tid), "--events", "50"))

    def test_sleeping_hung_command_is_killed_and_agy_worker_continues(self):
        self._run_agy_case("sleep")

    def test_cpu_burning_hung_command_and_browser_are_killed_and_agy_worker_continues(self):
        self._run_agy_case("busy", command="node shot-before.mjs --spin", with_browser=True)


class ClaudeCommandWatchdogTest(WatchdogCase):
    """Done criterion 2: fake Claude stream-json worker with open Bash tool_use and no tool_result."""

    def setUp(self):
        super().setUp()
        self._cfg(
            command_timeout_minutes=0.02,
            long_command_timeout_minutes=10,
            stale_minutes=15,
            idle_cpu_percent=1.0,
        )

    def _run_claude_case(self, kind: str, command: str = "node shot-before.mjs") -> None:
        child_pf = self.tmp / f"claude-child-{kind}.pids"
        agent_pf = self.tmp / f"claude-agent-{kind}.pid"
        hold = self.tmp / f"claude-hold-{kind}"
        hold.write_text("hold\n")

        tid = self.ticket()
        env = {
            **self.env,
            "FAKE_WORKER_MODE": "hung_command",
            "FAKE_HUNG_COMMAND": command,
            "FAKE_HUNG_KIND": kind,
            "FAKE_HUNG_PIDFILE": str(child_pf),
            "FAKE_HUNG_AGENT_PIDFILE": str(agent_pf),
            "FAKE_HUNG_HOLD": str(hold),
        }
        self.cli("tick", env=env)
        agent_pid = self.wait_pids(agent_pf)[0]
        child_pid = self.wait_pids(child_pf)[0]
        wrap_pid = self.ticket_row(tid)["pid"]

        # stdout.log shows open Bash tool_use with no tool_result.
        stdout_path = self.latest_stdout(tid)
        self.assertEqual(supervisor.active_tool_command(stdout_path), ("claude:toolu_hung_1", command))
        self.assertTrue(alive(child_pid))
        self.assertTrue(alive(agent_pid))

        time.sleep(1.5)
        self.cli("tick", env=env)

        self.assertTrue(gone_soon(child_pid, timeout=5), "hung Bash child survived watchdog")
        self.assertTrue(alive(agent_pid), "fake Claude worker process must stay alive")
        self.assertTrue(alive(wrap_pid), "run wrapper process must stay alive")
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "running")
        self.assertEqual(row["crashes"], 0)

        wd_events = [msg for _, msg in self.ticket_events(tid, "watchdog")]
        self.assertEqual(len(wd_events), 1, wd_events)
        self.assertIn("hung command killed after", wd_events[0])
        self.assertIn(command, wd_events[0])
        sup_log = (self.state / "supervisor.log").read_text()
        self.assertIn(f"#{tid} worker hung command killed after", sup_log)
        self.assertIn(command, sup_log)

        # Release the hold: fake Claude receives the _say note on stdin.fifo and completes.
        hold.unlink()
        self.wait_for_run_to_end(tid, "worker")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "50")
        self.assertIn("[done", head, show)
        report = json.loads(self.ticket_row(tid)["report"])
        self.assertIn("[SUPERVISOR]", report["summary"])
        self.assertIn("timeout", report["summary"].lower())

    def test_sleeping_hung_bash_command_is_killed_and_claude_worker_continues(self):
        self._run_claude_case("sleep")

    def test_cpu_burning_hung_bash_command_is_killed_and_claude_worker_continues(self):
        self._run_claude_case("busy", command="node spin-render.mjs")

    def test_hung_command_in_verifier_stage_is_killed_and_verifier_continues(self):
        child_pf = self.tmp / "ver-child.pids"
        agent_pf = self.tmp / "ver-agent.pid"
        hold = self.tmp / "ver-hold"
        hold.write_text("hold\n")

        command = "cd . && find . -name '*.txt'"
        env = {
            **self.env,
            "FAKE_VERIFIER_MODE": "hung_command",
            "FAKE_HUNG_COMMAND": command,
            "FAKE_HUNG_PIDFILE": str(child_pf),
            "FAKE_HUNG_AGENT_PIDFILE": str(agent_pf),
            "FAKE_HUNG_HOLD": str(hold),
        }
        # Worker (tick 1) and check (tick 2) finish normally; tick 3 reaps check and starts verifier.
        tid = self.ticket()
        self.tick_and_settle(tid, env=env)
        self.tick_and_settle(tid, env=env)
        self.cli("tick", env=env)
        self.assertEqual(self.ticket_row(tid)["stage"], "verifier")
        agent_pid = self.wait_pids(agent_pf)[0]
        child_pid = self.wait_pids(child_pf)[0]

        time.sleep(1.5)
        self.cli("tick", env=env)
        self.assertTrue(gone_soon(child_pid, timeout=5), "hung verifier command survived watchdog")
        self.assertTrue(alive(agent_pid), "verifier process must stay alive")
        self.assertEqual(self.ticket_row(tid)["status"], "running")

        wd_events = [msg for _, msg in self.ticket_events(tid, "watchdog")]
        self.assertEqual(len(wd_events), 1, wd_events)
        self.assertIn(command, wd_events[0])
        sup_log = (self.state / "supervisor.log").read_text()
        self.assertIn(f"#{tid} verifier hung command killed after", sup_log)
        self.assertIn(command, sup_log)

        hold.unlink()
        self.wait_for_run_to_end(tid, "verifier")
        self.cli("tick", env=env)
        verdict = json.loads(self.ticket_row(tid)["verdict"])
        self.assertIn(command, verdict["summary"])
        self.assertIn("[SUPERVISOR]", verdict["summary"])


class LongCommandAllowanceTest(WatchdogCase):
    """Done criterion 3: verify_cmd and known test/build runners get long_command_timeout_minutes."""

    def test_verify_cmd_and_known_runners_are_spared_until_long_command_timeout(self):
        for label, verify_cmd, command in (
            ("verify", "python3 ./custom-verify-gate.py", "cd . && python3 ./custom-verify-gate.py"),
            ("runner", "test -f feature.txt", "pytest -q tests/test_sample.py"),
        ):
            with self.subTest(label=label):
                self._cfg(
                    command_timeout_minutes=0.01,
                    stale_minutes=0.01,
                    long_command_timeout_minutes=10,
                )
                child_pf = self.tmp / f"long-child-{label}.pids"
                agent_pf = self.tmp / f"long-agent-{label}.pid"
                hold = self.tmp / f"long-hold-{label}"
                hold.write_text("hold\n")

                tid = self.ticket(verify_cmd=verify_cmd)
                env = {
                    **self.env,
                    "FAKE_WORKER_MODE": "hung_command",
                    "FAKE_HUNG_COMMAND": command,
                    "FAKE_HUNG_KIND": "sleep",
                    "FAKE_HUNG_PIDFILE": str(child_pf),
                    "FAKE_HUNG_AGENT_PIDFILE": str(agent_pf),
                    "FAKE_HUNG_HOLD": str(hold),
                }
                self.cli("tick", env=env)
                agent_pid = self.wait_pids(agent_pf)[0]
                child_pid = self.wait_pids(child_pf)[0]

                # Past both command_timeout_minutes and stale_minutes, but under long_command_timeout_minutes.
                time.sleep(1.2)
                self.cli("tick", env=env)
                self.assertTrue(alive(child_pid), f"{label}: long command was killed early")
                self.assertTrue(alive(agent_pid), f"{label}: worker was killed early")
                self.assertEqual(self.ticket_events(tid, "watchdog"), [])
                self.assertEqual(self.ticket_events(tid, "stuck"), [])

                # Once long_command_timeout_minutes itself expires, the hung child is killed and the worker lives.
                self._cfg(long_command_timeout_minutes=0.01)
                self.cli("tick", env=env)
                self.assertTrue(gone_soon(child_pid, timeout=5), f"{label}: long command survived past its ceiling")
                self.assertTrue(alive(agent_pid), f"{label}: worker died when long command timed out")
                wd = [msg for _, msg in self.ticket_events(tid, "watchdog")]
                self.assertEqual(len(wd), 1, wd)
                self.assertIn(command, wd[0], f"{label}: command head was truncated before its real command")
                hold.unlink()
                self.cli("cancel", str(tid))

    def test_long_command_classifier(self):
        for cmd in (
            "sh scripts/check.sh",
            "./scripts/check.sh",
            "sh ustabasi/scripts/test.sh",
            "pytest -q",
            "cd ustabasi && python3 -m pytest -q -p no:cacheprovider tests",
            "python3 -m unittest discover -s tests",
            "uv run pytest tests/test_x.py",
            "npm test",
            "cd web && npm run test:ui",
            "npm run build",
            "pnpm test",
            "yarn build",
            "bun test",
            "xcodebuild -scheme Divan -destination 'platform=iOS Simulator' build",
            "/opt/ustabasi/bin/ustabasi build-lock -- xcodebuild build",
            "/opt/ustabasi/bin/ustabasi sim -- npx maestro test flow.yaml",
            "npx playwright test",
            "playwright test tests/a.spec.ts",
            "./gradlew assembleDebug",
            "cargo test",
            "go test ./...",
        ):
            self.assertTrue(supervisor.is_long_command(cmd), f"expected long allowance for {cmd!r}")

        self.assertTrue(supervisor.is_long_command(
            "cd app && ./verify-bundle.sh", verify_cmd="cd app && ./verify-bundle.sh && echo ok"))

        for short in (
            "node shot-before.mjs",
            "cd ustabasi && node shot-before.mjs",
            "python3 -c 'import time; time.sleep(60) # pytest'",
            "python3 -m http.server 8123",
            "npm run dev",
            "npm start",
            "vite --port 5173",
            "sleep 600",
        ):
            self.assertFalse(supervisor.is_long_command(short, verify_cmd="cd ustabasi && pytest tests"),
                             f"unexpected long allowance for {short!r}")


class WholeRunStaleFallbackTest(WatchdogCase):
    """Done criterion 4: whole-run stale kill still works for silent, idle runs at default 15 min."""

    def tick_until_stale_kill(self, tid: int, env: dict, ticks: int = 20) -> None:
        """Tick until the whole-run stale check has killed the run, or `ticks` passes.

        Silence counts as a hang only while the run's process group is idle, and on a loaded
        Mac the CPU its processes spent starting up keeps the group's share over
        `idle_cpu_percent` for a few passes after it went quiet; a later pass finds it idle."""
        for _ in range(ticks):
            self.cli("tick", env=env)
            if self.ticket_events(tid, "stuck"):
                return
            time.sleep(1)

    def test_silent_idle_run_uses_default_15_minutes_and_kills_whole_run(self):
        self.assertEqual(config.DEFAULTS["stale_minutes"], 15)
        # Remove stale_minutes from the test config so config.DEFAULTS["stale_minutes"] (15) applies.
        raw = json.loads(self.cfg.read_text())
        raw.pop("stale_minutes", None)
        self.cfg.write_text(json.dumps(raw))

        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        self.cli("tick", env=env)
        time.sleep(0.5)
        row = self.ticket_row(tid)
        wrap_pid = row["pid"]
        stdout_path = Path(row["run_dir"]) / "stdout.log"
        stdout_path.touch()

        # Silent for 14 minutes (< 15 min default): left alone.
        fourteen_ago = time.time() - 14 * 60
        os.utime(stdout_path, (fourteen_ago, fourteen_ago))
        self.cli("tick", env=env)
        self.assertTrue(alive(wrap_pid), "killed before 15-minute stale_minutes default")
        self.assertEqual(self.ticket_events(tid, "stuck"), [])

        # Silent for 16 minutes (> 15 min default) and idle: whole run is killed and requeued.
        sixteen_ago = time.time() - 16 * 60
        os.utime(stdout_path, (sixteen_ago, sixteen_ago))
        self.tick_until_stale_kill(tid, env)
        self.assertTrue(gone_soon(wrap_pid, timeout=5), "silent idle run survived past 15 min")
        stuck = [msg for _, msg in self.ticket_events(tid, "stuck")]
        self.assertEqual(len(stuck), 1, stuck)
        self.assertIn("no output for", stuck[0])

    def test_whole_run_stale_kill_remains_last_resort_after_command_kill(self):
        self._cfg(command_timeout_minutes=0.01, stale_minutes=0.03, max_crashes=0)
        child_pf = self.tmp / "wedged-child.pids"
        agent_pf = self.tmp / "wedged-agent.pid"
        tid = self.ticket()
        env = {
            **self.env,
            "FAKE_WORKER_MODE": "hung_command",
            "FAKE_HUNG_COMMAND": "node wedge.mjs",
            "FAKE_HUNG_PIDFILE": str(child_pf),
            "FAKE_HUNG_AGENT_PIDFILE": str(agent_pf),
            "FAKE_HUNG_WEDGED": "1",
        }
        self.cli("tick", env=env)
        agent_pid = self.wait_pids(agent_pf)[0]
        child_pid = self.wait_pids(child_pf)[0]
        wrap_pid = self.ticket_row(tid)["pid"]

        # First pass past command_timeout_minutes kills only the child.
        time.sleep(0.9)
        self.cli("tick", env=env)
        self.assertTrue(gone_soon(child_pid, timeout=5))
        self.assertTrue(alive(agent_pid))
        self.assertEqual(len(self.ticket_events(tid, "watchdog")), 1)
        self.assertEqual(self.ticket_events(tid, "stuck"), [])

        # Agent stays wedged past stale_minutes (0.03 min = 1.8 s) after the command kill -> whole run killed.
        time.sleep(2.1)
        self.tick_until_stale_kill(tid, env)
        self.assertTrue(gone_soon(wrap_pid, timeout=5))
        self.assertEqual(len(self.ticket_events(tid, "stuck")), 1)
        self.assertIn("[failed", self.status(tid))


class ParserAndDocsTest(unittest.TestCase):
    """Done criterion 5 and unit coverage for stream parsers and command_tree isolation."""

    def test_defaults_and_docs_describe_new_keys(self):
        self.assertEqual(config.DEFAULTS["command_timeout_minutes"], 10)
        self.assertEqual(config.DEFAULTS["long_command_timeout_minutes"], 45)
        self.assertEqual(config.DEFAULTS["stale_minutes"], 15)
        readme = (ROOT / "README.md").read_text()
        for key in ("command_timeout_minutes", "long_command_timeout_minutes", "stale_minutes"):
            self.assertIn(key, readme)

    def test_command_head_preserves_dots_bangs_and_queries(self):
        for cmd in (
            "cd . && python3 ./custom-verify-gate.py",
            "find . -name '*.mjs' -maxdepth 2",
            "pytest .",
            ". .venv/bin/activate && node shot-before.mjs",
            "[ ! -f .ready ] && curl 'http://127.0.0.1:4173/?tab=1' && node shot.mjs",
        ):
            self.assertEqual(supervisor._command_head(cmd), cmd)
        self.assertEqual(supervisor._command_head("cd .\n  node shot.mjs\n"), "cd . node shot.mjs")
        long_cmd = "cd . && " + "a" * 200
        cut = supervisor._command_head(long_cmd, width=40)
        self.assertEqual(len(cut), 40)
        self.assertTrue(cut.startswith("cd . && aaaa"))
        self.assertTrue(cut.endswith("…"))

    def test_active_tool_command_parses_agy_and_claude_streams(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "stdout.log"
            # agy: finished step 0, active read_file step 1 (ignored), active run_command step 2
            lines = [
                {"event": "step_update", "step_update": {
                    "step_index": 0, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command",
                    "tool_info": {"parameters": {"CommandLine": "git status"}}}},
                {"event": "step_update", "step_update": {
                    "step_index": 0, "state": "DONE", "step_type": "tool", "tool_name": "run_command"}},
                {"event": "step_update", "step_update": {
                    "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file",
                    "tool_info": {"parameters": {"Path": "a.py"}}}},
                {"event": "step_update", "step_update": {
                    "step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command",
                    "tool_info": {"parameters": {"CommandLine": "node shot.mjs"}}}},
            ]
            log.write_text("".join(json.dumps(x) + "\n" for x in lines))
            self.assertEqual(supervisor.active_tool_command(log), ("agy:2", "node shot.mjs"))

            # Matching DONE closes step 2.
            lines.append({"event": "step_update", "step_update": {"step_index": 2, "state": "DONE"}})
            log.write_text("".join(json.dumps(x) + "\n" for x in lines))
            self.assertIsNone(supervisor.active_tool_command(log))

            # Claude: Read tool_use (ignored), Bash tool_use open, then closed by tool_result.
            cl = [
                {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "x"}},
                    {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "python3 hang.py"}},
                ]}},
            ]
            log.write_text("".join(json.dumps(x) + "\n" for x in cl))
            self.assertEqual(supervisor.active_tool_command(log), ("claude:t2", "python3 hang.py"))
            cl.append({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t2", "content": "killed", "is_error": True},
            ]}})
            log.write_text("".join(json.dumps(x) + "\n" for x in cl))
            self.assertIsNone(supervisor.active_tool_command(log))

    def test_command_tree_spares_wrapper_agent_older_daemons_and_owner_browsers(self):
        uid = os.getuid()
        now = 10_000.0
        mk = lambda pid, ppid, pgid, started, cmd: reap.Proc(
            pid, ppid, uid, now - started, cmd, None, stat="S", seen=now, pgid=pgid)
        procs = [
            mk(100, 1, 100, 5_000, "python3 -m ustabasi.wrap /runs/1"),
            mk(101, 100, 100, 5_001, "agy -p= --input-format stream-json --output-format stream-json"),
            # An earlier backgrounded dev server from 5 minutes ago under the agent: spared.
            mk(150, 101, 150, 5_100, "node vite --port 5173"),
            # The hung step started at 6_000: its shell, child script, and re-parented helper in its pgid.
            mk(200, 101, 200, 6_000, "/bin/zsh -c node shot-before.mjs"),
            mk(201, 200, 200, 6_001, "node shot-before.mjs"),
            mk(202, 1, 200, 6_002, "node helper-worker.mjs"),
            # A browser the hung step launched and that re-parented to launchd (recorded by wrap.py).
            mk(300, 1, 300, 6_003, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome --headless"),
            # Owner's own Chrome up since before the run: spared.
            mk(400, 1, 400, 1_000, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
        got = reap.command_tree(
            procs, 100, agent_pid=101,
            recorded=[{"pid": 300, "started": 6_003}],
            paths=["/state/wt/1-x", "/state/tmp/1-x"],
            started_after=6_000, run_started=5_000,
        )
        self.assertEqual([p.pid for p in got], [200, 201, 202, 300])


if __name__ == "__main__":
    unittest.main()
