"""A leftover the reaper could not stop reaches the owner, and keeps reaching him until it is gone (#274).

#270 stopped what a run left running and wrote a `reap` event; what it could not stop stayed
an event nobody reads. Now it is held per ticket and sent as kind `leftover` every
`leftover_nag_minutes` while it is alive, with one `leftover_cleared` line once it is not.

The passes run in this process, so that a process can be made unkillable (`reap._signal`
drops its SIGKILL) and the minimum age lowered; the leftovers are started through a shell
that exits at once, so they are nobody's child here, the way a backgrounded dev server is.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_reap import ReapCase, alive, gone_soon  # noqa: E402

from ustabasi import config, reap, supervisor  # noqa: E402

#: a dev server that ignores SIGTERM
STUBBORN = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(300)"
POLITE = "import time; time.sleep(300)"


class LeftoverCase(ReapCase):

    def setUp(self):
        super().setUp()
        self.orphans: list[int] = []
        self.unkillable: set[int] = set()
        self.min_age = 0

    def tearDown(self):
        for pid in self.orphans:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        super().tearDown()

    def orphan(self, cwd: Path, code: str = STUBBORN, session: bool = False) -> int:
        """A process in `cwd` whose parent has already exited (its PPID is 1). `session`: a
        `claude` (a framework Python re-execs itself and loses its argv[0], sleep does not)."""
        cwd.mkdir(parents=True, exist_ok=True)
        cmd = "exec -a claude /bin/sleep 300" if session else f'exec {sys.executable} -c "$2"'
        r = subprocess.run(["/bin/bash", "-c", f'cd "$1" && ({cmd} </dev/null >/dev/null 2>&1 & echo $!)',
                            "sh", str(cwd), code], capture_output=True, text=True, check=True)
        pid = int(r.stdout.strip())
        self.orphans.append(pid)
        time.sleep(0.5)
        self.assertTrue(alive(pid))
        return pid

    def _signal(self, pid: int, sig: int) -> None:
        if pid in self.unkillable and sig == signal.SIGKILL:
            return                          # a process SIGKILL does not end
        os.kill(pid, sig)

    def tick(self) -> None:
        """One pass, in this process, against this case's state and config."""
        with ExitStack() as st:
            st.enter_context(mock.patch.object(config, "STATE_DIR", self.state))
            st.enter_context(mock.patch.object(config, "CONFIG_FILE", self.cfg))
            st.enter_context(mock.patch.dict(os.environ, {"USTABASI_FAKE_NET": "up", "USTABASI_FAKE_FREE_GB": "100",
                                                          "USTABASI_FAKE_LOAD": "0"}))
            st.enter_context(mock.patch.object(reap, "_signal", self._signal))
            st.enter_context(mock.patch.object(supervisor, "LEFTOVER_MIN_AGE_SECONDS", self.min_age))
            supervisor.tick()

    def done_ticket(self) -> tuple[int, Path]:
        self._cfg(default_allowed=[])
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        return tid, Path(self.ticket_row(tid)["worktree"])

    def sweep_due(self) -> None:
        self.meta_del("leftover_sweep_at")

    def meta_del(self, key: str) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("DELETE FROM meta WHERE key=?", (key,))
        conn.commit()
        conn.close()

    def held(self, tid: int) -> dict:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        row = conn.execute("SELECT value FROM meta WHERE key=?", (f"leftover:{tid}",)).fetchone()
        conn.close()
        return json.loads(row[0]) if row else {}

    def minutes_pass(self, tid: int, minutes: float) -> None:
        """The last nag was sent `minutes` earlier than it was."""
        state = self.held(tid)
        state["nagged_at"] -= minutes * 60
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE meta SET value=? WHERE key=?", (json.dumps(state), f"leftover:{tid}"))
        conn.commit()
        conn.close()

    def nags(self, tid: int) -> list[str]:
        return [n["text"] for n in self.notifications(tid, ("leftover",))]

    def unkillable_leftover(self) -> tuple[int, Path, int]:
        tid, wt = self.done_ticket()
        pid = self.orphan(wt / "web")
        self.unkillable.add(pid)
        self.finish_now(tid)
        self.sweep_due()
        self.tick()
        return tid, wt, pid


