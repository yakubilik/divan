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
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_added_criterion import OwnerCase  # noqa: E402

from ustabasi import config, db, notify, prompts, supervisor  # noqa: E402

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

#: Triage's question on #276 (23 Dec 2026), translated into English. The record kept only the
#: part after the semicolon, and the panel's question window showed that with nothing to say
#: what it was about: the closed lid and the app closing at the first tap were cut off.
Q276 = ("The Mac's lid is closed and it has nowhere to play sound, so the phone app closes at the "
        "first tap in the test; will you leave the lid open until the tests end, plug in headphones "
        "or a speaker, or shall we install a virtual sound output?")
#: …and the part the phone gets, which is all the record used to hold.
Q276_PHONE = ("…will you leave the lid open until the tests end, plug in headphones or a speaker, or "
              "shall we install a virtual sound output?")
#: A long question with context in front of it that names money, so it skips triage (#115).
PAY = ("The site has 340 pages and the scanner's free plan stops after the first 100 of them, so most "
       "of the site would go unscanned; shall we pay for one month of the paid plan, or scan only the "
       "first 100 pages?")
TITLE_276 = "Phone app: tests on the simulator"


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


class WholeRecordTest(unittest.TestCase):
    """The record keeps every question whole, from every path a question reaches it by (#276).

    The board, the panel's question window, the ticket pages and the chat a question is handed
    to all read `tickets.escalation` as it is; only the push shortens it, on its way out."""

    def setUp(self):
        with db.tx() as conn:
            self.tid = db.add_ticket(conn, title=TITLE_276, repo="/tmp", card={"goal": "g", "done_criteria": ["a"]})

    def _blocked(self, questions: list[str], **cols):
        """The ticket the way a blocked worker's report leaves it, before triage looks."""
        cols = {"status": "running", "stage": "worker", "round": 1, "escalation": None, "triage": None,
                "triage_round": 0, "triage_runs": 0, "triage_kind": None,
                "report": json.dumps({"status": "blocked", "blocked_on": questions}, ensure_ascii=False), **cols}
        with db.tx() as conn:
            db.update(conn, self.tid, **cols)
            return db.get(conn, self.tid)

    def _record(self) -> str:
        with db.tx() as conn:
            return db.get(conn, self.tid)["escalation"]

    def test_triage_s_remaining_question_reaches_the_record_whole(self):
        self._blocked([Q276], status="queued", stage="triage", triage_kind="blocked", triage_round=1, triage_runs=1)
        with db.tx() as conn:
            supervisor._finish_triage(conn, db.get(conn, self.tid), {
                "resolved": [], "decided": [],
                "remaining": [{"q": 1, "question": Q276, "reason": "only he can open the lid"}]})
        self.assertEqual(self._record(), f"- {Q276}")

    def test_the_worker_s_own_question_reaches_the_record_whole_on_every_path(self):
        cfg = config.load()
        paths = {
            # triage already ran this round and may not run again
            "already triaged": lambda conn: supervisor._to_triage(
                conn, self._blocked([Q276], triage_round=1, triage_runs=supervisor.TRIAGE_RUNS_PER_ROUND),
                cfg, [Q276]),
            # keys, money or which account pays: straight to the owner
            "owner only": lambda conn: supervisor._to_triage(conn, self._blocked([PAY]), cfg, [PAY]),
            # triage cannot run on this machine
            "triage unavailable": lambda conn: supervisor._to_triage(conn, self._blocked([Q276]), cfg, [Q276]),
            # triage ran and gave nothing usable
            "triage failed": lambda conn: supervisor._triage_failed(
                conn, self._blocked([Q276], status="queued", stage="triage", triage_kind="blocked"),
                "triage exited 1 without a result"),
        }
        for name, escalate in paths.items():
            with self.subTest(name), mock.patch.object(supervisor, "triage_blocker",
                                                       return_value="no Claude account available"):
                with db.tx() as conn:
                    escalate(conn)
                self.assertEqual(self._record(), f"- {PAY if name == 'owner only' else Q276}")

    def test_several_questions_stay_one_line_each(self):
        wrapped = Q276.replace(" so the phone app", "\nso the phone app")
        self._blocked([wrapped, Q507])
        with db.tx() as conn:
            supervisor._triage_failed(conn, db.get(conn, self.tid), "triage answered nothing")
        self.assertEqual(self._record().splitlines(), [f"- {Q276}", f"- {Q507}"])


