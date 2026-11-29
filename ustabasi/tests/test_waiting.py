"""A worker that is not finished and has nothing to ask.

Ticket #5 is why this exists. Its worker had left a 45-minute Maestro suite running
detached and needed to be looked at again when it finished. The only two endings the
schema offered were `done` and `blocked`, so it said `blocked` and wrote the word
"Nothing" where the question goes. The queue did what it is built to do with a block:
it woke the owner, six times over ten hours, about a suite that had gone green half an
hour in. Nobody was wrong; there was no word for what the worker meant.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase

from ustabasi import supervisor


class WaitingTest(LoopCase):
    def _env(self, **extra):
        return {**self.env, "FAKE_WORKER_MODE": "waiting", **extra}

    def _set_wake(self, tid: int, at: float | None) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET wake_at=? WHERE id=?", (at, tid))
        conn.commit()
        conn.close()

    def _park(self, tid: int, env) -> dict:
        """One worker round that reports `waiting`, and the row it leaves behind."""
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        return self.ticket_row(tid)

    def test_waiting_is_not_a_block(self):
        """The whole point: nothing red, nobody told, no question invented."""
        tid = self.ticket()
        row = self._park(tid, self._env())
        self.assertEqual(row["status"], "queued")
        self.assertFalse(row["escalation"], "waiting must not fill the escalation column")
        self.assertEqual(self.notifications(tid), [], "nobody is woken for a ticket that is merely waiting")
        self.assertIn("waiting", self.cli("show", str(tid), "--events", "50"))

    def test_it_is_held_until_its_own_clock_runs_out(self):
        tid = self.ticket()
        row = self._park(tid, self._env())
        self.assertGreater(row["wake_at"], time.time(), "the clock should still be in the future")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        hold = supervisor.hold_reason(conn, conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone())
        conn.close()
        self.assertIsNotNone(hold)
        self.assertIn("waiting", hold)
        # and a pass really does pass it over rather than start it
        self.cli("tick", env=self._env())
        self.assertEqual(self.ticket_row(tid)["status"], "queued")

    def test_the_clock_running_out_resumes_it(self):
        tid = self.ticket()
        self._park(tid, self._env())
        self._set_wake(tid, time.time() - 1)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self._env())
        self.assertIn("[done", head, self.cli("show", str(tid)))

    def test_the_clock_is_cleared_when_the_round_starts(self):
        """A clock that has run out must not survive into the round it released, or the
        next `waiting` on the same ticket is measured against a stale one."""
        tid = self.ticket()
        self._park(tid, self._env())
        self._set_wake(tid, time.time() - 1)
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self._env())
        self.assertIsNone(self.ticket_row(tid)["wake_at"])

    def test_an_absurd_clock_is_clamped(self):
        """A mistyped number must not park a ticket past the night it was meant to be
        worked in — quietly, because a hold tells nobody."""
        tid = self.ticket()
        row = self._park(tid, self._env(FAKE_WAKE_MINUTES="9999"))
        self.assertLessEqual(row["wake_at"] - time.time(), supervisor.WAKE_MAX_MINUTES * 60 + 5)

    def test_a_zero_clock_is_floored(self):
        tid = self.ticket()
        row = self._park(tid, self._env(FAKE_WAKE_MINUTES="0"))
        self.assertGreaterEqual(row["wake_at"] - time.time(), supervisor.WAKE_MIN_MINUTES * 60 - 5)


class TriageSecondLookTest(LoopCase):
    """Triage ran once per round. The unit is the block, not the round."""

    def test_a_new_question_in_the_same_round_is_triaged_again(self):
        """#5's shape exactly: triage settles the first question, the worker carries on
        and minutes later trips over a different one. That one had never been looked at
        by anything automated, and went straight to a person."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "blocked_then_new"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "80")
        self.assertNotIn("already ran in round", show,
                         "the second, different question was refused a look")
        self.assertIn("[done", head, show)
        self.assertEqual(self.notifications(tid, ("blocked",)), [],
                         "both questions were settled without waking the owner")
        self.assertEqual(self.ticket_row(tid)["triage_runs"], 2)

    def test_the_same_question_twice_is_not_triaged_again(self):
        """The other half of the rule, and the one that stops a loop: a worker repeating
        the question triage just answered is not asking anything new."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "blocked_always"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "80")
        self.assertIn("already ran in round", show)
        self.assertEqual(self.ticket_row(tid)["status"], "blocked")
