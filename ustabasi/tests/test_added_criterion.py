"""A requirement the owner adds mid-ticket is a done criterion, not a note the verifier may skip.

Night watch A37: on 15 Oct 2026 the owner added "a leftover process MUST reach me" to #270. It
went in as a `[user]` note, the verifier prompt said notes are not done criteria, #270
passed with the advisory "The owner's note ... is not implemented", and #274 had to be filed.
`ustabasi note N "..." --criterion` appends the words to the card instead.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import prompts  # noqa: E402

ADDED = "a leftover process reaches the owner until it is gone"


class OwnerCase(LoopCase):
    """The CLI as the owner runs it: not from inside a session the queue started (this suite
    itself may be running in one, and the role would be inherited)."""

    def setUp(self):
        super().setUp()
        self.env.pop("USTABASI_ROLE", None)


class NoteCriterionCliTest(OwnerCase):
    """What `note --criterion` writes, and who may use it."""

    def events(self, tid: int, kind: str) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute(
            "SELECT msg FROM events WHERE ticket_id=? AND kind=? ORDER BY id", (tid, kind))]
        conn.close()
        return rows

    def test_it_appends_to_the_card_marks_the_note_and_writes_an_event(self):
        tid = self.ticket()
        out = self.cli("note", str(tid), ADDED, "--criterion")
        self.assertIn("criterion 3 added", out)
        row = self.ticket_row(tid)
        self.assertEqual(json.loads(row["card"])["done_criteria"], ["feature.txt exists", "has a test", ADDED])
        note = json.loads(row["notes"])[-1]
        self.assertEqual((note["from"], note["text"], note["criterion"]), ("user", ADDED, 3))
        crit = self.events(tid, "criteria")
        self.assertEqual(len(crit), 1)
        self.assertIn(ADDED, crit[0])
        self.assertIn("criterion 3", self.cli("show", str(tid)))

    def test_it_is_accepted_while_a_run_is_live(self):
        """The way `edit --verify` is: the card changes under a running worker."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        self.cli("tick", env=env)
        self.assertIn("running", self.status(tid))
        self.cli("note", str(tid), ADDED, "--criterion", env=env)
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "running", "a criterion must not stop the run")
        self.assertEqual(json.loads(row["card"])["done_criteria"][-1], ADDED)
        self.cli("cancel", str(tid))

    def test_a_plain_note_keeps_its_meaning(self):
        tid = self.ticket()
        self.cli("note", str(tid), "link TTL is 7 days")
        row = self.ticket_row(tid)
        self.assertEqual(json.loads(row["card"])["done_criteria"], ["feature.txt exists", "has a test"])
        self.assertNotIn("criterion", json.loads(row["notes"])[-1])
        self.assertEqual(self.events(tid, "criteria"), [])

    def test_hermes_cannot_add_a_criterion(self):
        tid = self.ticket()
        r = self.cli_raw("note", str(tid), ADDED, "--criterion", "--from", "hermes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("only the owner's own words become done criteria", r.stderr)
        row = self.ticket_row(tid)
        self.assertEqual(len(json.loads(row["card"])["done_criteria"]), 2)
        self.assertEqual(json.loads(row["notes"]), [], "a refused criterion must not land as a note either")

    def test_a_queue_session_cannot_add_a_criterion(self):
        tid = self.ticket()
        r = self.cli_raw("note", str(tid), ADDED, "--criterion", env={**self.env, "USTABASI_ROLE": "worker"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("only the owner's own words", r.stderr)

    def test_help_documents_it(self):
        self.assertIn("--criterion", self.cli("note", "--help"))

    def cli_raw(self, *args, env=None):
        import subprocess
        return subprocess.run([sys.executable, "-m", "ustabasi.cli", *args], cwd=ROOT, env=env or self.env,
                              capture_output=True, text=True)


class AddedCriterionVerifierTest(OwnerCase):
    """The next verifier gets it, and the coverage gate holds a pass to it."""

    def verifier_prompts(self, tid: int) -> list[str]:
        return [p.read_text() for p in sorted((self.state / "runs").glob(f"{tid}-r*-verifier.prompt"))]

    def test_a_verdict_that_omits_it_is_handed_back(self):
        """The fake verifier judges only the two criteria the ticket was written with."""
        tid = self.ticket()
        self.cli("note", str(tid), ADDED, "--criterion")
        env = {**self.env, "FAKE_VERIFIER_MODE": "skip_always"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertIn(f"re-running it: {ADDED}", show)
        self.assertNotIn("merged into main", show, "a pass that skipped the added criterion was merged")
        self.assertIn(f"- {ADDED}", self.ticket_row(tid)["escalation"])
        prompt = self.verifier_prompts(tid)[0]
        self.assertIn(f"  3. {ADDED}", prompt, "the verifier was not given the added criterion in its list")
        self.assertIn("added as done criterion 3", prompt)

    def test_a_verdict_that_judges_it_passes(self):
        tid = self.ticket()
        self.cli("note", str(tid), ADDED, "--criterion")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        labels = [f["criterion"] for f in json.loads(self.ticket_row(tid)["verdict"])["findings"]]
        self.assertIn(ADDED, labels)


class AddedCriterionPromptTest(unittest.TestCase):
    T = {"round": 2, "title": "t", "worktree": "/w", "branch": "b", "base_branch": "main"}
    CARD = {"goal": "g", "done_criteria": ["feature.txt exists", "has a test", ADDED]}
    NOTES = [{"ts": 1, "from": "user", "text": ADDED, "criterion": 3}]
    VERDICT = {"findings": [{"criterion": "1. feature.txt exists", "status": "met", "detail": "x"},
                            {"criterion": "2. has a test", "status": "unmet", "detail": "y"}]}

    def test_the_verifier_is_told_added_criteria_bind(self):
        p = prompts.verifier_prompt(self.T, self.CARD, self.NOTES, None, "", "", None)
        self.assertIn(f"  3. {ADDED}", p)
        self.assertIn(f"[user, added as done criterion 3] {ADDED}", p)
        self.assertIn("Criteria the owner added mid-ticket are already in that list", p)
        self.assertNotIn("Neither is a done criterion", p)

    def test_the_worker_is_told_added_criteria_bind(self):
        p = prompts.worker_prompt(self.T, self.CARD, self.NOTES)
        self.assertIn("The owner can add a done criterion while the ticket runs", p)
        self.assertIn(f"  3. {ADDED}", p)

    def test_a_later_round_lists_it_as_open(self):
        """'The list below is your whole job now' must not drop a criterion added after the verdict."""
        p = prompts.worker_prompt(self.T, self.CARD, self.NOTES, self.VERDICT)
        block = p.split("=== THIS ROUND")[1].split("=== RULES")[0]
        self.assertIn("ADDED BY THE OWNER SINCE", block)
        self.assertIn(f"  ✗ {ADDED}", block)

    def test_no_added_block_without_an_added_criterion(self):
        card = {"goal": "g", "done_criteria": ["feature.txt exists", "has a test"]}
        p = prompts.worker_prompt(self.T, card, [], self.VERDICT)
        self.assertNotIn("ADDED BY THE OWNER SINCE", p)


if __name__ == "__main__":
    unittest.main()