class ReportTest(LeftoverCase):

    def test_a_process_that_survives_sigkill_is_sent_to_the_owner(self):
        tid, wt, pid = self.unkillable_leftover()
        nags = self.nags(tid)
        self.assertEqual(len(nags), 1, nags)
        text = nags[0]
        self.assertIn(f"#{tid} ", text)
        self.assertIn(f"pid {pid} ", text)
        self.assertIn("signal.SIG_IGN", text, "the command is not named")
        self.assertRegex(text, rf"pid {pid} · \d+s ·", "the age is not named")
        self.assertIn("SIGTERM, then SIGKILL: still running", text, "what was tried is not said")
        self.assertIn(f"ustabasi leftover {tid} --ignore", text)
        ev = "\n".join(self.events(tid))
        self.assertIn(f"could not stop leftover process pid {pid} (ticket is done)", ev)
        self.assertNotIn(f"stopped leftover process pid {pid} ", ev, "reported as stopped")

    def test_a_session_in_the_worktree_is_never_signalled_but_is_reported(self):
        tid, wt = self.done_ticket()
        pid = self.orphan(wt, session=True)
        self.finish_now(tid)
        self.sweep_due()
        self.tick()
        self.assertTrue(alive(pid), "a session was signalled")
        nags = self.nags(tid)
        self.assertEqual(len(nags), 1, nags)
        self.assertIn(f"pid {pid} ", nags[0])
        self.assertIn(reap.NOT_SIGNALLED_SESSION, nags[0])

    def test_found_again_after_it_was_reaped_once(self):
        """The run-end reap thought it stopped it (its check said gone); the sweep finds it again."""
        tid, wt = self.done_ticket()
        pid = self.orphan(wt / "web")
        self.unkillable.add(pid)
        self.finish_now(tid)
        with mock.patch.object(reap, "_alive", lambda p: False):
            self.sweep_due()
            self.tick()
        self.assertIn(f"stopped leftover process pid {pid} ", "\n".join(self.events(tid)))
        self.assertEqual(self.nags(tid), [])
        self.sweep_due()
        self.tick()
        nags = self.nags(tid)
        self.assertEqual(len(nags), 1, nags)
        self.assertIn("stopped once already", nags[0])
        self.assertIn("found again", nags[0])


class RepeatTest(LeftoverCase):

    def test_repeats_every_nag_interval_then_stops_with_one_cleared_line(self):
        tid, wt, pid = self.unkillable_leftover()
        self.assertEqual(len(self.nags(tid)), 1)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 1, "sent again before leftover_nag_minutes")
        self.minutes_pass(tid, 4)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 1, "sent again after 4 of 5 minutes")
        self.minutes_pass(tid, 1.1)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 2, "not sent again after 5 minutes")
        self.minutes_pass(tid, 5.1)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 3)
        # The owner ends it by hand
        os.kill(pid, signal.SIGKILL)
        self.assertTrue(gone_soon(pid))
        self.minutes_pass(tid, 5.1)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 3, "nagged about a process that is gone")
        cleared = self.notifications(tid, ("leftover_cleared",))
        self.assertEqual(len(cleared), 1)
        self.assertLess(len(cleared[0]["text"].splitlines()), 2, "the cleared message is one line")
        self.assertEqual(self.held(tid), {})
        self.tick()
        self.assertEqual(len(self.notifications(tid, ("leftover", "leftover_cleared"))), 4, "kept talking")

    def test_the_interval_comes_from_config(self):
        self._cfg(leftover_nag_minutes=1, default_allowed=[])
        tid, wt, pid = self.unkillable_leftover()
        self.minutes_pass(tid, 1.1)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 2)


