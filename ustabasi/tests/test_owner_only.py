"""Keys, money and which account pays never go through triage (#170, night watch A16).

7 Oct 2026: #115 asked for an Anthropic API key, triage found clinic's in clinic's env
file, copied it into a new keychain item for another project, and the worker ran a paid
eval on it. These questions now reach the owner whatever the machine holds.

Same harness as test_triage: the fake `claude` plays worker and triage, so nothing here
costs a token.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase
from ustabasi import prompts, supervisor

#: #115's real question, word for word
Q115 = ("Can you give the assistant a valid Anthropic API key, or should it run on "
        "your Claude subscription by default?")
PLAIN = "which Cloudflare zone should the deploy go to?"

OWNER_ONLY = [
    Q115,
    "which Cloudflare API token should the deploy use?",
    "can you give me an API key for OpenAI?",
    "what is the database password?",
    "which key should the signing step use?",
    "should the beta bill in EUR or USD?",
    "which billing account should this go on?",
    "who pays for the Vercel plan?",
    "which account pays for the eval runs?",
    "is it fine to spend $20 on the eval?",
    "WHERE IS THE PASSWORD?",
]
#: The same questions in another language, owner-only once config `owner_only_words` names
#: that language's stems. German, so this file carries no word of the owner's language.
OTHER_LANGUAGE = ["Welcher Stripe-Schluessel?", "Wie ist das Admin-Passwort?",
                  "Wer bezahlt das?", "An welche Firma geht die Rechnung?"]
OTHER_WORDS = [r"schluessel\w*", r"passwort\w*", r"bezahl\w*", r"rechnung\w*"]
TRIAGEABLE = [
    PLAIN,
    "should the beta default to EUR or USD?",
    "which branch is the release branch?",
    "is the staging bucket called assets-staging?",
    "monkey patch or subclass?",
    "parallel or one after another?",
]


class OwnerOnlyWordsTest(unittest.TestCase):
    def test_key_money_and_payer_questions_are_owner_only(self):
        for q in OWNER_ONLY:
            self.assertTrue(supervisor.owner_only(q), q)

    def test_other_questions_still_go_to_triage(self):
        for q in TRIAGEABLE:
            self.assertFalse(supervisor.owner_only(q), q)

    def test_owner_only_words_add_another_language(self):
        import os
        from pathlib import Path
        cfg = Path(os.environ["USTABASI_CONFIG"])
        before = cfg.read_text() if cfg.exists() else None
        from ustabasi import config
        config.ensure_dirs()   # the bad pattern is logged into the state dir
        try:
            for q in OTHER_LANGUAGE:
                self.assertFalse(supervisor.owner_only(q), q)
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(json.dumps({"owner_only_words": OTHER_WORDS + ["(unclosed"]}))
            for q in OTHER_LANGUAGE:
                self.assertTrue(supervisor.owner_only(q), q)
            for q in TRIAGEABLE:
                self.assertFalse(supervisor.owner_only(q), q)
        finally:
            if before is None:
                cfg.unlink(missing_ok=True)
            else:
                cfg.write_text(before)

    def test_the_triage_prompt_leaves_keys_and_money_to_the_owner(self):
        ticket = {"id": 1, "title": "t", "round": 1, "repo": "/r", "branch": "b", "base_branch": "main",
                  "worktree": "/w"}
        card = {"goal": "g", "done_criteria": ["c"], "verify_cmd": "true"}
        for lang in ("tr", "en"):
            p = prompts.triage_prompt(ticket, card, [], [PLAIN], "s", owner_language=lang)
            self.assertIn("A question about API keys, credentials, tokens or passwords, about spending money, "
                          "or about which account or company pays is ALWAYS left in `remaining` for the owner "
                          "— even when you can find an answer on this machine.", p)
            self.assertIn("Never copy a secret from one project into another", p)
            # the old advice to put a found secret into a new keychain item is gone
            self.assertNotIn("add-generic-password", p)


class OwnerOnlyRoutingTest(LoopCase):
    def blocked(self, questions, mode="all"):
        return {**self.env, "FAKE_WORKER_MODE": "blocked", "FAKE_BLOCKED_ON": json.dumps(questions),
                "FAKE_TRIAGE_MODE": mode}

    def test_115s_question_reaches_the_owner_without_triage(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked([Q115]))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertEqual(self.escalation_lines(tid), [f"- {Q115}"])
        self.assertIn("skipped: keys, money or which account pays", show)
        # no triage session was ever started, so nothing could look for a key
        self.assertFalse((self.state / "runs" / f"{tid}-r1-triage.prompt").exists())
        self.assertNotIn("to triage before the owner", show)
        self.assertIsNone(self.ticket_row(tid)["triage"])
        self.assertTrue(self.notifications(tid, ("blocked",)), "The owner has to be told")

    def test_mixed_questions_triage_only_the_plain_one(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked([Q115, PLAIN]))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        prompt = (self.state / "runs" / f"{tid}-r1-triage.prompt").read_text()
        self.assertIn(f"Q1. {PLAIN}", prompt)
        self.assertNotIn("Anthropic API key", prompt)
        self.assertIn("1 question(s) to triage before the owner; 1 held back for him", show)
        lines = self.escalation_lines(tid)
        self.assertEqual(lines[0], f"- {Q115}")
        self.assertTrue(lines[1].startswith("Triage solved:"), lines)
        tr = json.loads(self.ticket_row(tid)["triage"])
        self.assertEqual([r["question"] for r in tr["resolved"]], [PLAIN])
        self.assertEqual([r["question"] for r in tr["remaining"]], [Q115])

    def test_an_answer_triage_gives_about_a_key_anyway_is_dropped(self):
        """A ticket queued for triage before this guard still had every question in its
        prompt; whatever triage did with the key question, the owner gets it."""
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"],
                              env=self.blocked([Q115, PLAIN], mode="overreach"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertIn("1 answer(s) about keys or money dropped", show)
        self.assertEqual(self.escalation_lines(tid)[0], f"- {Q115}")
        tr = json.loads(self.ticket_row(tid)["triage"])
        self.assertEqual([r["question"] for r in tr["resolved"]], [PLAIN])
        # the note the worker resumes with carries only the plain answer
        self.assertNotIn("Anthropic API key", self.ticket_row(tid)["notes"] or "")

    def test_a_plain_question_still_goes_through_triage(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked([PLAIN]))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertIn("unblocked the ticket without waking the owner", show)


if __name__ == "__main__":
    unittest.main()
