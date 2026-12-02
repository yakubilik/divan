"""An owner answer that settles a criterion settles it on the card, with a record (#491).

23 Oct 2026, #477: blocked on "add a cancel-subscription button?", the owner answered by note
"Leave it for now". The resumed worker reported done but rightly did not call the criterion
that asked for the button met; the criteria bounce handed it back, it blocked again and he
got a second push for the same question until Hermes rewrote the card by hand. The same on
#423/#431 (21 Oct).

Run: python3 -m unittest discover -s tests -p test_owner_settles.py -v
"""
from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import db, prompts, supervisor  # noqa: E402

BUTTON = "a cancel-subscription button on the settings screen"


def _report(quote: str, criterion: str = BUTTON) -> dict:
    return {"status": "done", "summary": "x", "criteria": [
        {"criterion": "feature.txt exists", "status": "met", "evidence": "test -f"},
        {"criterion": criterion, "status": "settled_by_owner", "evidence": "not added", "owner_note": quote}]}


class SettleByOwnerTest(unittest.TestCase):
    """`supervisor.settle_by_owner` on one ticket at a time."""

    def setUp(self):
        with db.tx() as conn:
            self.tid = db.add_ticket(conn, title="Settings", repo="/tmp", card={
                "goal": "g", "done_criteria": ["feature.txt exists", BUTTON]})

    def _block(self):
        with db.tx() as conn:
            db.event(conn, self.tid, "blocked", "add a cancel-subscription button?")
        time.sleep(0.01)

    def _note(self, text, source="user"):
        with db.tx() as conn:
            db.add_note(conn, self.tid, text, source)
        time.sleep(0.01)

    def _settle(self, out):
        with db.tx() as conn:
            t = db.get(conn, self.tid)
            accepted = supervisor.settle_by_owner(conn, t, out)
            gap = supervisor.criteria_gap(out, accepted)
            row = db.get(conn, self.tid)
            events = [dict(e) for e in db.events_for(conn, self.tid, 100)]
        return accepted, gap, json.loads(row["card"])["done_criteria"], events

    def test_his_note_after_the_block_settles_and_rewrites_the_criterion(self):
        self._block()
        self._note("Leave it for now")
        accepted, gap, criteria, events = self._settle(_report("Leave it for now"))
        self.assertEqual(accepted, {1})
        self.assertEqual(gap, [])
        day = time.strftime("%-d %b")
        self.assertEqual(criteria, ["feature.txt exists", f"not added: settled by the owner {day} — Leave it for now"])
        edited = [e["msg"] for e in events if e["kind"] == "edited"]
        self.assertEqual(len(edited), 1, events)
        self.assertIn(BUTTON, edited[0], "the old wording is not on record")
        self.assertIn("not added: settled by the owner", edited[0], "the new wording is not on record")

    def test_a_quote_of_hermes_is_ignored_and_the_gap_stays(self):
        self._block()
        self._note("Leave it for now", source="hermes")
        accepted, gap, criteria, events = self._settle(_report("Leave it for now"))
        self.assertEqual(accepted, set())
        self.assertEqual(len(gap), 1)
        self.assertEqual(criteria[1], BUTTON, "the card was rewritten on Hermes' words")
        self.assertFalse([e for e in events if e["kind"] == "edited"])
        self.assertTrue([e for e in events if e["kind"] == "criteria" and "not settled" in e["msg"]])

    def test_his_note_from_before_the_block_does_not_count(self):
        self._note("Leave it for now")
        self._block()
        accepted, gap, criteria, _ = self._settle(_report("Leave it for now"))
        self.assertEqual(accepted, set())
        self.assertEqual(len(gap), 1)
        self.assertEqual(criteria[1], BUTTON)

    def test_no_block_no_settling(self):
        self._note("Leave it for now")
        accepted, gap, _, _ = self._settle(_report("Leave it for now"))
        self.assertEqual((accepted, len(gap)), (set(), 1))

    def test_a_quote_he_never_wrote_is_ignored(self):
        self._block()
        self._note("Leave it for now")
        accepted, gap, criteria, _ = self._settle(_report("do not add the button at all"))
        self.assertEqual((accepted, len(gap)), (set(), 1))
        self.assertEqual(criteria[1], BUTTON)

    def test_the_criterion_may_be_named_by_number(self):
        self._block()
        self._note("Leave it for now, we will look later")
        accepted, gap, criteria, _ = self._settle(_report("Leave it for now", criterion="2. the button"))
        self.assertEqual((accepted, gap), ({1}, []))
        self.assertTrue(criteria[1].startswith("not added: settled by the owner"))


