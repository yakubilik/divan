"""A fresh follow-up of a huge ticket session gets one try (#526, same rule as #413): one that
blocks hands the rest of its round back to the ticket session, and a round that fails after one
is followed by a resume, not a fresh round. The follow-ups themselves are in test_followup.py.

Run: python3 -m unittest discover -s tests -p test_followup_fallback.py -v
"""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_followup import BIG, FollowupCase, _flag  # noqa: E402
from ustabasi import supervisor  # noqa: E402


class FallbackTest(FollowupCase):
    def test_a_fresh_follow_up_that_blocks_hands_back_to_the_ticket_session(self):
        self.knob_on()
        tid = self.ticket()
        show = self.done(tid, {**self.env, "FAKE_WORKER_MODE": "criteria_gap", "FAKE_CACHE_READ": BIG,
                               "FAKE_FRESH_BLOCKS": "1"})
        argvs = self.argvs(tid)
        own = self.own(tid)
        self.assertGreaterEqual(len(argvs), 3, show)
        self.assertNotIn("--resume", argvs[1])                  # the fresh follow-up, which blocked
        self.assertEqual(_flag(argvs[2], "--resume"), own)      # after triage: the ticket session
        self.assertTrue(self.prompts(tid)[2].startswith("[SAME SESSION, CONTINUED]"))
        self.assertIn("the fresh follow-up blocked; the rest of round 1 resumes the ticket session", show)

    def test_a_round_that_fails_after_a_fresh_follow_up_resumes_next_round(self):
        self.knob_on()
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "criteria_gap", "FAKE_CACHE_READ": BIG,
               "FAKE_VERIFIER_MODE": "fail"}
        for _ in range(12):
            self.tick_and_settle(tid, env=env)
            if list((self.state / "runs").glob(f"{tid}-*/r2-worker-*")):
                break
        argvs = self.argvs(tid)
        own = self.own(tid)
        self.assertNotIn("--resume", argvs[1])                  # r1's fresh follow-up
        self.assertEqual(_flag(argvs[2], "--resume"), own, argvs[2])    # r2: not a #413 fresh round
        self.assertNotIn("=== FRESH SESSION", self.prompts(tid)[2])
        self.assertIn("round 1 failed after a fresh follow-up; the next round resumes the ticket session",
                      self.cli("show", str(tid), "--events", "300"))

    def test_a_fresh_run_does_not_overwrite_the_ticket_sessions_size(self):
        self.knob_on()
        tid = self.ticket()
        # the ticket session's run reads 50M; the fresh one would report the same figure,
        # but only the ticket session's own runs may set it
        self.done(tid, {**self.env, "FAKE_WORKER_MODE": "criteria_gap", "FAKE_CACHE_READ": BIG})
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET session_cache_read=7 WHERE id=?", (tid,))
        conn.commit()
        conn.row_factory = sqlite3.Row
        t = conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        fresh_run = sorted((self.state / "runs").glob(f"{tid}-*/r1-worker-*"))[1]
        supervisor._record_cache_read(conn, t, fresh_run, {"usage": {"cache_read_input_tokens": 99}})
        conn.commit()
        conn.close()
        self.assertEqual(self.ticket_row(tid)["session_cache_read"], 7)


if __name__ == "__main__":
    unittest.main()
