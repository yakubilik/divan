"""Triage's third outcome, and each question reaching the owner once (#187).

On 2026-10-09 #182 waited two hours on whether it could open a Chrome window to check its
page and #176 four hours on a build cache: working choices nobody but the worker cares
about, sent to a phone. And #176, #182 and #161 asked every question twice — once in
triage's words and once in the worker's, tagged "triage came back without an answer".

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
import test_triage
from test_triage import TWO_QUESTIONS
from ustabasi import prompts, supervisor


class TriagePromptTest(unittest.TestCase):
    def prompt(self):
        ticket = {"round": 1, "title": "t", "repo": "/r", "branch": "b", "base_branch": "main", "worktree": "/w"}
        card = {"goal": "g", "done": ["d"], "verify_cmd": "true"}
        return prompts.triage_prompt(ticket, card, [], TWO_QUESTIONS, "s")

    def test_three_outcomes_and_what_is_decidable(self):
        p = self.prompt()
        self.assertIn("exactly one of three things", p)
        for outcome in ("1. ANSWER IT.", "2. DECIDE IT.", "3. DECLARE IT THEIRS."):
            self.assertIn(outcome, p)
        self.assertIn("=== WHAT YOU MAY DECIDE ===", p)
        self.assertIn("visible browser window", p)
        self.assertIn("does NOT forbid a short visible browser window opened to verify work", p)
        self.assertIn("proceed without deleting", p)
        self.assertIn("Retrying a build", p)

    def test_keys_money_and_who_pays_still_his(self):
        p = self.prompt()
        self.assertIn("=== KEYS, MONEY AND WHO PAYS ARE ALWAYS HIS ===", p)
        self.assertIn("ALWAYS left in `remaining` for the owner", p)
        self.assertIn("Never copy a secret from one project into another", p)
        self.assertIn("=== ALWAYS HIS, NEVER DECIDED ===", p)
        for item in ("Keys, credentials", "Spending money, and which account or company pays",
                     "A login only they can perform", "Deleting anything outside the ticket's own worktree",
                     "Product and preference choices"):
            self.assertIn(item, p)

    def test_schema_has_a_decided_list(self):
        schema = prompts.triage_schema("tr")
        self.assertIn("decided", schema["required"])
        item = schema["properties"]["decided"]["items"]
        self.assertEqual(set(item["required"]), {"q", "question", "decision", "reason"})


class UnansweredTest(unittest.TestCase):
    def test_a_reworded_item_accounts_for_its_question(self):
        out = supervisor._unanswered(TWO_QUESTIONS, [{"question": TWO_QUESTIONS[0]},
                                                     {"question": "EUR mu USD mi?"}])
        self.assertEqual(out, [])

    def test_a_numbered_item_accounts_for_its_question(self):
        out = supervisor._unanswered(TWO_QUESTIONS, [{"q": 2, "question": "EUR mu USD mi?"}], TWO_QUESTIONS)
        self.assertEqual([u["question"] for u in out], [TWO_QUESTIONS[0]])

    def test_a_question_nothing_is_about_is_still_unanswered(self):
        out = supervisor._unanswered(TWO_QUESTIONS, [{"question": TWO_QUESTIONS[0]}])
        self.assertEqual([u["question"] for u in out], [TWO_QUESTIONS[1]])

    def test_a_question_triage_never_saw_does_not_absorb_a_rewording(self):
        out = supervisor._unanswered(["which card pays?"], [{"question": "EUR mu USD mi?"}], [], reworded=False)
        self.assertEqual([u["question"] for u in out], ["which card pays?"])


class TriageDecideLoopTest(test_triage.TriageTest):
    def test_a_decision_requeues_the_worker_with_a_triage_note(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked_env(FAKE_TRIAGE_MODE="decide"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertNotIn("[blocked", head)
        self.assertIn("unblocked the ticket without waking the owner", show)
        self.assertIn("0 resolved, 2 decided, 0 left for the owner", show)
        self.assertIn("[triage] Triage decided what you were blocked on", show)
        self.assertNotIn("ESCALATION", show)
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [])
        # the decision and its reason reach the worker that resumes
        prompts_ = [p.read_text() for p in (self.state / "runs").glob(f"{tid}-r*-worker.prompt")]
        note = [p for p in prompts_ if "Triage decided what you were blocked on" in p]
        self.assertTrue(note, "the decision has to reach the worker's prompt")
        self.assertIn("decided: open the page in a visible browser window, check it, close it", note[0])
        self.assertIn("why: a short window inside the ticket's own work", note[0])
        self.assertIn(TWO_QUESTIONS[0], note[0])

    def test_a_reworded_remaining_question_is_escalated_once(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked_env(FAKE_TRIAGE_MODE="reword"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        lines = self.escalation_lines(tid)
        asks = [l for l in lines if l.startswith("- ")]
        self.assertEqual(asks, ["- which one should question 1 be?"], "\n".join(lines))
        self.assertNotIn(TWO_QUESTIONS[1], "\n".join(lines))
        self.assertNotIn("came back without an answer", show)
        self.assertIn("1 resolved, 0 decided, 1 left for the owner", show)
        blocked = self.notifications(tid, ("blocked",))
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0]["text"].count("should question"), 1)
        self.assertNotIn(TWO_QUESTIONS[1], blocked[0]["text"])

    def test_two_reworded_questions_are_two_lines_not_four(self):
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked_env(FAKE_TRIAGE_MODE="reword_all"))
        asks = [l for l in self.escalation_lines(tid) if l.startswith("- ")]
        self.assertEqual(asks, ["- which one should question 1 be?", "- which one should question 2 be?"])

    def test_a_question_triage_returned_nothing_for_is_escalated_once(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"],
                              env=self.blocked_env(FAKE_TRIAGE_MODE="decide_half"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        lines = self.escalation_lines(tid)
        asks = [l for l in lines if l.startswith("- ")]
        self.assertEqual(asks, [f"- {TWO_QUESTIONS[1]}"], "\n".join(lines))
        self.assertIn("came back without an answer for this one", show)
        self.assertIn("Triage solved:", "\n".join(lines))
        # the half triage decided still travels to the worker for when the owner answers
        self.assertIn("[triage] Triage decided some of what you were blocked on", show)


# the inherited TriageTest cases already run from test_triage
for _name in [n for n in dir(test_triage.TriageTest) if n.startswith("test_")]:
    if _name not in TriageDecideLoopTest.__dict__:
        setattr(TriageDecideLoopTest, _name, None)


if __name__ == "__main__":
    unittest.main()