class PromptTest(unittest.TestCase):
    def test_the_schema_has_the_status_and_the_quote(self):
        item = prompts.WORKER_SCHEMA["properties"]["criteria"]["items"]["properties"]
        self.assertIn("settled_by_owner", item["status"]["enum"])
        self.assertIn("owner_note", item)

    def test_the_worker_prompt_says_when_to_use_it(self):
        t = {"title": "x", "worktree": "/w", "branch": "b", "base_branch": "main", "round": 1}
        p = prompts.worker_prompt(t, {"goal": "g", "done_criteria": ["a"]}, [])
        self.assertIn("settled_by_owner", p)
        self.assertIn("after that block", p)
        self.assertIn("never a `[hermes]`", p)

    def test_the_verifier_judges_the_rewritten_wording(self):
        t = {"title": "x", "worktree": "/w", "branch": "b", "base_branch": "main", "round": 1}
        p = prompts.verifier_prompt(t, {"goal": "g", "done_criteria": ["a"]}, [], {}, "", "", 0)
        self.assertIn("settled by the owner <date>", p)
        self.assertIn("never fail the ticket because the original wording", p)


class Replay477Test(LoopCase):
    """The whole ticket: block, his note, a done report that names his answer."""

    def _ticket(self):
        return self.ticket(done_criteria=["feature.txt exists", BUTTON])

    def test_his_answer_is_not_asked_again(self):
        tid = self._ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "owner_settles"}
        head = self.run_until(tid, ["[blocked", "[done", "[failed"], env=env)
        self.assertIn("[blocked", head)
        self.cli("note", str(tid), "Leave it for now")
        head = self.run_until(tid, ["[blocked", "[done", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "200")
        self.assertIn("[done", head, show)
        row = self.ticket_row(tid)
        self.assertEqual(row["criteria_bounces"], 0, "his answer was bounced back to the worker")
        self.assertEqual(len(self.notifications(tid, ("blocked",))), 1, "he was asked twice\n" + show)
        self.assertIn("settled by the owner's note", show)
        card = json.loads(row["card"]) if isinstance(row["card"], str) else row["card"]
        self.assertTrue(card["done_criteria"][1].startswith("not added: settled by the owner"), card)
        self.assertIn("verify_cmd passed", show)
        self.assertTrue(list((self.state / "runs").glob(f"{tid}-*/r*-verifier-*")), "no verifier ran")

    def test_a_hermes_note_does_not_settle_it(self):
        tid = self._ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "owner_settles"}
        self.assertIn("[blocked", self.run_until(tid, ["[blocked", "[done", "[failed"], env=env))
        self.cli("note", "--from", "hermes", str(tid), "Leave it for now")
        self.run_until(tid, ["[blocked", "[done", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "200")
        row = self.ticket_row(tid)
        self.assertEqual(row["criteria_bounces"], 1, "the bounce did not happen as before\n" + show)
        self.assertIn("not settled by the owner", show)
        self.assertNotIn("settled by the owner's note", show)
        card = json.loads(row["card"]) if isinstance(row["card"], str) else row["card"]
        self.assertEqual(card["done_criteria"][1], BUTTON)


if __name__ == "__main__":
    unittest.main()
