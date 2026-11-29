"""A `done` report that does not claim its own criteria goes back before a verifier is spent.

Between 27 and 29 Sep 2026 only 6 of 30 finished tickets passed the verifier in round one;
15 took two rounds and 9 took three, and every extra round is a worker run plus a verifier
run. The worker report had no place to say, criterion by criterion, what it had actually
proven — so the first reader of that question was always the verifier.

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

from ustabasi import supervisor  # noqa: E402


class CriteriaGapTest(unittest.TestCase):
    """`supervisor.criteria_gap` on one report at a time."""

    def test_an_untested_criterion_is_a_gap(self):
        gap = supervisor.criteria_gap({"criteria": [
            {"criterion": "feature exists", "status": "met", "evidence": "test passes"},
            {"criterion": "has a test", "status": "untested", "evidence": "did not get to it"},
        ]})
        self.assertEqual(len(gap), 1)
        self.assertIn("has a test", gap[0])
        self.assertIn("untested", gap[0])

    def test_all_met_is_no_gap(self):
        self.assertEqual(supervisor.criteria_gap({"criteria": [
            {"criterion": "a", "status": "met", "evidence": "x"}]}), [])

    def test_a_report_without_the_field_is_not_a_gap(self):
        """An older worker, or a CLI that dropped the field, must behave exactly as before
        rather than bounce for ever on something it was never asked for."""
        self.assertEqual(supervisor.criteria_gap({"status": "done", "summary": "x"}), [])
        self.assertEqual(supervisor.criteria_gap({"criteria": None}), [])
        self.assertEqual(supervisor.criteria_gap({"criteria": []}), [])


class CheckSettlesTest(unittest.TestCase):
    """What the mechanical check settles instead of a hand-back (25 Oct 2026: 14 of the
    week's 29 hand-backs were a worker bounced for saying the suite was the check stage's)."""

    CMD = "cd app && npm test -- --watchAll=false && npx tsc --noEmit"

    def test_status_check_is_settled_when_the_card_has_a_verify_cmd(self):
        out = {"criteria": [
            {"criterion": "feature exists", "status": "met", "evidence": "test passes"},
            {"criterion": "full suite and tsc pass", "status": "check", "evidence": "ran the touched suites: ok"},
        ]}
        self.assertEqual(supervisor.check_settles(out, self.CMD), [1])
        self.assertEqual(supervisor.criteria_gap(out, verify_cmd=self.CMD), [])

    def test_status_check_without_a_verify_cmd_is_a_gap_that_says_so(self):
        out = {"criteria": [{"criterion": "full suite passes", "status": "check", "evidence": "x"}]}
        self.assertEqual(supervisor.check_settles(out, ""), [])
        self.assertEqual(supervisor.check_settles(out, None), [])
        gap = supervisor.criteria_gap(out, verify_cmd="")
        self.assertEqual(len(gap), 1)
        self.assertIn("no verify_cmd", gap[0])

    def test_an_untested_criterion_that_is_the_command_is_the_check_stage_s(self):
        """#394: the criterion copied the card's command and the worker called it untested
        because the full run was still going when the report was due."""
        out = {"criteria": [
            {"criterion": "cd app && npm test -- --watchAll=false && npx tsc --noEmit pass",
             "status": "untested", "evidence": "tsc exit 0; the full npm test was still running under load"},
            {"criterion": "has a test", "status": "untested", "evidence": "did not get to it"},
        ]}
        self.assertEqual(supervisor.check_settles(out, self.CMD), [0])
        gap = supervisor.criteria_gap(out, verify_cmd=self.CMD)
        self.assertEqual(len(gap), 1, gap)
        self.assertIn("has a test", gap[0])

    def test_one_segment_named_whole_is_enough_and_cd_is_not_a_segment(self):
        """#485: `./check.sh exits 0 with TARGET_NOTES ...` against
        `./check.sh && bash 09-denetim/.../sample-check.sh`; the `cd app` of a command is
        where it runs, not what it proves."""
        cmd = "./check.sh && bash 09-audit/re-verify/ih-dsp-10b-sample-check.sh"
        out = {"criteria": [
            {"criterion": "./check.sh exits 0 with TARGET_NOTES in citation_scope.d", "status": "unmet",
             "evidence": "the combined command failed only because two preview tests timed out"},
            {"criterion": "cd app is documented", "status": "untested", "evidence": ""},
        ]}
        self.assertEqual(supervisor.check_settles(out, cmd), [0])
        self.assertEqual(supervisor.check_settles(out, "cd app && npm test"), [])

    def test_a_segment_matches_whole_words_only_and_short_ones_never(self):
        shows = {"criteria": [{"criterion": "the check shows the count", "status": "untested", "evidence": ""}]}
        self.assertEqual(supervisor.check_settles(shows, "check sh"), [])
        make = {"criteria": [{"criterion": "make passes", "status": "untested", "evidence": ""}]}
        self.assertEqual(supervisor.check_settles(make, "make"), [])
        self.assertEqual(supervisor._check_segments("cd app && npm test -- --watchAll=false; npx tsc --noEmit"),
                         ["npm test -- --watchall=false", "npx tsc --noemit"])

    def test_met_and_owner_settled_entries_are_not_the_check_s(self):
        out = {"criteria": [
            {"criterion": "npm test passes", "status": "met", "evidence": "ran it: 12 passed"},
            {"criterion": "npm test covers the button", "status": "settled_by_owner", "evidence": "dropped",
             "owner_note": "Leave it for now"},
        ]}
        self.assertEqual(supervisor.check_settles(out, "npm test"), [])


class CriteriaLoopTest(LoopCase):
    """The whole ticket, against a worker that leaves a gap once."""

    def test_the_gap_goes_back_to_the_worker_and_not_to_the_verifier(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "criteria_gap"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertIn("criterion(s) not claimed as met", show)
        self.assertIn("does not claim these as met", show, "the worker was not told what to close")
        # the hand-back is not a round: the verifier never saw the first report
        self.assertIn("r1]", head, "the hand-back should not have cost a round")
        verifier_runs = list((self.state / "runs").glob(f"{tid}-*/r*-verifier-*"))
        self.assertEqual(len(verifier_runs), 1,
                         "a verifier ran on the report that admitted a gap")

    def test_a_second_gap_is_the_verifier_s_problem(self):
        """One hand-back, then the queue stops arguing: a session that says the same thing
        twice has made up its mind, and an independent reader is cheaper than a third ask."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "criteria_gap", "FAKE_CRITERIA_ALWAYS": "1"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertEqual(self.ticket_row(tid)["criteria_bounces"], 1,
                         "the same gap was handed back more than once")

    def test_a_criterion_left_to_the_check_is_not_handed_back(self):
        """Rule 5b's worker reports the suite criterion as `check`; the check stage runs the
        command, it passes, the verifier sees it, and the worker ran exactly once."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "criteria_check"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertIn("left to the mechanical check `test -f feature.txt`", show)
        self.assertNotIn("not claimed as met", show, "a criterion the check settles was handed back")
        self.assertEqual(self.ticket_row(tid)["criteria_bounces"], 0)
        worker_runs = list((self.state / "runs").glob(f"{tid}-*/r*-worker-*"))
        self.assertEqual(len(worker_runs), 1, "the worker ran again for something the check proves")

    def test_a_check_status_on_a_card_without_a_check_is_handed_back(self):
        """No verify_cmd, nothing runs after the worker: `check` is then a claim with no
        proof coming, and the hand-back says exactly that."""
        tid = self.ticket(verify_cmd=None)      # left out: a blank one is refused on `add`
        env = {**self.env, "FAKE_WORKER_MODE": "criteria_check"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertIn("not claimed as met", show)
        self.assertEqual(self.ticket_row(tid)["criteria_bounces"], 1)
        notes = "\n".join(n["text"] for n in json.loads(self.ticket_row(tid)["notes"] or "[]"))
        self.assertIn("no verify_cmd", notes)
        self.assertNotIn("not handed back", show, "a check nobody will run settled a criterion")
        self.assertTrue(list((self.state / "runs").glob(f"{tid}-*/r*-verifier-*")),
                        "after the one hand-back the verifier must get to read it")


if __name__ == "__main__":
    unittest.main()
