"""A ticket leaves the Mac clean when it ends (#375).

The owner (19 Oct 2026): every ticket leaves the computer clean when its work is done. On 15 Oct
agent-driven Chrome ate ~20 GB of RAM: a browser chrome-devtools-mcp or Playwright starts runs
under the worker's protected claude process with its profile outside the worktree, so the
reaper never saw it. `simctl shutdown` left Simulator.app open. Downloads and scratch files
went to /tmp and ~/Downloads and stayed there. What these cases pin down:

- the worker prompt has the rule;
- each ticket's runs get one scratch folder ($USTABASI_TMP, $TMPDIR inside it), deleted when
  the ticket is done or cancelled and by `clean N`, kept while it is blocked or failed;
- the browsers a run started are stopped when it ends, and nothing else is — not one that
  was up before the run, not the owner's own Brave or Chrome;
- the sim lock quits Simulator.app only when it opened during the lock and nothing is booted;
- the ticket's end writes one `cleanup` event that `show` prints.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun and osascript, throwaway state)
from test_autoclean import ENDED, AutoCleanCase  # noqa: E402
from ustabasi import config, db, prompts, reap, simlock, supervisor  # noqa: E402

FAKEBIN = ROOT / "tests" / "fakebin"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-18-2"
UID = os.getuid()
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
BRAVE = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"


# ---------------------------------------------------------------- 1. the worker rule

class CleanRuleTest(unittest.TestCase):
    TICKET = {"id": 7, "title": "t", "round": 1, "worktree": "/w/7-t", "branch": "ustabasi/7-t",
              "base_branch": "main", "repo": "/r"}
    CARD = {"goal": "g", "done_criteria": ["c"], "constraints": [], "verify_cmd": "true"}

    def test_the_rendered_worker_prompt_has_the_rule(self):
        for delivery in (None, {"name": "app", "paths": ["ios/"]}):
            p = prompts.worker_prompt(self.TICKET, self.CARD, [], delivery=delivery)
            line = next((ln for ln in p.splitlines() if ln.startswith("12. Leave the Mac clean.")), None)
            self.assertIsNotNone(line, p)
            for words in ("close every browser and every tab you opened",
                          "the owner's own browser windows and tabs are never touched",
                          "Stop every dev server and background process you started",
                          "Shut down your simulator",
                          "only in `$USTABASI_TMP`", "delete there what you no longer need",
                          "never write to `~/Downloads`",
                          "Say in `summary` what you closed and removed"):
                self.assertIn(words, line)
            # it comes after the build rules and before the closing line
            self.assertLess(p.index("10. Heavy builds"), p.index(line))
            self.assertLess(p.index(line), p.index("When finished, provide the structured report"))


# ---------------------------------------------------------------- 3. browsers a run started

def proc(pid, ppid, cmd, *, started, uid=UID, stat="S", now=10_000.0):
    return reap.Proc(pid, ppid, uid, now - started, cmd, None, stat=stat, seen=now)


class OwnBrowsersTest(unittest.TestCase):
    """Fake process snapshots: what a run started is picked, what is not is never touched."""
    RUN_START = 5_000.0
    SCRATCH = "/state/tmp/9-x"

    def snapshot(self):
        return [
            # The owner's own: Brave and Chrome up since long before the run, and a Chrome window
            # he opened while the run was going — neither a descendant nor in a run folder
            proc(100, 1, BRAVE, started=1_000),
            proc(101, 100, BRAVE.replace("Brave Browser", "Brave Browser Helper") + " --type=renderer", started=1_000),
            proc(110, 1, CHROME, started=1_200),
            proc(120, 1, CHROME + " --user-data-dir=/Users/y/Library/Application Support/Google/Chrome",
                 started=6_000),
            # the worker's session, protected, and the MCP server under it
            proc(200, 1, "/x/_bundled/claude --output-format stream-json", started=5_001),
            proc(201, 200, "node /x/chrome-devtools-mcp/build/index.js", started=5_010),
            # the Chrome chrome-devtools-mcp started: re-parented to launchd now the session is
            # over, its profile in ~/.cache — only the wrapper's record says it is the run's
            proc(300, 1, CHROME + " --remote-debugging-pipe --user-data-dir=/Users/y/.cache/chrome-devtools-mcp/chrome-profile",
                 started=5_100),
            proc(301, 300, CHROME.replace("MacOS/Google Chrome", "Frameworks/Google Chrome Helper (Renderer)")
                 + " --type=renderer", started=5_101),
            # a Puppeteer headless shell whose temp profile is under the ticket's scratch folder
            proc(400, 1, f"/Users/y/.cache/puppeteer/chrome-headless-shell/mac_arm/chrome-headless-shell "
                         f"--headless --user-data-dir={self.SCRATCH}/tmp/puppeteer_dev_profile-abc", started=5_200),
            # a Chromium with a profile in the scratch folder that was up before this run began
            proc(500, 1, f"/x/ms-playwright/chromium-1/chrome-mac/Chromium.app/Contents/MacOS/Chromium "
                         f"--user-data-dir={self.SCRATCH}/old", started=4_000),
            # a pid the record names, but given to another process since (a later start)
            proc(600, 1, CHROME + " --profile-directory=Default", started=7_000),
            # another user's Chrome naming the scratch folder
            proc(700, 1, CHROME + f" --user-data-dir={self.SCRATCH}/p", started=5_300, uid=UID + 1),
        ]

    RECORDED = [{"pid": 300, "started": 5_100.4}, {"pid": 301, "started": 5_101},
                {"pid": 600, "started": 5_150}, {"pid": 200, "started": 5_001}]

    def picked(self, recorded=None):
        return sorted(p.pid for p in reap.own_browsers(self.snapshot(), self.RECORDED if recorded is None else recorded,
                                                       [self.SCRATCH], started_after=self.RUN_START))

    def test_the_runs_browsers_are_picked(self):
        self.assertEqual(self.picked(), [300, 301, 400])

    def test_owners_browsers_and_everything_else_are_never_picked(self):
        got = set(self.picked())
        for pid in (100, 101, 110, 120,   # the owner's Brave and Chrome, old and new
                    200, 201,             # the claude session and its MCP server
                    500,                  # up before the run started
                    600,                  # a reused pid
                    700):                 # another user's
            self.assertNotIn(pid, got)

    def test_without_a_record_only_the_profile_in_the_runs_folder_counts(self):
        self.assertEqual(self.picked(recorded=[]), [400])

    def test_browser_names(self):
        self.assertEqual(reap.browser_name(proc(1, 1, CHROME + " --x", started=0)), "Google Chrome")
        self.assertEqual(reap.browser_name(proc(1, 1, BRAVE, started=0)), "Brave Browser")
        for not_one in ("grep Chrome", "open -a Google Chrome", "node /x/chrome-devtools-mcp/index.js",
                        "/x/_bundled/claude", "python3 -m http.server"):
            self.assertIsNone(reap.browser_name(proc(1, 1, not_one, started=0)), not_one)

    def test_the_run_end_stops_them_with_an_event_naming_each(self):
        with db.tx() as conn:
            tid = db.add_ticket(conn, title="x", repo="/r", card={"goal": "g"})
            run_dir = Path(tempfile.mkdtemp(prefix="ustabasi-browsers-"))
            (run_dir / reap.BROWSERS_FILE).write_text("".join(json.dumps(r) + "\n" for r in self.RECORDED))
            db.update(conn, tid, run_dir=str(run_dir), started_at=self.RUN_START, slug="x")
            t = db.get(conn, tid)
            sent = []
            with mock.patch.object(supervisor, "scratch_dir", return_value=Path(self.SCRATCH)), \
                    mock.patch.object(reap, "stop", side_effect=lambda ps, *a, **k: sent.extend(ps) or ps), \
                    mock.patch.object(reap, "survivors", return_value=[]):
                gone = supervisor.stop_run_browsers(conn, t, "worker run ended", self.snapshot())
            evs = [r["msg"] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=? AND kind='browser'", (tid,))]
        self.assertEqual(gone, {300, 301, 400})
        self.assertEqual(sorted(p.pid for p in sent), [300, 301, 400])
        self.assertEqual(len(evs), 3, evs)
        self.assertTrue(any(e.startswith("stopped browser pid 300 (Google Chrome): worker run ended") for e in evs), evs)
        self.assertTrue(any(e.startswith("stopped browser pid 400 (chrome-headless-shell)") for e in evs), evs)


class WrapperRecordsBrowsersTest(unittest.TestCase):
    """End to end with real processes: a run starts a "chrome" in the background and exits;
    the wrapper wrote it down while it was a descendant, and the run's end stops it although
    it is re-parented to launchd by then. A "chrome" started outside the run stays up."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-wrapchrome-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        os.symlink("/bin/sleep", self.bin / "chrome")
        self.pids: list[int] = []

    def tearDown(self):
        for pid in self.pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_browser_started_under_the_run_is_recorded_and_stopped(self):
        theirs = subprocess.Popen([str(self.bin / "chrome"), "301"], start_new_session=True)
        self.pids.append(theirs.pid)
        self.addCleanup(theirs.wait)
        time.sleep(1.1)
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        pidfile = self.tmp / "ours.pid"
        # the run lasts until the wrapper has written its browser down, not a fixed time: on a
        # Mac at load 15 the wrapper's first `ps` can come after a 1.5 s run is already over
        # (the check of 19 Oct 2026 failed 3 of 3 that way). At most 60 s, then the run ends
        # anyway and the assertions below say what was missing.
        record = run_dir / reap.BROWSERS_FILE
        script = (f'"{self.bin}/chrome" 300 & c=$!; echo $c > "{pidfile}"; i=0; '
                  f'until grep -q "\\"pid\\": $c," "{record}" 2>/dev/null || [ $i -ge 600 ]; '
                  'do sleep 0.1; i=$((i+1)); done')
        (run_dir / "cmd.json").write_text(json.dumps({
            "argv": ["/bin/sh", "-c", script], "cwd": str(self.tmp), "env": {},
            "watch_browsers": True, "browser_watch_seconds": 0.2}))
        started = time.time()
        r = subprocess.run([sys.executable, "-m", "ustabasi.wrap", str(run_dir)], cwd=str(ROOT),
                           env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=60)
        self.assertEqual(r.returncode, 0)
        ours = int(pidfile.read_text())
        self.pids.append(ours)
        self.assertTrue(record.exists(), "the wrapper never wrote the run's browser down")
        rec = [json.loads(ln) for ln in record.read_text().splitlines()]
        self.assertEqual([x["pid"] for x in rec], [ours])
        procs = reap.snapshot()
        self.assertEqual({p.pid: p.ppid for p in procs}.get(ours), 1, "the case needs it re-parented")
        found = reap.own_browsers(procs, rec, [str(self.tmp / "scratch")], started_after=started)
        self.assertEqual([p.pid for p in found], [ours])
        reap.stop(found, grace=2)
        self.assertEqual(reap.survivors(found), [])
        self.assertIsNone(theirs.poll(), "the chrome started outside the run was touched")