class NeverTest(LeftoverCase):

    def test_what_the_reaper_stopped_stays_an_event(self):
        tid, wt = self.done_ticket()
        pid = self.orphan(wt / "web", POLITE)
        self.finish_now(tid)
        self.sweep_due()
        self.tick()
        self.assertTrue(gone_soon(pid))
        self.tick()
        self.assertIn(f"stopped leftover process pid {pid} ", "\n".join(self.events(tid)))
        self.assertEqual(self.notifications(tid, ("leftover", "leftover_cleared")), [])
        self.assertEqual(self.held(tid), {})

    def test_a_process_younger_than_two_minutes_is_not_sent(self):
        self.min_age = supervisor.LEFTOVER_MIN_AGE_SECONDS
        self.assertEqual(self.min_age, 120)
        tid, wt, pid = self.unkillable_leftover()
        self.tick()
        self.assertIn(str(pid), self.held(tid)["procs"], "not held at all")
        self.assertEqual(self.nags(tid), [])
        # once it is old enough it is
        self.min_age = 0
        self.tick()
        self.assertEqual(len(self.nags(tid)), 1)

    def test_a_process_of_a_live_run_is_never_sent(self):
        self.env["FAKE_WORKER_MODE"] = "hang"
        tid = self.ticket()
        self.cli("tick")
        for _ in range(50):
            if self.ticket_row(tid)["worktree"] and self.ticket_row(tid)["pid"]:
                break
            time.sleep(0.1)
        time.sleep(1)
        t = self.ticket_row(tid)
        procs = reap.snapshot()
        run = reap.descendants(procs, [t["pid"]]) - {t["pid"]}
        self.assertTrue(run, "the hung run has no processes")
        # what the reaper would hold at a run's end leaves the run's own processes out
        self.assertEqual(reap.unstoppable(procs, supervisor.ticket_paths(t), exclude=(t["pid"],)), [])
        # and were one of them held anyway, it is not sent while the run is live (the nag
        # alone: a whole pass would kill this hung run, stale_minutes being 0 here)
        with ExitStack() as st:
            st.enter_context(mock.patch.object(config, "STATE_DIR", self.state))
            st.enter_context(mock.patch.object(config, "CONFIG_FILE", self.cfg))
            st.enter_context(mock.patch.object(supervisor, "LEFTOVER_MIN_AGE_SECONDS", 0))
            from ustabasi import db
            with db.tx() as conn:
                held = [(p, "test") for p in procs if p.pid in run]
                supervisor._hold_leftovers(conn, db.get(conn, tid), held, "test")
            with db.tx() as conn:
                supervisor._nag_leftovers(conn, config.load())
        self.assertEqual(set(self.held(tid)["procs"]), {str(pid) for pid in run}, "the run's processes were let go")
        self.assertEqual(self.nags(tid), [])
        self.cli("cancel", str(tid))


class SilenceTest(LeftoverCase):

    def test_leftover_ignore_silences_one_ticket(self):
        tid, wt, pid = self.unkillable_leftover()
        out = self.cli("leftover", str(tid))
        self.assertIn(f"pid {pid}", out)
        out = self.cli("leftover", str(tid), "--ignore")
        self.assertIn("silenced", out)
        self.assertIn("leftover nag silenced by `ustabasi leftover --ignore`", "\n".join(self.events(tid, "leftover")))
        self.minutes_pass(tid, 30)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 1, "nagged after --ignore")
        self.assertIn("already silenced", self.cli("leftover", str(tid), "--ignore"))

    def test_a_note_answers_the_nag(self):
        tid, wt, pid = self.unkillable_leftover()
        out = self.cli("note", str(tid), "ok, looking at it", "--from", "hermes")
        self.assertIn(f"leftover nag for #{tid} silenced", out)
        self.assertIn("leftover nag silenced by a note (hermes)", "\n".join(self.events(tid, "leftover")))
        self.minutes_pass(tid, 30)
        self.tick()
        self.assertEqual(len(self.nags(tid)), 1, "nagged after the note")

    def test_a_note_without_a_nag_silences_nothing(self):
        tid, wt = self.done_ticket()
        out = self.cli("note", str(tid), "unrelated")
        self.assertNotIn("silenced", out)
        self.assertEqual(self.events(tid, "leftover"), [])


class OwnerTest(unittest.TestCase):

    def test_another_users_process_is_reported_not_signalled(self):
        other = reap.Proc(3001, 1, os.getuid() + 1, 500, "/usr/bin/python3 -m http.server --directory /w/1-a")
        mine = reap.Proc(3002, 1, os.getuid(), 500, "node vite", "/w/1-a")
        self.assertEqual([p.pid for p in reap.matching([other, mine], ["/w/1-a"])], [3002])
        self.assertEqual([(p.pid, why) for p, why in reap.unstoppable([other, mine], ["/w/1-a"])],
                         [(3001, reap.NOT_SIGNALLED_OWNER)])

    def test_the_push_stays_id_title_kind(self):
        from ustabasi import notify
        payload = json.loads(notify._rac_payload(7, "Fake feature", "leftover"))
        self.assertEqual(payload["data"]["kind"], "leftover")
        self.assertNotIn("pid", payload["body"])
        self.assertIn("#7", payload["title"])


if __name__ == "__main__":
    unittest.main()
