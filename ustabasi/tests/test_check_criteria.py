"""Criteria the card's verify_cmd proves go to the check, not back to the worker (#526).

Night watch A52 (24 Oct 2026): #484/#485/#486/#488 reported done leaving exactly './check.sh
exits 0' and './check.sh && bash SAMPLE_CHECK exits 0' unclaimed -- the card's own verify_cmd --
and the criteria bounce resumed an 80-128M-token session to run what the check stage runs
anyway. Those now go to the check, and a passing check counts them met. The fresh follow-ups of
the same ticket are in test_followup.py.

Run: python3 -m unittest discover -s tests -p test_check_criteria.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402
from ustabasi import supervisor  # noqa: E402

# #484's card and the two criteria its first done report left untested, word for word
VERIFY_484 = "./check.sh && bash 09-audit/re-verify/ih-dsp-10a-sample-check.sh"
UNCLAIMED_484 = [
    "./check.sh exits 0 with TARGET_NOTES in citation_scope.d/<REPORT stem>.txt (strict gate conditions)",
    "SAMPLE_CHECK one-line wrapper exists and ./check.sh && bash SAMPLE_CHECK exits 0",
]
REPORT_484 = {"status": "done", "summary": "everything but the combined check",
              "criteria": [{"criterion": "single-key ≤ 10 % per note, counts in REPORT", "status": "met",
                            "evidence": "gate: 18/198 = 9.1 %"}]
              + [{"criterion": c, "status": "untested",
                  "evidence": "preview tests timed out at 300 s under load ~19"} for c in UNCLAIMED_484]}


class VerifyCmdRuleTest(unittest.TestCase):
    """`check_covers` / `split_gap` on #484's own report."""

    def test_484s_two_unclaimed_criteria_are_the_checks(self):
        for c in UNCLAIMED_484:
            self.assertTrue(supervisor.check_covers(c, VERIFY_484), c)
        gap, covered = supervisor.split_gap(REPORT_484, set(), VERIFY_484)
        self.assertEqual(gap, [])
        self.assertEqual(covered, UNCLAIMED_484)

    def test_a_criterion_the_check_does_not_name_still_bounces(self):
        report = {**REPORT_484, "criteria": REPORT_484["criteria"] + [
            {"criterion": "REPORT lists every changed claim", "status": "untested", "evidence": "not yet"}]}
        gap, covered = supervisor.split_gap(report, set(), VERIFY_484)
        self.assertEqual(len(gap), 1)
        self.assertIn("REPORT lists every changed claim — untested", gap[0])
        self.assertEqual(covered, UNCLAIMED_484)

    def test_without_a_verify_cmd_everything_is_a_gap_as_before(self):
        gap, covered = supervisor.split_gap(REPORT_484, set(), None)
        self.assertEqual(gap, supervisor.criteria_gap(REPORT_484))
        self.assertEqual(covered, [])

    def test_only_a_whole_command_counts(self):
        self.assertTrue(supervisor.check_covers("`npm test` passes", "npm test"))
        self.assertTrue(supervisor.check_covers("bash x.sh exits 0", "./a.sh && bash x.sh"))
        self.assertFalse(supervisor.check_covers("./check.sh.bak is removed", "./check.sh"))
        self.assertFalse(supervisor.check_covers("tools/check.sh is documented", "./check.sh"))
        self.assertFalse(supervisor.check_covers("feature.txt exists", "./check.sh"))
        self.assertFalse(supervisor.check_covers("anything", ""))

    def test_the_chain_is_split_into_its_commands(self):
        self.assertEqual(supervisor.verify_cmd_commands("./check.sh  &&  bash X"),
                         ["./check.sh && bash X", "./check.sh", "bash X"])


class VerifyCmdLoopTest(LoopCase):
    """#484 replayed through the loop: a repo with ./check.sh and a sample check."""

    def setUp(self):
        super().setUp()
        (self.repo / "check.sh").write_text("#!/bin/sh\ntest -f feature.txt\n")
        (self.repo / "check.sh").chmod(0o755)
        sample = self.repo / "09-audit" / "re-verify" / "ih-dsp-10a-sample-check.sh"
        sample.parent.mkdir(parents=True)
        sample.write_text("test -f test_feature.txt\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@x", "-c", "user.name=t",
                        "commit", "-qm", "checks"], check=True)

    def ticket_484(self):
        return self.ticket(verify_cmd=VERIFY_484,
                           done_criteria=["feature.txt exists"] + UNCLAIMED_484 + ["has a test"])

    def test_only_check_criteria_unclaimed_goes_to_the_check_not_back(self):
        tid = self.ticket_484()
        env = {**self.env, "FAKE_WORKER_MODE": "unclaimed", "FAKE_UNCLAIMED": json.dumps(UNCLAIMED_484)}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "200")
        self.assertIn("[done", head, show)
        self.assertEqual(self.ticket_row(tid)["criteria_bounces"], 0, show)
        self.assertNotIn("not claimed as met; handed back", show)
        self.assertEqual(len(list((self.state / "runs").glob(f"{tid}-*/r1-worker-*"))), 1,
                         "the worker session was resumed for what the check runs")
        self.assertIn("2 unclaimed criterion(s) left to the mechanical check", show)
        self.assertIn("verify_cmd passed: 2 criterion(s) it proves counted as met", show)
        report = json.loads(self.ticket_row(tid)["report"])
        self.assertNotIn("check_covers", report)
        self.assertEqual({c["status"] for c in report["criteria"]}, {"met"}, report)
        self.assertIn("mechanical check `" + VERIFY_484 + "` found nothing against it", report["criteria"][1]["evidence"])

    def test_a_criterion_the_check_does_not_cover_still_bounces(self):
        tid = self.ticket_484()
        env = {**self.env, "FAKE_WORKER_MODE": "unclaimed", "FAKE_UNCLAIMED": json.dumps(UNCLAIMED_484),
               "FAKE_UNCLAIMED_ONCE": json.dumps(["has a test"])}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "200")
        self.assertIn("[done", head, show)
        self.assertEqual(self.ticket_row(tid)["criteria_bounces"], 1, show)
        self.assertIn("1 criterion(s) not claimed as met; handed back", show)
        note = [n for n in json.loads(self.ticket_row(tid)["notes"]) if "does not claim these" in n["text"]]
        self.assertEqual(len(note), 1)
        self.assertIn("has a test", note[0]["text"])
        self.assertNotIn("./check.sh", note[0]["text"], "the check's own criteria were handed back too")
        # the second done report still leaves the check's two to the check
        self.assertIn("verify_cmd passed: 2 criterion(s) it proves counted as met", show)

    def test_a_failing_check_counts_nothing(self):
        tid = self.ticket(verify_cmd="./check.sh && test -f never-there.txt",
                          done_criteria=["feature.txt exists", "./check.sh exits 0"])
        env = {**self.env, "FAKE_WORKER_MODE": "unclaimed", "FAKE_UNCLAIMED": json.dumps(["./check.sh exits 0"])}
        for _ in range(6):
            self.tick_and_settle(tid, env=env)
            if list((self.state / "runs").glob(f"{tid}-*/r2-worker-*")):
                break
        show = self.cli("show", str(tid), "--events", "200")
        self.assertIn("left to the mechanical check", show)
        self.assertIn("verify_cmd failed", show)
        self.assertNotIn("counted as met", show)


if __name__ == "__main__":
    unittest.main()