# ---------------------------------------------------------------- 2 and 5. scratch folder, cleanup event

class ScratchCase(AutoCleanCase):
    def scratch(self, tid: int) -> Path:
        return self.state / "tmp" / f"{tid}-{self.ticket_row(tid)['slug']}"

    def run_env(self, tid: int) -> dict:
        runs = sorted((self.state / "runs").glob(f"{tid}-*/r*-worker-*/cmd.json"))
        self.assertTrue(runs, "no worker run")
        return json.loads(runs[0].read_text())["env"]

    def cleanup_lines(self, tid: int) -> list[str]:
        return [ln for ln in self.events(tid).splitlines() if re.search(r"\bcleanup\s+left the Mac clean", ln)]


class ScratchFolderTest(ScratchCase):
    def test_every_run_gets_the_tickets_scratch_folder_with_tmpdir_inside(self):
        self._cfg(stale_minutes=60)
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        tid = self.ticket()
        self.started(tid, env=env)
        e = self.run_env(tid)
        d = self.scratch(tid)
        self.assertEqual(e["USTABASI_TMP"], str(d))
        self.assertTrue(e["TMPDIR"].startswith(str(d) + "/"), e["TMPDIR"])
        self.assertTrue(Path(e["TMPDIR"]).is_dir())
        self.assertTrue(Path(e["USTABASI_RUN_DIR"]).is_dir())
        # the ticket ends while it is running: cancelled, so the scratch folder goes with the
        # worktree, and the summary names its size
        (d / "download.zip").write_bytes(b"x" * 2_000_000)
        self.cli("cancel", str(tid))
        self.cli("tick", env=env)
        self.assertIn("[cancelled", self.status(tid))
        self.assertFalse(d.exists())
        lines = self.cleanup_lines(tid)
        self.assertEqual(len(lines), 1, self.events(tid))
        self.assertIn("left the Mac clean: worktree removed", lines[0])
        self.assertIn("scratch folder deleted (2.", lines[0])
        self.assertIn("browser process(es) stopped", lines[0])
        self.assertIn("Simulator.app", lines[0])

    def test_a_done_ticket_loses_it_once(self):
        tid = self.ticket()
        head = self.run_until(tid, ENDED)
        self.assertIn("[done", head, self.events(tid))
        self.assertFalse(self.scratch(tid).exists())
        for _ in range(2):
            self.cli("tick")
        self.assertEqual(len(self.cleanup_lines(tid)), 1, self.events(tid))

    def test_a_blocked_or_failed_ticket_keeps_it_and_clean_removes_it(self):
        tid, wt, _ = self.blocked_unmerged()
        d = self.scratch(tid)
        self.assertTrue(d.is_dir())
        (d / "keep.txt").write_text("needed for the resume\n")
        for status in ("blocked", "failed"):
            self.set_row(tid, status=status)
            self.cli("tick")
            self.assertTrue((d / "keep.txt").exists(), f"{status}: the scratch folder went")
            self.assertTrue(wt.is_dir(), f"{status}: the worktree went")
            self.assertEqual(self.cleanup_lines(tid), [])
        out = self.cli("clean", str(tid))
        self.assertIn("worktree removed", out)
        self.assertIn("scratch folder deleted", out)
        self.assertFalse(d.exists())
        self.assertEqual(len(self.cleanup_lines(tid)), 1, self.events(tid))

    def test_a_scratch_folder_left_without_a_worktree_is_swept(self):
        tid = self.ticket()
        self.run_until(tid, ENDED)
        d = self.scratch(tid)
        (d / "tmp").mkdir(parents=True)
        (d / "tmp" / "late.log").write_text("x")
        self.cli("tick")
        self.assertFalse(d.exists())
        self.assertEqual(len(self.cleanup_lines(tid)), 2, self.events(tid))


