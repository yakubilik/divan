"""A worker refused by the content filter is not a crashing worker.

13 Oct 2026: #235 died three times in two minutes on 'API Error: Output blocked by content
filtering policy', each counted as a crash and resumed in the same context, then went
FAILED. A refusal is deterministic: one retry with a note that says what to do differently,
then triage.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sqlite3
import time
import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase


class RefusalTest(LoopCase):
    def events(self, tid: int, kind: str) -> list[str]:
        with sqlite3.connect(self.state / "ustabasi.db") as c:
            return [r[0] for r in c.execute(
                "SELECT msg FROM events WHERE ticket_id=? AND kind=? ORDER BY id", (tid, kind))]

    def test_a_refusal_is_its_own_event_and_not_a_crash(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "refusal"}
        self.tick_and_settle(tid, env=env)
        self.cli("tick", env=env)          # reaps the refused run
        row = self.ticket_row(tid)
        self.assertEqual(row["crashes"], 0)
        self.assertEqual(self.events(tid, "crash"), [])
        refusals = self.events(tid, "refusal")
        self.assertEqual(len(refusals), 1)
        self.assertIn("Output blocked by content filtering policy", refusals[0])

    def test_the_first_refusal_is_retried_once_with_a_note(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "refusal_once"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertEqual(len(self.events(tid, "refusal")), 1, show)
        self.assertEqual(self.events(tid, "crash"), [], show)
        # the note says what to do differently, and it reached the retried worker
        self.assertIn("Do not reproduce long source text", show)
        self.assertIn("Build files with scripts", show)
        prompts = sorted((self.state / "runs").glob(f"{tid}-r1-worker*.prompt"))
        self.assertTrue(any("Do not reproduce long source text" in p.read_text() for p in prompts),
                        "the note has to reach the retried worker's prompt")
        self.assertEqual(self.notifications(tid, ("blocked", "failed")), [], show)

    def test_a_second_refusal_goes_to_triage_not_to_failed(self):
        tid = self.ticket()
        # max_crashes is 1 here: were refusals crashes, the second would fail the ticket
        env = {**self.env, "FAKE_WORKER_MODE": "refusal", "FAKE_TRIAGE_MODE": "none"}
        seen = []
        for _ in range(8):
            head = self.tick_and_settle(tid, env=env)
            seen.append(self.ticket_row(tid)["stage"])
            if "[blocked" in head or "[failed" in head:
                break
            time.sleep(0.1)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertNotIn("[failed", self.status(tid), show)
        self.assertIn("triage", seen, show)
        self.assertEqual(len(self.events(tid, "refusal")), 2, show)
        self.assertIn("1 question(s) to triage before the owner", show)
        self.assertEqual(self.ticket_row(tid)["crashes"], 0)
        self.assertEqual(self.events(tid, "crash"), [], show)
        # triage settled nothing here, so the question reaches the owner as a block
        self.assertIn("[blocked", self.status(tid), show)
        self.assertIn("content filter", "\n".join(self.escalation_lines(tid)))

    def test_a_report_that_talks_about_the_filter_is_not_a_refusal(self):
        """A ticket about refusals (this one) reports with the phrase in it; that is a report."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "refusal_wordy"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[done", head)
        self.assertEqual(self.events(tid, "refusal"), [])

    def test_an_ordinary_crash_still_counts_and_fails(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "crash"}
        for _ in range(4):
            self.tick_and_settle(tid, env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[failed", self.status(tid), show)
        self.assertEqual(len(self.events(tid, "crash")), 2, show)
        self.assertEqual(self.events(tid, "refusal"), [], show)
        self.assertIn("worker crashed 2x", show)


if __name__ == "__main__":
    unittest.main()
