"""A verifier pass has to speak to every done criterion before it is accepted.

Night watch A5 (10 Oct 2026): a pass was accepted when no finding was unmet, and nothing
checked that the findings covered the card. A criterion the verifier never mentioned went
through as if it had been checked.

Run: python3 -m unittest discover -s tests -v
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

from ustabasi import prompts, supervisor  # noqa: E402

CRITERIA = ["feature.txt exists", "has a test", "The README documents the new --fast flag in the usage section"]


def finding(label: str, status: str = "met") -> dict:
    return {"criterion": label, "status": status, "detail": "x"}


class UncoveredCriteriaTest(unittest.TestCase):
    """`supervisor.uncovered_criteria` on one verdict at a time."""

    def test_every_criterion_named_by_text_is_covered(self):
        self.assertEqual(supervisor.uncovered_criteria(CRITERIA, [finding(c) for c in CRITERIA]), [])

    def test_a_criterion_with_no_finding_is_named(self):
        self.assertEqual(supervisor.uncovered_criteria(CRITERIA, [finding(c) for c in CRITERIA[:2]]),
                         [CRITERIA[2]])

    def test_by_index(self):
        for labels in (["1", "2", "3"], ["1.", "#2", "[3]"], ["Criterion 1: x", "criterion 2 - y", "DoD item 3"]):
            self.assertEqual(supervisor.uncovered_criteria(CRITERIA, [finding(l) for l in labels]), [], labels)

    def test_an_index_does_not_cover_its_neighbours(self):
        self.assertEqual(supervisor.uncovered_criteria(CRITERIA, [finding("12"), finding("2")]),
                         [CRITERIA[0], CRITERIA[2]])

    def test_text_matches_loosely(self):
        """Case, punctuation and a quoted start of a long item all count."""
        labels = ["[1] Feature.txt EXISTS", "has a test — yes", "The README documents the new"]
        self.assertEqual(supervisor.uncovered_criteria(CRITERIA, [finding(l) for l in labels]), [])

    def test_a_short_word_is_not_a_quote(self):
        """`test` sits inside "has a test", but a fragment that short names nothing."""
        self.assertEqual(supervisor.uncovered_criteria(["has a test"], [finding("test")]), ["has a test"])

    def test_an_unmet_finding_still_covers(self):
        """Coverage is about being looked at; whether it passed is the verdict's business."""
        self.assertEqual(supervisor.uncovered_criteria(["a b c"], [finding("a b c", "unmet")]), [])

    def test_no_criteria_or_odd_findings(self):
        self.assertEqual(supervisor.uncovered_criteria([], None), [])
        self.assertEqual(supervisor.uncovered_criteria(["x y"], None), ["x y"])
        self.assertEqual(supervisor.uncovered_criteria(["x y"], ["x y", 3, {"criterion": None}]), ["x y"])


class SkippedPromptTest(unittest.TestCase):
    """The second run is told which criteria its first verdict left out."""

    T = {"round": 1, "title": "t", "worktree": "/w", "branch": "b", "base_branch": "main"}
    CARD = {"goal": "g", "done_criteria": CRITERIA}

    def test_the_rerun_prompt_names_them(self):
        p = prompts.verifier_prompt(self.T, self.CARD, [], None, "", "", None, skipped=[CRITERIA[2]])
        self.assertIn("SKIPPED CRITERIA", p)
        self.assertIn(f"  - {CRITERIA[2]}", p)

    def test_the_first_run_does_not_carry_it(self):
        p = prompts.verifier_prompt(self.T, self.CARD, [], None, "", "", None)
        self.assertNotIn("SKIPPED CRITERIA", p)
        self.assertIn("one finding per done criterion", p)


class CoverageLoopTest(LoopCase):
    """The whole ticket, against a verifier that passes without looking at one criterion."""

    def verifier_runs(self, tid: int) -> list[Path]:
        return sorted((self.state / "runs").glob(f"{tid}-*/r*-verifier-*"))

    def test_a_skipped_criterion_reruns_the_verifier_once_with_its_name(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "skip_once"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertIn("without a finding for 1 criterion(s); re-running it: has a test", show)
        runs = self.verifier_runs(tid)
        self.assertEqual(len(runs), 2, show)
        self.assertTrue(all(r.name.startswith("r1-") for r in runs), "the re-run must not cost a round")
        row = self.ticket_row(tid)
        self.assertEqual(row["round"], 1)
        self.assertEqual(row["coverage_round"], 1)
        self.assertEqual(json.loads(row["coverage_gap"]), ["has a test"])
        # the verdict on record is the one that covered the card, not the one that skipped
        labels = [f["criterion"] for f in json.loads(row["verdict"])["findings"]]
        self.assertEqual(labels, ["1. feature.txt exists", "2. has a test"])

    def test_a_second_skip_goes_to_the_owner_with_the_criterion_named(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "skip_always"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertEqual(len(self.verifier_runs(tid)), 2, "the verifier ran more than once again")
        row = self.ticket_row(tid)
        self.assertIn("- has a test", row["escalation"])
        self.assertIn("twice never looked at", row["ask"])
        self.assertIn("- has a test", row["ask"])
        self.assertLessEqual(len(row["ask"].splitlines()), 3, "the phone gets three lines")
        sent = self.notifications(tid, ("blocked",))
        self.assertEqual(len(sent), 1, show)
        self.assertIn("has a test", sent[0]["text"])
        self.assertNotIn("merged into main", show, "an unchecked criterion must not be merged")

    def test_a_covering_verdict_behaves_as_before(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertNotIn("coverage", show)
        self.assertEqual(self.ticket_row(tid)["coverage_round"], 0)
        self.assertEqual(self.notifications(tid, ("blocked", "failed")), [])


if __name__ == "__main__":
    unittest.main()