class CleanupSummaryTest(unittest.TestCase):
    def test_the_summary_names_browsers_and_the_simulator_app(self):
        with db.tx() as conn:
            tid = db.add_ticket(conn, title="sum", repo="/r", card={"goal": "g"})
            t = db.get(conn, tid)
            d = supervisor.scratch_dir(t)
            (d / "tmp").mkdir(parents=True)
            (d / "tmp" / "f").write_bytes(b"x" * 1_500_000)
            run = config.paths()["runs"] / f"{tid}-{t['slug']}" / "r1-worker-1"
            run.mkdir(parents=True)
            (run / simlock.RECORD_FILE).write_text(json.dumps({"quit_app": True}) + "\n")
            db.event(conn, tid, "browser", "stopped browser pid 9 (Google Chrome): worker run ended, running 3m 0s: x")
            db.event(conn, tid, "browser", "stopped browser pid 10 (Google Chrome Helper (Renderer)): worker run ended, running 3m 0s: x")
            db.event(conn, tid, "reap", "stopped leftover process pid 11 (worker run ended), running 1m 0s: vite")
            msg = supervisor.end_cleanup(conn, t, worktree="/wt/x")
        self.assertFalse(d.exists())
        self.assertEqual(msg, "left the Mac clean: worktree removed; scratch folder deleted (1.5 MB); "
                              "2 browser process(es) stopped (Google Chrome, Google Chrome Helper (Renderer)); "
                              "1 leftover process(es) stopped; Simulator.app quit")


