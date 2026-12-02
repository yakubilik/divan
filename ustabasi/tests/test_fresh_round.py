"""The round after a failed verifier or check runs in a fresh, small session, where the repo has it on.

Night watch A44 (20 Oct 2026): #399 r3 fixed a one-line structure warning in 3 turns for +$8.8
by resuming a 115M-token session, #397 r2 paid +$19 for 14 turns. #385 already gave the
merge-only round a session of its own; `fresh_round_after_failure` does the same for the round
a failure sends the ticket into. The ticket's own session is kept, and a fresh round that
blocks or fails again hands the next run back to it: one fresh attempt per failure.

Same harness as test_loop (the fake `claude` in tests/fakebin).

Run: python3 -m unittest discover -s tests -p test_fresh_round.py -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402
from ustabasi import config, prompts, supervisor  # noqa: E402


def _flag(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


class FreshRoundCase(LoopCase):
    def worker_cmds(self, tid: int, rnd: int) -> list[list[str]]:
        """argv of every worker run of that round, oldest first."""
        runs = sorted((self.state / "runs").glob(f"{tid}-*/r{rnd}-worker-*/cmd.json"),
                      key=lambda p: p.stat().st_mtime)
        return [json.loads(p.read_text())["argv"] for p in runs]

    def prompt(self, tid: int, rnd: int) -> str:
        return (self.state / "runs" / f"{tid}-r{rnd}-worker.prompt").read_text()

    def knob_on(self):
        self._cfg(fresh_round_after_failure={str(self.repo): True})


class FreshRoundTest(FreshRoundCase):
    def test_knob_on_the_round_after_a_failed_verifier_starts_fresh(self):
        self.knob_on()
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)

        own = _flag(self.worker_cmds(tid, 1)[0], "--session-id")
        self.assertTrue(own)
        # round 2 followed the verifier's fail: a brand-new session, no --resume
        argv = self.worker_cmds(tid, 2)[0]
        self.assertNotIn("--resume", argv)
        fresh = _flag(argv, "--session-id")
        self.assertTrue(fresh)
        self.assertNotEqual(fresh, own)
        self.assertIn("round after a failure in a fresh session", show)

        prompt = self.prompt(tid, 2)
        self.assertNotIn("[SAME SESSION", prompt)
        self.assertIn("=== FRESH SESSION (round 2) ===", prompt)
        self.assertIn("add feature.txt", prompt)                        # the card
        self.assertIn("  2. has a test", prompt)
        fail = prompt.split("What failed:\n", 1)[1]
        self.assertTrue(fail.startswith("Verifier round 1 failed"), fail[:300])   # the note
        self.assertIn("git diff of", prompt)
        self.assertIn("+feature v1", prompt)                            # the branch diff
        self.assertIn('"summary": "Added feature.txt"', prompt)         # the last report

        # the ticket's own session is untouched
        row = self.ticket_row(tid)
        self.assertEqual(row["session_id"], own)
        self.assertEqual(row["fresh_session"], fresh)
        self.assertIn(f"claude --resume {own}", self.cli("attach", str(tid)))

    def test_knob_off_resumes_the_ticket_session_as_today(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        self.assertIn("[done", head)
        own = _flag(self.worker_cmds(tid, 1)[0], "--session-id")
        argv = self.worker_cmds(tid, 2)[0]
        self.assertEqual(_flag(argv, "--resume"), own, argv)
        prompt = self.prompt(tid, 2)
        self.assertTrue(prompt.startswith("[SAME SESSION, CONTINUED]"), prompt[:200])
        self.assertNotIn("FRESH SESSION", prompt)
        self.assertEqual(self.ticket_row(tid)["session_id"], own)
        self.assertEqual(self.ticket_row(tid)["fresh_round"], 0)

    def test_a_failed_check_also_starts_the_next_round_fresh(self):
        self.knob_on()
        tid = self.ticket(verify_cmd="test -f never-there.txt")
        for _ in range(10):
            self.tick_and_settle(tid)
            if self.worker_cmds(tid, 2):
                break
        argv = self.worker_cmds(tid, 2)[0]
        self.assertNotIn("--resume", argv)
        fail = self.prompt(tid, 2).split("What failed:\n", 1)[1]
        self.assertTrue(fail.startswith("Mechanical check `test -f never-there.txt`"), fail[:300])
        own = _flag(self.worker_cmds(tid, 1)[0], "--session-id")
        self.assertEqual(self.ticket_row(tid)["session_id"], own)

    def test_a_fresh_round_that_blocks_resumes_the_ticket_session_next(self):
        self.knob_on()
        env = {**self.env, "FAKE_WORKER_MODE": "fresh_blocked"}
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)
        own = _flag(self.worker_cmds(tid, 1)[0], "--session-id")
        r2 = self.worker_cmds(tid, 2)
        self.assertGreaterEqual(len(r2), 2, show)
        self.assertNotIn("--resume", r2[0])                 # the one fresh attempt, which blocked
        self.assertEqual(_flag(r2[1], "--resume"), own)     # after triage: the ticket session
        self.assertNotIn("=== FRESH SESSION", self.prompt(tid, 2))
        self.assertEqual(self.ticket_row(tid)["session_id"], own)

    def test_a_fresh_round_that_fails_again_resumes_the_ticket_session_next(self):
        self.knob_on()
        env = {**self.env, "FAKE_VERIFIER_MODE": "fail"}
        tid = self.ticket()
        for _ in range(20):
            self.tick_and_settle(tid, env=env)
            if self.worker_cmds(tid, 3):
                break
        own = _flag(self.worker_cmds(tid, 1)[0], "--session-id")
        self.assertNotIn("--resume", self.worker_cmds(tid, 2)[0])
        r3 = self.worker_cmds(tid, 3)[0]
        self.assertEqual(_flag(r3, "--resume"), own, r3)
        self.assertNotIn("=== FRESH SESSION", self.prompt(tid, 3))
        self.assertIn("the next round resumes the ticket session",
                      self.cli("show", str(tid), "--events", "300"))
        self.assertEqual(self.ticket_row(tid)["session_id"], own)


class FreshRoundUnitTest(unittest.TestCase):
    def test_off_by_default_and_on_for_the_repos_named(self):
        self.assertFalse(supervisor.fresh_round_enabled(dict(config.DEFAULTS), "/repos/content"))
        cfg = {"fresh_round_after_failure": {"/repos/content": True}}
        self.assertTrue(supervisor.fresh_round_enabled(cfg, "/repos/content"))
        self.assertFalse(supervisor.fresh_round_enabled(cfg, "/repos/other"))
        self.assertFalse(supervisor.fresh_round_enabled({}, "/anything"))

    def test_the_block_carries_note_diff_and_report(self):
        t = {"round": 3, "branch": "b", "base_branch": "main"}
        block = prompts.fresh_round_block(t, "NOTE", "DIFF", {"summary": "REPORT"})
        for s in ("FRESH SESSION (round 3)", "NOTE", "DIFF", "REPORT", "git diff of b since the merge base with main"):
            self.assertIn(s, block)

    def test_the_diff_is_trimmed_like_the_merge_round(self):
        self.assertEqual(supervisor._trim_diff("abc", 5), "abc")
        self.assertTrue(supervisor._trim_diff("x" * 10, 5).startswith("xxxxx\n... [diff truncated at 5 chars"))


if __name__ == "__main__":
    unittest.main()
