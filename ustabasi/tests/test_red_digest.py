"""A red ticket that runs out of reminders must not become a red ticket nobody mentions.

#5 got six reminders over ten hours on 28-29 Sep 2026, none answered, and then the queue
never spoke of it again; it sat blocked until the owner cancelled it by hand the next morning.
Going quiet was the deliberate part — reminder spam is worse — but from a phone, silence and
having been forgotten look exactly the same.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402


class RedEndingTest(LoopCase):
    """One last message when the run ends, then a daily line while it is still red."""

    def setUp(self):
        super().setUp()
        # reminders exhausted after one, and no quiet window, so a case is a few ticks long
        self._cfg(reminder_max=1, reminder_first_minutes=0, reminder_every_minutes=0,
                  quiet_hours=[])
        self.tid = self.ticket()
        self.env = {**self.env, "FAKE_WORKER_MODE": "crash"}

    def _go_red(self) -> None:
        self.run_until(self.tid, ["[failed", "[blocked"], env=self.env)

    def test_the_last_reminder_is_followed_by_a_sentence_saying_it_was_the_last(self):
        self._go_red()
        self.cli("tick", env=self.env)          # the one reminder
        self.cli("tick", env=self.env)          # the run is over
        texts = [n["text"] for n in self.notifications(self.tid, ("last_call",))]
        self.assertEqual(len(texts), 1, self.cli("show", str(self.tid), "--events", "60"))
        self.assertIn("no more reminders", texts[0])
        self.assertIn("reminders unanswered", texts[0], "it does not say why it stopped")
        self.assertIn(f"ustabasi note {self.tid}", texts[0], "no way back in from the message")
        self.assertIn(f"cancel {self.tid}", texts[0])

    def test_it_is_said_once_and_not_every_tick(self):
        self._go_red()
        for _ in range(6):
            self.cli("tick", env=self.env)
        self.assertEqual(len(self.notifications(self.tid, ("last_call",))), 1)

    def test_an_answer_ends_the_reminders_without_a_last_call(self):
        """Answered is not the same as given up on: nothing final is sent for a ticket that
        was actually dealt with."""
        self._cfg(reminder_max=5, reminder_first_minutes=0, reminder_every_minutes=0,
                  quiet_hours=[])        # headroom, so the answer lands mid-run
        self._go_red()
        self.cli("note", str(self.tid), "try again, deps were missing")
        for _ in range(3):
            self.cli("tick", env=self.env)
        self.assertEqual(self.notifications(self.tid, ("last_call",)), [])

    def test_the_daily_line_names_every_red_ticket_and_comes_once_a_day(self):
        self._go_red()
        self.cli("tick", env=self.env)
        digests = self.notifications(self.tid, ("digest",)) + [
            n for n in self._all_notifications() if n["kind"] == "digest"]
        self.assertTrue(digests, "a red queue produced no daily line")
        self.assertIn(f"#{self.tid}", digests[0]["text"])
        self.assertIn("waiting for an answer", digests[0]["text"])
        before = len([n for n in self._all_notifications() if n["kind"] == "digest"])
        for _ in range(4):
            self.cli("tick", env=self.env)
        self.assertEqual(len([n for n in self._all_notifications() if n["kind"] == "digest"]),
                         before, "the daily line came more than once in a day")

    def test_nothing_is_sent_when_nothing_is_red(self):
        self.cli("tick")            # a queue with one queued ticket and no red one
        self.assertEqual([n for n in self._all_notifications() if n["kind"] == "digest"], [])

    def test_quiet_hours_hold_the_daily_line(self):
        # this hour and the next: the case may run across the turn of the hour
        h = time.localtime().tm_hour
        self._cfg(reminder_max=1, reminder_first_minutes=0, reminder_every_minutes=0,
                  quiet_hours=[h, (h + 2) % 24])
        self._go_red()
        self.cli("tick", env=self.env)
        self.assertEqual([n for n in self._all_notifications() if n["kind"] == "digest"], [],
                         "the daily line was sent inside the quiet window")

    def _all_notifications(self) -> list[dict]:
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("SELECT * FROM notifications ORDER BY id")]
        conn.close()
        return rows


if __name__ == "__main__":
    unittest.main()