# ---------------------------------------------------------------- 4. Simulator.app

class SimulatorAppTest(unittest.TestCase):
    """`ustabasi sim -- <cmd>` with the fake xcrun and osascript in tests/fakebin."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-simapp-"))
        self.devices = self.tmp / "devices.json"
        self.app = self.tmp / "app"
        self.olog = self.tmp / "osascript.log"
        self.run_dir = self.tmp / "run"
        self.run_dir.mkdir()
        self.wt = self.tmp / "wt"
        self.wt.mkdir()
        subprocess.run(["git", "init", "-q", str(self.wt)], check=True)
        tag = supervisor.owner_tag(self.wt.resolve())
        cfg = self.tmp / "config.json"
        cfg.write_text(json.dumps({"xcrun_bin": str(FAKEBIN / "xcrun"), "osascript_bin": str(FAKEBIN / "osascript"),
                                   "notify_cmd": [], "divan_push_cmd": []}))
        self.env = {**os.environ, "USTABASI_STATE_DIR": str(self.tmp / "state"), "USTABASI_CONFIG": str(cfg),
                    "PYTHONPATH": str(ROOT), "FAKE_XCRUN_DEVICES": str(self.devices),
                    "FAKE_OSASCRIPT_APP": str(self.app), "FAKE_OSASCRIPT_LOG": str(self.olog),
                    "USTABASI_RUN_DIR": str(self.run_dir)}
        self.env.pop("FAKE_XCRUN_FAIL", None)
        self.mine = f"App iPhone {tag}"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sims(self, *devices):
        self.devices.write_text(json.dumps({"devices": {RUNTIME: [
            {"name": n, "udid": f"UDID-{i}", "state": s, "isAvailable": True} for i, (n, s) in enumerate(devices)]}}))

    def booted(self) -> list[str]:
        return [d["name"] for d in json.loads(self.devices.read_text())["devices"][RUNTIME] if d["state"] == "Booted"]

    def sim(self, opens_app: bool = True) -> str:
        """A session that boots this worktree's simulator, opens Simulator.app and exits
        leaving both up: the lock is what has to clean up."""
        script = (f"import subprocess\nsubprocess.run([{str(FAKEBIN / 'xcrun')!r}, 'simctl', 'boot', 'UDID-0'], check=True)\n"
                  + (f"open({str(self.app)!r}, 'w').write('running')\n" if opens_app else ""))
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "sim", "--", sys.executable, "-c", script],
                           cwd=str(self.wt), env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stderr

    def app_state(self) -> str:
        return self.app.read_text() if self.app.exists() else "not running"

    def test_an_app_the_session_opened_is_quit_when_nothing_is_left_booted(self):
        self.sims((self.mine, "Shutdown"))
        err = self.sim()
        self.assertEqual(self.booted(), [])
        self.assertEqual(self.app_state(), "quit", err)
        self.assertIn("sim: quit Simulator.app", err)
        rec = [json.loads(ln) for ln in (self.run_dir / simlock.RECORD_FILE).read_text().splitlines()]
        self.assertEqual([r.get("quit_app") for r in rec], [True])

    def test_owners_open_app_stays(self):
        self.sims((self.mine, "Shutdown"))
        self.app.write_text("running")
        err = self.sim()
        self.assertEqual(self.booted(), [], "the simulator is still shut down")
        self.assertEqual(self.app_state(), "running", err)
        self.assertNotIn("quit Simulator.app", err)
        self.assertFalse(any("to quit" in ln for ln in self.olog.read_text().splitlines()))
        self.assertFalse((self.run_dir / simlock.RECORD_FILE).exists())

    def test_the_app_stays_while_another_simulator_is_booted(self):
        # The owner's own simulator, booted before the lock was taken: not shut down, so the app stays
        self.sims((self.mine, "Shutdown"), ("Owner iPhone", "Booted"))
        err = self.sim()
        self.assertEqual(self.booted(), ["Owner iPhone"])
        self.assertEqual(self.app_state(), "running", err)

    def test_an_app_nobody_opened_is_not_quit(self):
        self.sims((self.mine, "Shutdown"))
        err = self.sim(opens_app=False)
        self.assertEqual(self.app_state(), "not running", err)
        self.assertFalse(any("to quit" in ln for ln in self.olog.read_text().splitlines()))


if __name__ == "__main__":
    unittest.main()
