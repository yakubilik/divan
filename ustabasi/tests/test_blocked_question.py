"""A blocked push asks one plain, whole question, and an answer to a one-criterion block
settles that criterion (#527).

Night watch A56, 24 Oct 2026: #507 blocked with "#507: the pre-screen file stayed in the
same record as the first sample: shall we accept this order difference and close it, or
rewrite the history and run every round…" — cut before its choices ended, in the ticket's own jargon. The owner's
answer "Never mind, skip it" went in with `note --criterion` and became criterion 16; the
worker's settled_by_owner named criterion 5 by paraphrase, nothing matched, and it bounced.

Run: python3 -m unittest discover -s tests -p test_blocked_question.py -v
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
from test_added_criterion import OwnerCase  # noqa: E402

from ustabasi import db, notify, prompts, supervisor  # noqa: E402

#: The question triage handed to the owner on #507, whole (runs/507-…/r2-triage stdout).
#: Translated into English: the repository carries no word of the owner's language.
Q507 = ("#507: the pre-screen file stayed in the same record as the first sample: shall we accept "
        "this order difference and close it, or rewrite the history and run every round again from the start?")
QUESTION = ("shall we accept this order difference and close it, or rewrite the history and run every "
            "round again from the start?")
TITLE = "Content batch: re-verify chapters 14.3-14.4"
PRESCREEN = ("PRE-SCREEN: PRESCREEN is committed, its commit precedes the first MANIFEST's seed commit, it "
             "was produced by Claude Opus 5.5 (claude -p, model recorded in the JSON)")
CRITERIA = ["feature.txt exists", "has a test", "round 1 is graded", "the audit ran", PRESCREEN]
ANSWER = "Never mind, skip it"


class PromptTest(unittest.TestCase):
    """1. The worker and triage are told what a blocked question looks like on the owner's phone."""

    T = {"title": "x", "worktree": "/w", "branch": "b", "base_branch": "main", "round": 1}
    CARD = {"goal": "g", "done_criteria": ["a"]}

    def _check(self, text: str):
        self.assertIn("ONE plain sentence for a phone, in Turkish", text)
        for term in ("pre-screen", "sample", "round names", "MANIFEST", "criterion numbers"):
            self.assertIn(term, text)
        self.assertIn("ends in its choices", text)
        self.assertIn("…shall we accept it, or X?", text)

    def test_worker_prompt(self):
        self._check(prompts.worker_prompt(self.T, self.CARD, [], owner_language="tr"))

    def test_triage_prompt_and_schema(self):
        self._check(prompts.triage_prompt(self.T, self.CARD, [], ["q?"], "s", owner_language="tr"))
        self._check(json.dumps(prompts.triage_schema("tr"), ensure_ascii=False))

    def test_english_owner_gets_no_turkish(self):
        text = prompts.worker_prompt(self.T, self.CARD, [], owner_language="en")
        self.assertIn("in English", text)
        self.assertNotIn("Turkish", text)


class WholeQuestionTest(unittest.TestCase):
    """2. The push drops context in front of the question, never the question's end."""

    def test_507_question_keeps_its_choices(self):
        old = notify.one_line(Q507)
        self.assertTrue(old.endswith("…") and "from the start?" not in old, "the old cut is not replayed")
        line = notify.one_question(Q507)
        self.assertEqual(line, "…" + QUESTION)
        self.assertLessEqual(len(line), 160)

    def test_507_block_push_and_reminder(self):
        why = supervisor._questions_body([Q507])
        for kw in ({}, {"reminder": 2, "reminder_max": 6, "waiting": "1s"}):
            msg = notify.escalation_message(507, TITLE, "blocked", why, max_chars=420, **kw)
            self.assertIn(QUESTION, msg)
            self.assertNotIn("every round…", msg)

    def test_a_short_question_is_untouched(self):
        self.assertEqual(notify.one_question("A or B?"), "A or B?")
        self.assertEqual(notify.one_question("Context here. A or B?"), "Context here. A or B?")

    def test_a_question_that_cannot_fit_is_sent_whole(self):
        q = "this " + "very long option " * 12 + "shall we accept it, or do it again?"
        line = notify.one_question("context: " + q, width=160)
        self.assertEqual(line, "…" + q)
        msg = notify.escalation_message(1, "t", "blocked", "- " + line, max_chars=200)
        self.assertIn(q, msg)

    def test_context_lines_go_before_the_question_line(self):
        why = "A long context line stands here and takes up room. " * 3 + "\nA or B?"
        msg = notify.escalation_message(1, "t", "blocked", why, max_chars=200)
        self.assertIn("A or B?", msg)

    def test_text_that_asks_nothing_is_cut_as_before(self):
        s = "Sentence one is here. Sentence two."
        self.assertEqual(notify.one_question(s), notify.one_line(s))

    def test_an_ordinal_number_does_not_end_the_sentence(self):
        # Some languages write "round 2" as "2. round"; the owner must still get the numbers.
        s = "Not a one-round job: 2. round ran out of its 45 minutes 3 times."
        self.assertEqual(notify.one_line(s), s)


