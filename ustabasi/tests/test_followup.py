"""Content resumes stop re-reading huge sessions (#526).

Night watch A52 (24 Oct 2026): ten shop-content worker resumes of <=30 turns cost $15-98
each, $593 in all, each re-reading an 80-128M-token session. Two causes, two fixes:

- #484/#485/#486/#488 were bounced over their own verify_cmd: see test_check_criteria.py.
- the rest were park wake-ups, answers to blocks and bounces on the same big session. Where
  `fresh_round_after_failure` is on and the ticket session's last run read more cached tokens
  than `fresh_followup_cache_tokens`, such a follow-up starts fresh with #413's handoff.

Same harness as test_loop (the fake `claude` in tests/fakebin).

Run: python3 -m unittest discover -s tests -p test_followup.py -v
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402
from ustabasi import config, supervisor  # noqa: E402

BIG = str(50_000_000)       # over the 40M default
SMALL = str(1_000_000)


def _flag(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


class FollowupCase(LoopCase):
    def worker_runs(self, tid: int) -> list[dict]:
        """cmd.json of every worker run, oldest first."""
        runs = sorted((self.state / "runs").glob(f"{tid}-*/r*-worker-*/cmd.json"),
                      key=lambda p: p.stat().st_mtime)
        return [json.loads(p.read_text()) for p in runs]

    def argvs(self, tid):
        return [r["argv"] for r in self.worker_runs(tid)]

    def prompts(self, tid):
        return [r["stdin_messages"][0] for r in self.worker_runs(tid)]

    def knob_on(self):
        self._cfg(fresh_round_after_failure={str(self.repo): True})

    def own(self, tid):
        return _flag(self.argvs(tid)[0], "--session-id")

    def done(self, tid, env):
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)
        return show


class FreshFollowupTest(FollowupCase):
    def test_a_bounce_on_a_huge_session_starts_fresh_with_the_handoff(self):
        self.knob_on()
        tid = self.ticket()
        show = self.done(tid, {**self.env, "FAKE_WORKER_MODE": "criteria_gap", "FAKE_CACHE_READ": BIG})
        argvs, prompts = self.argvs(tid), self.prompts(tid)
        own = self.own(tid)
        self.assertNotIn("--resume", argvs[1], argvs[1])
        self.assertNotEqual(_flag(argvs[1], "--session-id"), own)
        self.assertIn("criteria bounce (the ticket session's last run read 50M cached tokens, over 40M) "
                      "in a fresh session", show)
        p = prompts[1]
        self.assertFalse(p.startswith("[SAME SESSION"), p[:200])
        self.assertIn("=== FRESH SESSION (round 1, criteria bounce) ===", p)
        self.assertIn("add feature.txt", p)                                  # the card
        why = p.split("What this run is for:\n", 1)[1]
        self.assertTrue(why.startswith("- [supervisor] You reported `done`"), why[:200])   # notes since
        self.assertIn("+feature v1", p)                                      # the branch diff
        self.assertIn('"summary": "Added feature.txt (turn 1)"', p)          # the last report
        row = self.ticket_row(tid)
        self.assertEqual(row["session_id"], own)
        self.assertEqual(row["session_cache_read"], int(BIG))
        self.assertIn(f"claude --resume {own}", self.cli("attach", str(tid)))

    def test_below_the_threshold_the_bounce_resumes_as_today(self):
        self.knob_on()
        tid = self.ticket()
        self.done(tid, {**self.env, "FAKE_WORKER_MODE": "criteria_gap", "FAKE_CACHE_READ": SMALL})
        self.assertEqual(_flag(self.argvs(tid)[1], "--resume"), self.own(tid))
        self.assertTrue(self.prompts(tid)[1].startswith("[SAME SESSION, CONTINUED]"))

    def test_other_repos_resume_as_today_however_big(self):
        tid = self.ticket()
        self.done(tid, {**self.env, "FAKE_WORKER_MODE": "criteria_gap", "FAKE_CACHE_READ": BIG})
        self.assertEqual(_flag(self.argvs(tid)[1], "--resume"), self.own(tid))
        self.assertNotIn("FRESH SESSION", self.prompts(tid)[1])

    def test_a_triage_answer_starts_fresh(self):
        self.knob_on()
        tid = self.ticket()
        show = self.done(tid, {**self.env, "FAKE_WORKER_MODE": "blocked", "FAKE_CACHE_READ": BIG})
        argvs, prompts = self.argvs(tid), self.prompts(tid)
        self.assertNotIn("--resume", argvs[1])
        self.assertIn("answer to a block (the ticket session's", show)
        why = prompts[1].split("What this run is for:\n", 1)[1]
        self.assertTrue(why.startswith("- [triage]"), why[:200])
        self.assertEqual(self.ticket_row(tid)["session_id"], self.own(tid))

    def test_an_owner_answer_starts_fresh(self):
        self.knob_on()
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "blocked", "FAKE_CACHE_READ": BIG, "FAKE_TRIAGE_MODE": "none"}
        self.run_until(tid, ["[blocked"], env=env)
        self.cli("note", str(tid), "Use the eu zone; EUR. Triage the rest yourself.")
        self.done(tid, env)
        argvs, prompts = self.argvs(tid), self.prompts(tid)
        self.assertNotIn("--resume", argvs[1])
        why = prompts[1].split("What this run is for:\n", 1)[1]
        self.assertIn("[user] Use the eu zone", why)

    def test_a_park_wake_up_starts_fresh(self):
        self.knob_on()
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "waiting", "FAKE_CACHE_READ": BIG}
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET wake_at=? WHERE id=?", (time.time() - 1, tid))
        conn.commit()
        conn.close()
        show = self.done(tid, env)
        self.assertNotIn("--resume", self.argvs(tid)[1])
        self.assertIn("park wake-up (the ticket session's", show)
        p = self.prompts(tid)[1]
        self.assertIn("=== FRESH SESSION (round 1, park wake-up) ===", p)
        self.assertIn("the wait your last report asked for is over", p)
        self.assertIn('"status": "waiting"', p)

    def test_only_a_marked_follow_up_goes_fresh(self):
        """A crash, a ceiling or a limit is not a follow-up: it resumes the ticket session
        however big it is. Only the three marked kinds are looked at."""
        tid = self.ticket()
        cfg = {"fresh_round_after_failure": {str(self.repo): True}, "fresh_followup_cache_tokens": 40_000_000}
        row = {**self.ticket_row(tid), "session_id": "x", "session_cache_read": int(BIG)}
        self.assertIsNone(supervisor._fresh_followup(row, cfg))
        for kind in ("bounce", "answer", "park"):
            self.assertEqual(supervisor._fresh_followup({**row, "followup": kind}, cfg), kind)
        self.assertIsNone(supervisor._fresh_followup({**row, "followup": "bounce", "followup_off": row["round"]}, cfg))
        # the knob at 0 is off
        self.assertIsNone(supervisor._fresh_followup({**row, "followup": "bounce"},
                                                     {**cfg, "fresh_followup_cache_tokens": 0}))


class ConfigTest(unittest.TestCase):
    def test_default_is_about_40m(self):
        self.assertEqual(config.DEFAULTS["fresh_followup_cache_tokens"], 40_000_000)


if __name__ == "__main__":
    unittest.main()