class PhoneShapeTest(unittest.TestCase):
    """The push and its reminders keep the short form they had before the record kept it whole.

    The expected messages are what origin/main's `escalation_message` sent for the record it
    stored then (`- …` and the question alone); the record now holds the whole question and the
    message is the same, byte for byte."""

    ANSWER_507 = '\n\nAnswer: ustabasi note 507 "..."\nDetail: ustabasi show 507'
    ANSWER_276 = '\n\nAnswer: ustabasi note 276 "..."\nDetail: ustabasi show 276'
    SENT = {
        (507, False): f"#507 ⛔ {TITLE} — BLOCKED\n- …{QUESTION}{ANSWER_507}",
        (507, True): f"#507 ⛔ {TITLE} — BLOCKED · reminder 2/6 · 3h unanswered\n- …{QUESTION}{ANSWER_507}",
        (276, False): f"#276 ⛔ {TITLE_276} — BLOCKED\n- {Q276_PHONE}{ANSWER_276}",
        (276, True): f"#276 ⛔ {TITLE_276} — BLOCKED · reminder 2/6 · 3h unanswered\n- {Q276_PHONE}{ANSWER_276}",
    }

    def test_the_push_and_its_reminder_are_unchanged(self):
        for tid, question, title in ((507, Q507, TITLE), (276, Q276, TITLE_276)):
            record = supervisor._questions_body([question])
            self.assertEqual(record, f"- {question}", "the record holds the whole question")
            for reminder in (False, True):
                kw = {"reminder": 2, "reminder_max": 6, "waiting": "3h"} if reminder else {}
                with self.subTest(ticket=tid, reminder=reminder):
                    self.assertEqual(notify.escalation_message(tid, title, "blocked", record, max_chars=420, **kw),
                                     self.SENT[(tid, reminder)])

    def test_the_ticket_s_own_push_and_reminder_carry_the_short_form(self):
        with db.tx() as conn:
            tid = db.add_ticket(conn, title=TITLE_276, repo="/tmp", card={"goal": "g", "done_criteria": ["a"]})
            supervisor._escalate(conn, db.get(conn, tid), supervisor._questions_body([Q276]))
        # the first reminder due at once, whatever path the push took and whatever the hour
        cfg = {**config.load(), "reminder_first_minutes": 0, "chat_first_minutes": 0}
        with db.tx() as conn, mock.patch.object(supervisor, "in_quiet_hours", return_value=False):
            supervisor._check_reminders(conn, cfg)
            sent = {r["kind"]: r["text"] for r in conn.execute(
                "SELECT kind, text FROM notifications WHERE ticket_id=? ORDER BY id", (tid,))}
        self.assertEqual(set(sent), {"blocked", "reminder"}, sent)
        for kind, text in sent.items():
            with self.subTest(kind):
                self.assertIn(f"\n- {Q276_PHONE}\n", text)
                self.assertNotIn("lid is closed", text)

    #: What origin/main's last call quoted for each record; a merge that never reached main is
    #: the record that asks nothing and runs past 160 characters on its first line.
    MERGE_BRANCH = "ustabasi/287-biletin-sorusu-panelde-ve-telefonda-bast"
    LAST_CALL = {
        "question": f"- {Q276_PHONE}",
        "merge": (f"The work is finished and the verifier passed it — 3 commit(s) on {MERGE_BRANCH} — but "
                  "it never reached main: merge failed (aborted, main untouched): conflicts in AGENTS.md.…"),
    }

    def test_the_last_call_quotes_the_record_as_it_did(self):
        with db.tx() as conn:
            tids = {}
            for name in self.LAST_CALL:
                tid = db.add_ticket(conn, title=TITLE_276, repo="/tmp", card={"goal": "g", "done_criteria": ["a"]})
                db.update(conn, tid, branch=self.MERGE_BRANCH, base_branch="main")
                t = db.get(conn, tid)
                with mock.patch.object(supervisor, "remote_base", return_value=None):
                    record = (supervisor._questions_body([Q276]) if name == "question" else
                              supervisor._merge_escalation(t, "merge failed (aborted, main untouched): "
                                                              "conflicts in AGENTS.md", 3))
                supervisor._escalate(conn, t, record)
                tids[name] = tid
        cfg = {**config.load(), "reminder_max_age_hours": 1}
        with db.tx() as conn, mock.patch.object(db, "now", return_value=time.time() + 7200):
            supervisor._check_last_call(conn, cfg)
        with db.tx() as conn:
            for name, tid in tids.items():
                texts = [r["text"] for r in conn.execute(
                    "SELECT text FROM notifications WHERE ticket_id=? AND kind='last_call'", (tid,))]
                with self.subTest(name):
                    self.assertEqual(len(texts), 1, texts)
                    self.assertEqual(texts[0].split("\n")[1], self.LAST_CALL[name])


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
