"""Triage answers from the owner's own notes before asking him again (#345).

17 Oct 2026, #321: the owner wrote "I never said TestFlight, putting it on the phone is
enough" on the ticket. The TestFlight criterion stayed on the card, the verifier handed back
on it, and triage asked "shall I delete the TestFlight and store criteria and close it" twice
that night.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase
from ustabasi import prompts

TESTFLIGHT = "the build is on TestFlight and submitted to the App Store"
CRITERIA = ["the app installs on the phone over USB", TESTFLIGHT, "the home screen shows the new list"]
NOTE = "I never said TestFlight, putting it on the phone is enough"
QUESTION = "shall I delete the TestFlight and store criteria and close it?"
TICKET = {"round": 1, "title": "t", "repo": "/r", "branch": "b", "base_branch": "main", "worktree": "/w"}


class PromptTest(unittest.TestCase):
    def test_triage_reads_his_notes_as_answers(self):
        card = {"goal": "g", "done_criteria": CRITERIA, "verify_cmd": "true"}
        notes = [{"from": "user", "text": NOTE}, {"from": "hermes", "text": "skip the store"}]
        p = prompts.triage_prompt(TICKET, card, notes, [QUESTION], "s")
        self.assertIn("=== HIS NOTES ARE ANSWERS ===", p)
        self.assertIn("Before you leave any question for the owner, read the ticket's notes above for an answer", p)
        self.assertIn("quote their note in `answer`", p)
        self.assertIn("do not ask them again", p)
        self.assertIn("\"don't do X\"", p)
        self.assertIn("`dropped_criteria`", p)
        self.assertIn("never answer for the owner and never drop a criterion", p)
        # the notes themselves, labelled by who wrote them
        self.assertIn(f"[user] {NOTE}", p)
        self.assertIn("[hermes] skip the store", p)

    def test_schema_carries_dropped_criteria(self):
        schema = prompts.triage_schema("tr")
        self.assertIn("dropped_criteria", schema["required"])
        item = schema["properties"]["dropped_criteria"]["items"]
        self.assertEqual(set(item["required"]), {"q", "criterion", "note"})

    def test_verifier_does_not_hand_back_on_a_withdrawn_criterion(self):
        card = {"goal": "g", "done_criteria": CRITERIA, "verify_cmd": "true"}
        p = prompts.verifier_prompt(TICKET, card, [{"from": "user", "text": NOTE}], {}, "", "", 0)
        self.assertIn("A criterion that a `[user]` note explicitly withdraws", p)
        self.assertIn("is not a reason to fail", p)
        self.assertIn("never `[hermes]` or `[triage]`", p)


class Replay321Test(LoopCase):
    def events(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        try:
            return [r[0] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=? ORDER BY id", (tid,))]
        finally:
            conn.close()

    def run_321(self, source: str):
        tid = self.ticket(done_criteria=list(CRITERIA))
        self.cli("note", str(tid), NOTE, "--from", source)
        env = {**self.env, "FAKE_WORKER_MODE": "blocked", "FAKE_BLOCKED_ON": json.dumps([QUESTION]),
               "FAKE_TRIAGE_MODE": "from_notes"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        return tid, head, self.cli("show", str(tid), "--events", "200")

    def test_his_note_drops_the_criterion_and_he_is_not_asked(self):
        tid, head, show = self.run_321("user")
        self.assertIn("[done", head, show)
        # no push to the owner
        self.assertNotIn("ESCALATION", show)
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [])
        self.assertIn("unblocked the ticket without waking the owner", show)
        # resolved, quoting his note
        tri = json.loads(self.ticket_row(tid)["triage"])
        self.assertEqual([r["q"] for r in tri["resolved"]], [1])
        self.assertIn(NOTE, tri["resolved"][0]["answer"])
        self.assertEqual(tri["remaining"], [])
        # the criterion is gone from the card, the others stay in order
        card = json.loads(self.ticket_row(tid)["card"])
        self.assertEqual(card["done_criteria"], [CRITERIA[0], CRITERIA[2]])
        # and an event says which one and why
        edited = [e for e in self.events(tid) if e.startswith("triage dropped done criterion")]
        self.assertEqual(edited, [f"triage dropped done criterion 2 ({TESTFLIGHT}): the owner's note says \"{NOTE}\""])
        # the worker that resumes is told, and the verifier's card no longer carries it
        worker = [p.read_text() for p in (self.state / "runs").glob(f"{tid}-r*-worker.prompt")]
        self.assertTrue(any("Done criterion 2" in p and "is off the card" in p for p in worker))
        verifier = [p.read_text() for p in (self.state / "runs").glob(f"{tid}-r*-verifier.prompt")]
        self.assertTrue(verifier)
        self.assertNotIn(f"  2. {TESTFLIGHT}", verifier[-1])

    def test_a_hermes_note_saying_the_same_drops_nothing(self):
        tid, head, show = self.run_321("hermes")
        card = json.loads(self.ticket_row(tid)["card"])
        self.assertEqual(card["done_criteria"], CRITERIA, "a [hermes] note is never the owner's answer")
        self.assertNotIn("triage dropped done criterion", show)
        self.assertIn("refused to drop done criterion 2: the quote is not from one of the owner's own notes", show)
        # so the question is his, and it goes to him
        self.assertIn("[blocked", head, show)
        self.assertIn(f"- {QUESTION}", self.escalation_lines(tid))
        tri = json.loads(self.ticket_row(tid)["triage"])
        self.assertEqual(tri["resolved"], [])


if __name__ == "__main__":
    unittest.main()
