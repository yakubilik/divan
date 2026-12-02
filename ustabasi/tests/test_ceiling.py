"""A round that keeps running out of clock is a card that does not fit, not a run to retry.

Ticket #5 ("test every screen and button against the deployed API") hit the 180-minute
worker ceiling four times across 876 minutes and about $180 of opus, and was cancelled by
hand on the second day. The supervisor did the right thing each time — ask for a wrap-up,
kill, re-queue — but the loop had no exit: a ceiling hit was filed under `crashes`, and any
successful report cleared that counter.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402


class CeilingTest(LoopCase):

    def setUp(self):
        super().setUp()
        # no clock at all for the worker and no grace, so one hit costs a few ticks instead
        # of hours; stale_minutes high so silence is never the reason it is killed.
        self._cfg(stale_minutes=600, grace_minutes=0, max_ceiling_hits=2, max_crashes=99,
                  max_runtime_minutes={"worker": 0, "check": 60, "verifier": 60})
        self.tid = self.ticket()
        self.env = {**self.env, "FAKE_WORKER_MODE": "hang"}

    def _tick_until_hits(self, n: int, ticks: int = 40) -> None:
        for _ in range(ticks):
            self.cli("tick", env=self.env)
            if self.ticket_row(self.tid)["ceiling_hits"] >= n:
                return
        self.fail(f"never reached {n} ceiling hit(s)\n{self.cli('show', str(self.tid), '--events', '60')}")

    def test_running_out_of_clock_once_is_just_another_round(self):
        self._tick_until_hits(1)
        row = self.ticket_row(self.tid)
        self.assertNotIn(row["status"], ("blocked", "failed"),
                         "a first ceiling hit must not stop the ticket")
        self.assertIsNone(row["escalation"])
        self.assertEqual(self.notifications(self.tid, ("blocked", "failed")), [],
                         "nobody is woken for an ordinary long round")
        self.assertIn("ran out of clock", self.cli("show", str(self.tid), "--events", "60"))

    def test_past_the_budget_the_card_is_the_problem_and_the_owner_is_told(self):
        self._tick_until_hits(3)
        for _ in range(3):
            self.cli("tick", env=self.env)
        row = self.ticket_row(self.tid)
        self.assertEqual(row["status"], "blocked", self.cli("show", str(self.tid), "--events", "60"))
        why = row["escalation"] or ""
        self.assertIn("does not fit in one round", why)
        self.assertIn("3 times", why, "the count the owner needs to judge the card is missing")
        self.assertIn("Split it", why, "the message has to say what to do instead of answering")
        self.assertTrue(self.notifications(self.tid, ("blocked",)), "the block reached nobody")

    def test_a_new_round_starts_the_budget_again(self):
        """A ticket that legitimately needs several long rounds is not what this catches."""
        self._tick_until_hits(1)
        row = self.ticket_row(self.tid)
        self.assertEqual(row["ceiling_round"], row["round"])
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET round = round + 1 WHERE id = ?", (self.tid,))
        conn.commit()
        conn.close()
        self._tick_until_hits(1)
        self.assertEqual(self.ticket_row(self.tid)["ceiling_hits"], 1,
                         "the new round inherited the previous round's hits")


if __name__ == "__main__":
    unittest.main()
