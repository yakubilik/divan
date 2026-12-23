"""A ticket put aside: `hold` stops it for as long as anybody likes, `release` lets it go on.

24 Dec 2026: tickets that had to wait for somebody's word were parked by writing a wake-up
time years away into the database, because the queue had no way to say "not until I say so".

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
import test_loop
from test_lanes import LaneCase

from ustabasi import supervisor  # noqa: E402


class HoldTest(LaneCase):
    _wait_for_transcript = test_loop.SessionTest._wait_for_transcript

    def test_a_running_ticket_stops_frees_its_lane_and_goes_on_in_its_own_session(self):
        a = self.queue("mobile one", lane="mobile")
        b = self.queue("mobile two", lane="mobile")
        self.cli("tick", env={**self.env, "FAKE_WORKER_MODE": "hang"})
        row = self.ticket_row(a)
        self._wait_for_transcript(a)
        self.cli("hold", str(a))
        self.assertFalse(supervisor._pid_alive(row["pid"]), "holding a running ticket stops it")
        self.tick_until(b, ("done",))               # the one behind it in the lane is not kept waiting
        held = self.ticket_row(a)
        self.assertEqual((held["status"], held["worktree"]), ("held", row["worktree"]))
        self.assertIn("held", self.cli("ls"))
        self.cli("release", str(a))
        self.cli("tick")
        argv = self.last_run_cmd(a, "worker")["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], row["session_id"])
        self.tick_until(a, ("done",))
        self.cli("hold", str(a), check=False)
        self.assertEqual(self.ticket_row(a)["status"], "done", "a finished ticket is not held")

    def test_a_held_question_comes_back_as_a_question_unless_it_was_answered(self):
        a = self.queue("mobile one")
        self.tick_until(a, ("failed",), env={**self.env, "FAKE_WORKER_MODE": "crash"})
        self.cli("hold", str(a))
        self.cli("release", str(a))
        self.assertEqual(self.ticket_row(a)["status"], "failed")
        self.cli("hold", str(a))
        self.cli("note", str(a), "try again")
        self.assertEqual(self.ticket_row(a)["status"], "held", "an answer does not start a held ticket")
        self.cli("release", str(a))
        self.assertEqual(self.ticket_row(a)["status"], "queued")