class BlockCriterionTest(unittest.TestCase):
    """3. A settled_by_owner entry naming no criterion falls back to the one the block was about."""

    def setUp(self):
        with db.tx() as conn:
            self.tid = db.add_ticket(conn, title=TITLE, repo="/tmp", card={"goal": "g", "done_criteria": CRITERIA})

    def _block(self, report: dict):
        with db.tx() as conn:
            db.update(conn, self.tid, report=json.dumps(report, ensure_ascii=False))
            supervisor._escalate(conn, db.get(conn, self.tid), supervisor._questions_body([Q507]))
            row = db.get(conn, self.tid)
        time.sleep(0.01)
        return row

    def _note(self, text, source="user"):
        with db.tx() as conn:
            db.add_note(conn, self.tid, text, source)
        time.sleep(0.01)

    def _settle(self, criterion: str):
        out = {"status": "done", "criteria": [
            {"criterion": "feature.txt exists", "status": "met", "evidence": "x"},
            {"criterion": criterion, "status": "settled_by_owner", "evidence": "ordering waived",
             "owner_note": ANSWER}]}
        with db.tx() as conn:
            accepted = supervisor.settle_by_owner(conn, db.get(conn, self.tid), out)
            gap = supervisor.criteria_gap(out, accepted)
            return accepted, gap, json.loads(db.get(conn, self.tid)["card"])["done_criteria"]

    BLOCKED = {"status": "blocked", "blocked_on": [Q507], "criteria": [
        {"criterion": "1. feature.txt exists", "status": "met"},
        {"criterion": "5. PRESCREEN commit precedes the first MANIFEST seed commit", "status": "unmet"}]}

    def test_replay_507(self):
        row = self._block(self.BLOCKED)
        self.assertEqual(row["block_criterion"], 5)
        self._note(ANSWER)
        accepted, gap, criteria = self._settle("PRE-SCREEN committed before the first MANIFEST seed commit, "
                                               "by Claude Opus…")
        self.assertEqual((accepted, gap), ({1}, []))
        self.assertEqual(len(criteria), 5, "a new criterion was added")
        self.assertTrue(criteria[4].startswith("ordering waived: settled by the owner"), criteria[4])
        self.assertIn(ANSWER, criteria[4])

    def test_only_his_notes_settle(self):
        self._block(self.BLOCKED)
        self._note(ANSWER, source="hermes")
        accepted, gap, criteria = self._settle("PRE-SCREEN committed before the first MANIFEST seed commit")
        self.assertEqual((accepted, len(gap)), (set(), 1))
        self.assertEqual(criteria[4], PRESCREEN)

    def test_a_block_over_two_criteria_records_none(self):
        two = {**self.BLOCKED, "criteria": self.BLOCKED["criteria"] + [{"criterion": "3. round 1 is graded",
                                                                          "status": "untested"}]}
        self.assertIsNone(self._block(two)["block_criterion"])
        self._note(ANSWER)
        accepted, gap, _ = self._settle("PRE-SCREEN committed before the first MANIFEST seed commit")
        self.assertEqual((accepted, len(gap)), (set(), 1))

    def test_a_block_that_is_not_the_worker_s_records_none(self):
        self.assertIsNone(self._block({"status": "done", "criteria": self.BLOCKED["criteria"]})["block_criterion"])


class Replay507Test(OwnerCase):
    """3 and 4 end to end: block, `note --criterion` warned off, his plain note settles criterion 5."""

    def test_his_answer_settles_criterion_5(self):
        tid = self.ticket(done_criteria=CRITERIA)
        env = {**self.env, "FAKE_WORKER_MODE": "owner_settles_507", "FAKE_TRIAGE_MODE": "none",
               "FAKE_BLOCKED_ON": json.dumps([Q507], ensure_ascii=False)}
        head = self.run_until(tid, ["[blocked", "[done", "[failed"], env=env)
        self.assertIn("[blocked", head, self.cli("show", str(tid)))
        self.assertEqual(self.ticket_row(tid)["block_criterion"], 5)
        pushed = self.notifications(tid, ("blocked",))
        self.assertTrue(pushed and QUESTION in pushed[-1]["text"], pushed)

        # 4: the answer sent as a criterion is refused with a warning, and nothing is added
        r = self.cli_result("note", str(tid), ANSWER, "--criterion")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("is blocked", r.stderr)
        self.assertIn("plain note", r.stderr)
        self.assertIn("--force", r.stderr)
        row = self.ticket_row(tid)
        self.assertEqual(len(json.loads(row["card"])["done_criteria"]), 5)
        self.assertEqual(json.loads(row["notes"] or "[]"), [])

        self.cli("note", str(tid), ANSWER)
        head = self.run_until(tid, ["[blocked", "[done", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "200")
        self.assertIn("[done", head, show)
        row = self.ticket_row(tid)
        self.assertEqual(row["criteria_bounces"], 0, "his answer was bounced back\n" + show)
        criteria = json.loads(row["card"])["done_criteria"]
        self.assertEqual(len(criteria), 5, criteria)
        self.assertTrue(criteria[4].startswith("ordering waived, no history rewrite: settled by the owner"), criteria)
        self.assertIn("done criterion 5 settled by the owner's note", show)

    def test_force_adds_it_as_a_new_criterion(self):
        tid = self.ticket(done_criteria=CRITERIA)
        env = {**self.env, "FAKE_WORKER_MODE": "owner_settles_507", "FAKE_TRIAGE_MODE": "none"}
        self.assertIn("[blocked", self.run_until(tid, ["[blocked", "[done", "[failed"], env=env))
        out = self.cli("note", str(tid), "a new requirement", "--criterion", "--force")
        self.assertIn("criterion 6 added", out)

    def test_a_ticket_that_is_not_blocked_needs_no_force(self):
        tid = self.ticket()
        self.assertIn("criterion 3 added", self.cli("note", str(tid), "x y z", "--criterion"))

    def cli_result(self, *args):
        import subprocess
        return subprocess.run([sys.executable, "-m", "ustabasi.cli", *args], cwd=ROOT, env=self.env,
                              capture_output=True, text=True)


if __name__ == "__main__":
    unittest.main()
