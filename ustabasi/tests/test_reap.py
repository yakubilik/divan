"""What a run leaves running is stopped when the run ends, and nothing else is (#270).

On 15 Oct 2026 two vite dev servers (#254, 22 h), a probe server (#269, 20 h) and a test
suite's `python -m ustabasi.wrap` (5 d 16 h) were found with PPID 1 long after their
tickets were done: on a normal finish nothing was ever killed.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import reap  # noqa: E402


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(r.stdout.strip()) and not r.stdout.strip().startswith("Z")


def gone_soon(pid: int, timeout: float = 10) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False


class ReapCase(LoopCase):

    def setUp(self):
        super().setUp()
        self.spawned: list[subprocess.Popen] = []

    def tearDown(self):
        for p in self.spawned:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
        super().tearDown()

    def detached(self, cwd: Path, argv: list[str] | None = None) -> subprocess.Popen:
        """A process in a session of its own, the way a backgrounded dev server is."""
        cwd.mkdir(parents=True, exist_ok=True)
        p = subprocess.Popen(argv or [sys.executable, "-c", "import time; time.sleep(120)"], cwd=str(cwd),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        self.spawned.append(p)
        # until it is up, ps may still show the command of the fork before exec
        time.sleep(0.5)
        return p

    def stopped(self, p: subprocess.Popen, timeout: float = 10) -> bool:
        try:
            p.wait(timeout)
            return True
        except subprocess.TimeoutExpired:
            return False

    def events(self, tid: int, kind: str = "reap") -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=? AND kind=? ORDER BY id",
                                           (tid, kind))]
        conn.close()
        return rows

    def worker_finished(self) -> tuple[int, Path]:
        """A ticket whose worker run has just ended and not been reaped yet: its worktree is
        there and the pass that reads the exit code has not run."""
        tid = self.ticket()
        self.cli("tick")
        self.wait_for_run_to_end(tid, "worker")
        wt = Path(self.ticket_row(tid)["worktree"])
        self.assertTrue(wt.is_dir())
        return tid, wt

    def finish_now(self, tid: int) -> None:
        """Move the ticket's finishing time to now, so a process started a moment ago counts
        as one that was there when it finished."""
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET finished_at=? WHERE id=?", (time.time(), tid))
        conn.commit()
        conn.close()


class RunEndTest(ReapCase):

    def test_a_server_the_worker_detached_is_stopped_when_the_run_ends(self):
        pidfile = self.tmp / "server.pids"
        env = {**self.env, "FAKE_DETACH_PIDFILE": str(pidfile)}
        tid = self.ticket()
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        server = int(pidfile.read_text().split()[0])
        time.sleep(0.5)
        self.assertTrue(alive(server), "the fake worker's detached server never ran, or died with the run")
        self.cli("tick", env=env)        # the pass that reads the exit code
        self.assertTrue(gone_soon(server), "the detached server outlived the run that started it")
        ev = "\n".join(self.events(tid))
        self.assertIn(f"pid {server} (worker run ended)", ev)
        self.assertIn("http.server", ev, "the event does not say what was stopped")
        self.assertRegex(ev, r"running \d+s:", "the event does not say how long it had run")

    def test_every_stage_reaps_through_to_done(self):
        pidfile = self.tmp / "server.pids"
        env = {**self.env, "FAKE_DETACH_PIDFILE": str(pidfile)}
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        pids = [int(x) for x in pidfile.read_text().split()]
        self.assertGreaterEqual(len(pids), 2, "worker and verifier should each have started one")
        for pid in pids:
            self.assertTrue(gone_soon(pid), f"pid {pid} outlived its run")
        ev = "\n".join(self.events(tid))
        self.assertIn("(worker run ended)", ev)
        self.assertIn("(verifier run ended)", ev)

    def test_a_command_line_naming_the_worktree_is_enough(self):
        """Started elsewhere, but pointed at the worktree: `vite --root <worktree>`."""
        tid, wt = self.worker_finished()
        p = self.detached(self.tmp, [sys.executable, "-c", "import sys, time; time.sleep(120)", str(wt / "src")])
        self.cli("tick")
        self.assertTrue(self.stopped(p))

    def test_other_worktrees_and_sessions_are_never_touched(self):
        tid, wt = self.worker_finished()
        mine = self.detached(wt / "web")
        # the ticket next door: another worktree, and one whose name merely starts with ours
        other = self.detached(self.state / "wt" / "999-another-ticket")
        prefix = self.detached(Path(str(wt) + "-2"))
        # a Claude session somebody opened inside this very worktree, and its child
        session = self.detached(wt, ["bash", "-c", "exec -a claude bash -c 'sleep 120 & wait'"])
        outside = self.detached(self.tmp)
        self.cli("tick")
        self.assertTrue(self.stopped(mine), "the ticket's own leftover was not stopped")
        for p in (other, prefix, session, outside):
            self.assertIsNone(p.poll(), f"pid {p.pid} does not belong to this ticket and was stopped")
        self.assertTrue(alive(session.pid))
        ev = "\n".join(self.events(tid))
        self.assertIn(f"pid {mine.pid} ", ev)
        for p in (other, prefix, outside):
            self.assertNotIn(f"pid {p.pid} ", ev)
        # the session is never stopped; it is held as one only a person can end (#274)
        self.assertNotIn(f"stopped leftover process pid {session.pid} ", ev)
        self.assertIn(f"could not stop leftover process pid {session.pid} ", ev)

    def test_a_cancel_reaps_too(self):
        self.env["FAKE_WORKER_MODE"] = "hang"
        tid = self.ticket()
        self.cli("tick")
        for _ in range(50):
            if self.ticket_row(tid)["worktree"]:
                break
            time.sleep(0.1)
        wt = Path(self.ticket_row(tid)["worktree"])
        p = self.detached(wt)
        self.cli("cancel", str(tid))
        self.assertTrue(self.stopped(p), "a cancelled run left its process running")
        self.assertIn("(ticket cancelled)", "\n".join(self.events(tid)))


class SweepTest(ReapCase):
    """Leftovers of tickets that finished before any of this existed."""

    def _done_unmerged(self) -> tuple[int, Path]:
        # no merge right: the ticket is done and its worktree stays
        self._cfg(default_allowed=[])
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        wt = Path(self.ticket_row(tid)["worktree"])
        self.assertTrue(wt.is_dir())
        return tid, wt

    def test_orphans_lists_them_and_kill_stops_them(self):
        tid, wt = self._done_unmerged()
        p = self.detached(wt)
        self.finish_now(tid)
        out = self.cli("orphans")
        self.assertIn(f"pid {p.pid}", out, out)
        self.assertIn("orphans --kill", out)
        self.assertIsNone(p.poll(), "listing must not stop anything")
        out = self.cli("orphans", "--kill")
        self.assertIn("1 leftover process(es) stopped", out, out)
        self.assertTrue(self.stopped(p))
        self.assertIn(f"pid {p.pid} (stopped by `orphans --kill`)", "\n".join(self.events(tid)))
        self.assertIn("nothing orphaned", self.cli("orphans"))

    def sweep_due(self) -> None:
        """The pass that finished the ticket swept a moment ago; make the next one due."""
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("DELETE FROM meta WHERE key='leftover_sweep_at'")
        conn.commit()
        conn.close()

    def test_the_tick_sweeps_them(self):
        tid, wt = self._done_unmerged()
        p = self.detached(wt)
        self.finish_now(tid)
        self.cli("tick")
        self.assertIsNone(p.poll(), "swept again within LEFTOVER_SWEEP_SECONDS")
        self.sweep_due()
        self.cli("tick")
        self.assertTrue(self.stopped(p))
        self.assertIn(f"pid {p.pid} (ticket is done)", "\n".join(self.events(tid)))

    def test_a_deleted_worktree_is_still_recognised(self):
        """The worktree was removed under the leftover: its cwd is a folder that is gone."""
        tid, wt = self._done_unmerged()
        p = self.detached(wt / "app")
        self.cli("clean", str(tid))
        self.assertFalse(wt.exists())
        self.finish_now(tid)
        self.sweep_due()
        self.cli("tick")
        self.assertTrue(self.stopped(p), "a leftover whose worktree was deleted survived the sweep")

    def test_what_a_person_starts_later_is_left_alone(self):
        tid, wt = self._done_unmerged()
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET finished_at=? WHERE id=?", (time.time() - 3600, tid))
        conn.commit()
        conn.close()
        p = self.detached(wt)
        self.sweep_due()
        self.cli("tick")
        self.assertIn("nothing orphaned", self.cli("orphans"))
        self.assertIsNone(p.poll(), "a process started after the ticket finished was stopped")


class TestSuiteLeakTest(LoopCase):

    def events_of(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=? AND kind='reap'", (tid,))]
        conn.close()
        return rows

    def test_teardown_leaves_no_wrapper_or_fake_worker(self):
        self.env["FAKE_WORKER_MODE"] = "hang"
        tid = self.ticket()
        self.cli("tick")
        wrap_pid = self.ticket_row(tid)["pid"]
        self.assertTrue(alive(wrap_pid))
        procs = reap.matching(reap.snapshot(), [self.tmp])
        self.assertTrue(any("ustabasi.wrap" in p.command for p in procs), [p.command for p in procs])
        # a run that is still going has no leftovers: nothing of it is listed, stopped or told
        self.assertIn("nothing orphaned", self.cli("orphans"))
        self.assertTrue(alive(wrap_pid), "looking stopped a run that is still under way")
        self.assertEqual(self.events_of(tid), [])
        self.tearDown()
        self.assertFalse(alive(wrap_pid), "the wrapper outlived the test case")
        self.assertEqual([p.command for p in reap.matching(reap.snapshot(), [self.tmp])], [])


class MatchingTest(unittest.TestCase):

    def proc(self, cmd: str, cwd: str | None = None, pid: int = 999999) -> reap.Proc:
        return reap.Proc(pid, 1, os.getuid(), 10.0, cmd, cwd)

    def test_paths_are_matched_on_a_boundary(self):
        procs = [self.proc("node vite", "/w/12-a/web", 1001), self.proc("node vite", "/w/12-ab", 1002),
                 self.proc("python serve.py /w/12-a", None, 1003), self.proc("x --root=/w/12-a/x", None, 1004),
                 self.proc("python serve.py /w/12-abc/x", None, 1005)]
        found = {p.pid for p in reap.matching(procs, ["/w/12-a"])}
        self.assertEqual(found, {1001, 1003, 1004})

    def test_sessions_and_their_children_are_protected(self):
        fw_py = "/Library/Frameworks/Python.framework/Versions/3.12/Resources/Python.app/Contents/MacOS/Python"
        procs = [reap.Proc(2001, 1, os.getuid(), 1, "/x/_bundled/claude --output-format stream-json", "/w/1-a"),
                 reap.Proc(2002, 2001, os.getuid(), 1, "/bin/zsh -c make", "/w/1-a"),
                 reap.Proc(2003, 1, os.getuid(), 1, "node /opt/homebrew/bin/codex app-server", "/w/1-a"),
                 reap.Proc(2004, 1, os.getuid(), 1, "/v/bin/python3 /v/bin/divan serve", "/w/1-a"),
                 reap.Proc(2005, 1, os.getuid(), 1, "node vite", "/w/1-a"),
                 reap.Proc(2006, 1, os.getuid(), 1, "/opt/homebrew/bin/agy --conversation c1", "/w/1-a"),
                 reap.Proc(2007, 2006, os.getuid(), 1, "/bin/zsh -c git status", "/w/1-a"),
                 reap.Proc(2008, 1, os.getuid(), 1, "/v/bin/python3 -m divan serve", "/w/1-a"),
                 reap.Proc(2009, 1, os.getuid(), 1, "/v/bin/python3 -P -m divan.held hold k -- claude", "/w/1-a"),
                 reap.Proc(2010, 1, os.getuid(), 1, f"{fw_py} /v/bin/divan serve", "/w/1-a"),
                 reap.Proc(2011, 1, os.getuid(), 1, f"{fw_py} -I -m divan.held relay", "/w/1-a")]
        self.assertEqual([p.pid for p in reap.matching(procs, ["/w/1-a"])], [2005])

    def test_never_ourselves(self):
        me = reap.Proc(os.getpid(), os.getppid(), os.getuid(), 1, "python /w/1-a/x", "/w/1-a")
        self.assertEqual(reap.matching([me], ["/w/1-a"]), [])

    def test_ps_elapsed_time(self):
        self.assertEqual(reap._seconds("05:07"), 307)
        self.assertEqual(reap._seconds("02:00:01"), 7201)
        self.assertEqual(reap._seconds("5-16:00:00"), 5 * 86400 + 16 * 3600)
        self.assertEqual(reap.fmt_age(5 * 86400 + 16 * 3600), "5d 16h")


if __name__ == "__main__":
    unittest.main()
