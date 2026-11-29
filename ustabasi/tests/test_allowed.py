"""Night watch A15, A19, A20 (#169): what the verifier is shown, what a card may take away,
and what a worker may wait for.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import prompts, supervisor  # noqa: E402
from test_loop import LoopCase  # noqa: E402
from test_language import CARD, TICKET  # noqa: E402

LATE = "shipped on main after the branch was cut\n"


class VerifierDiffTest(LoopCase):
    def test_a_commit_on_main_after_the_cut_is_not_in_the_verifier_diff(self):
        """#132, 7 Oct 2026: against the base's tip, main's newer commits showed up reversed,
        as if the ticket had deleted them."""
        tid = self.ticket()
        self.commit_on_base(tid, "LATE.md", LATE, "unrelated work on main")
        self.run_until(tid, ["[done", "[blocked", "[failed"])
        prompts_ = sorted((self.state / "runs").glob(f"{tid}-r*-verifier.prompt"))
        self.assertTrue(prompts_, "the verifier never ran")
        for p in prompts_:
            text = p.read_text()
            self.assertIn("feature.txt", text, "the ticket's own work is in the diff")
            self.assertNotIn("LATE.md", text, f"{p.name}: main's later commit leaked into the diff")
            self.assertNotIn(LATE.strip(), text)

    def test_uncommitted_work_is_still_in_the_verifier_diff(self):
        """The merge-base diff is still against the working tree: a worker that forgot to
        commit is caught by the verifier, not hidden from it."""
        tid = self.ticket()
        self.commit_on_base(tid, "LATE.md", LATE, "unrelated work on main")
        self.wait_for_run_to_end(tid, "worker")
        wt = Path(self.ticket_row(tid)["worktree"])
        (wt / "README.md").write_text("left uncommitted by the worker\n")
        self.run_until(tid, ["[done", "[blocked", "[failed"])
        text = "".join(p.read_text() for p in (self.state / "runs").glob(f"{tid}-r*-verifier.prompt"))
        self.assertIn("left uncommitted by the worker", text)
        self.assertNotIn("LATE.md", text)


class AllowedTest(unittest.TestCase):
    CFG = {"default_allowed": ["merge"]}

    def test_a_card_adds_to_the_default(self):
        self.assertEqual(supervisor.ticket_allowed(self.CFG, {"allowed": ["pip installs"]}),
                         ["merge", "pip installs"])
        self.assertEqual(supervisor.ticket_allowed(self.CFG, {"allowed": ["push"]}), ["merge", "push"])
        self.assertEqual(supervisor.ticket_allowed(self.CFG, {}), ["merge"])

    def test_no_merge_takes_merge_away(self):
        self.assertNotIn("merge", supervisor.ticket_allowed(self.CFG, {"allowed": ["no-merge", "push"]}))

    def test_no_merge_is_documented(self):
        self.assertIn('"no-merge"', (ROOT / "README.md").read_text())


class AllowedLoopTest(LoopCase):
    def test_a_card_listing_only_installs_still_merges(self):
        """#113-#116, 7 Oct 2026: a card that listed only installs dropped merge silently."""
        tid = self.ticket(allowed=["pip installs"])
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[done", head, show)
        self.assertIn("merged into main", show)
        self.assertTrue((self.repo / "feature.txt").exists())

    def test_a_card_saying_no_merge_does_not_merge(self):
        tid = self.ticket(allowed=["no-merge"])
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[done", head, show)
        self.assertNotIn("merged into", show)
        self.assertFalse((self.repo / "feature.txt").exists())


class WaitingRuleTest(unittest.TestCase):
    def test_the_worker_prompt_says_the_check_stage_runs_the_full_command(self):
        """#133 lost ~90 minutes, #128 and #136 too: a verify_cmd started in the background
        dies with the worker's session, and the worker reported `waiting` for it."""
        p = prompts.worker_prompt(TICKET, CARD, [])
        self.assertIn("Because the check stage runs the full command after you, report done once the "
                      "tests for what you changed pass", p)

    def test_the_worker_prompt_keeps_the_full_suite_to_the_check_stage(self):
        """25 Oct 2026: workers ran the whole suite in their own shell beside the queue's
        checks, the Mac hit load 36 and correct code failed at the ceiling."""
        p = prompts.worker_prompt(TICKET, CARD, [])
        self.assertIn("Run the tests for what you changed", p)
        self.assertIn("Do not run the card's whole verify_cmd or the project's full test suite yourself", p)
        self.assertNotIn("Run the project's existing test suite and the mechanical check", p)
        self.assertIn("`waiting` is only for things that keep running after you exit — a deploy, CI, "
                      "a limit window", p)

    def test_the_worker_prompt_keeps_report_commands_in_the_foreground(self):
        """Night watch A63 (27 Oct 2026): backgrounded tests/screenshots ended the worker's turn
        and it parked as `waiting` mid-work; 13 wake-ups cost ~$48 in a day."""
        p = prompts.worker_prompt(TICKET, CARD, [])
        self.assertIn("A command whose result your report depends on — tests, Playwright, builds, "
                      "screenshots — runs in the foreground with a Bash timeout up to the maximum, "
                      "never with run_in_background", p)
        self.assertIn("`waiting` stays only for what keeps running after your session exits (rule 5b)", p)

    def test_the_schema_no_longer_offers_a_detached_test_run(self):
        desc = prompts.WORKER_SCHEMA["properties"]["wake_in_minutes"]["description"]
        self.assertNotIn("detached test run", desc)


if __name__ == "__main__":
    unittest.main()
