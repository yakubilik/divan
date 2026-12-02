"""Look for access already on this Mac before asking the owner for it (#576).

26 Oct 2026: #568's worker blocked with "this Mac has no AWS credentials for a manual
deploy" after checking only the default profile, and triage asked the owner to give AWS access
without looking. `~/.aws/config` already had profile `clinic` on account 123456789012, the
account the repo's own docs name; he waited three hours. Credentials stay his: what changes
is the question, a yes/no on the access that was found, or a request that says where the
search went.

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

TICKET = {"id": 568, "title": "shop: CloudFront function for the SPA routes", "round": 1, "repo": "/r",
          "branch": "b", "base_branch": "main", "worktree": "/w"}
#: a #568-like card: the repo names the account, the worker found no credentials
ACCOUNT = "123456789012"
CARD_568 = {"goal": f"Deploy the CloudFront function to the shop distribution in AWS account {ACCOUNT} "
                    "(the account CLAUDE.md names and the CI role deploys to).",
            "done_criteria": ["the function is live on the distribution"], "verify_cmd": "true"}
SUMMARY_568 = ("this Mac has no AWS credentials for a manual deploy: `aws sts get-caller-identity` on the "
               "default profile failed")
#: what reached triage on #568 (no key word in it, so it is not held back from triage)
Q568 = "will you give AWS access for the CloudFront deploy?"

#: the rule that credential questions are always his, word for word as before #576
KEYS_RULE = (
    "=== KEYS, MONEY AND WHO PAYS ARE ALWAYS HIS ===\n"
    "A question about API keys, credentials, tokens or passwords, about spending money, or about which account "
    "or company pays is ALWAYS left in `remaining` for the owner — even when you can find an answer on this "
    "machine. Finding a key is not permission to use it. Never copy a secret from one project into another: "
    "not into a new keychain item, not into a file, not into the worktree. On 7 Oct 2026 a triage found "
    "another project's Anthropic key in that project's env file, copied it into a new keychain item for this "
    "one, and the worker ran a paid eval on it.")

#: the places both prompts send the search, by name
WHERE = ["~/.aws/config", "aws configure list-profiles", "account id", "gh auth status", "wrangler whoami",
         "firebase login:list", "keychain", "op://", "scripts", "reports"]


class TriagePromptTest(unittest.TestCase):
    def prompt(self, lang="tr"):
        return prompts.triage_prompt(TICKET, CARD_568, [], [Q568], SUMMARY_568, owner_language=lang)

    def test_triage_searches_first_then_asks_yes_no_naming_what_it_found(self):
        for lang in ("tr", "en"):
            p = self.prompt(lang)
            # the #568 card and block reach triage as they were
            self.assertIn(ACCOUNT, p)
            self.assertIn(SUMMARY_568, p)
            self.assertIn(f"Q1. {Q568}", p)
            # search first, everywhere
            self.assertIn("=== ACCESS: SEARCH THIS MAC FIRST, THEN ASK ===", p)
            self.assertIn("search the machine first", p)
            for place in WHERE:
                self.assertIn(place, p, place)
            # then the question stays his, in one of two forms
            self.assertIn("keep the question in `remaining` — still theirs, never `resolved` or `decided`", p)
            self.assertIn("Matching access exists: a yes/no permission to use it, naming what you found", p)
            self.assertIn("Not a request to provide access.", p)
            self.assertIn("Nothing matches: a request to provide access that says where you looked", p)

    def test_the_keys_rule_is_kept_word_for_word(self):
        p = self.prompt()
        self.assertIn(KEYS_RULE, p)
        # and the new section comes after it, not in place of it
        self.assertLess(p.index(KEYS_RULE), p.index("=== ACCESS: SEARCH THIS MAC FIRST"))

    def test_the_search_never_reads_a_secret(self):
        p = self.prompt()
        section = p[p.index("=== ACCESS: SEARCH"):p.index("=== THE CARD'S MECHANICAL CHECK")]
        self.assertIn("never reading or printing a secret value", section)
        self.assertIn("never open `~/.aws/credentials`", section)
        self.assertIn("without `-w`", section)
        # the old advice to put a found secret into a new keychain item stays gone
        self.assertNotIn("add-generic-password", p)
        self.assertIn("Never the value.", p)


class WorkerPromptTest(unittest.TestCase):
    def test_worker_checks_before_reporting_no_credentials_and_names_what_it_found(self):
        for lang in ("tr", "en"):
            p = prompts.worker_prompt(TICKET, CARD_568, [], owner_language=lang)
            self.assertIn("7a. " + prompts.WORKER_ACCESS_RULE, p)
            self.assertIn("Never report \"no credentials\" or \"no access\" for a cloud account or service "
                          "before checking this Mac", p)
            for place in WHERE:
                self.assertIn(place, p, place)
            self.assertIn("Access you find is not permission to use it: block and ask for permission to use it, "
                          "naming the profile or login you found and the account it reaches, without its secret", p)
            self.assertIn("Only when nothing matches ask them to provide access", p)
            self.assertIn("Never read or print a secret value: not `~/.aws/credentials`, not a keychain password.", p)


class AccessQuestionRoutingTest(LoopCase):
    def test_568s_question_reaches_triage_with_the_search_first_rule(self):
        """The #568 block, end to end: the question goes to triage, and the prompt triage
        is started with carries the account and the search-first rule."""
        self.assertFalse(supervisor.owner_only(Q568))
        tid = self.ticket(goal=CARD_568["goal"])
        env = {**self.env, "FAKE_WORKER_MODE": "blocked", "FAKE_BLOCKED_ON": json.dumps([Q568]),
               "FAKE_TRIAGE_MODE": "none"}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[blocked", head, self.cli("show", str(tid), "--events", "100"))
        prompt = (self.state / "runs" / f"{tid}-r1-triage.prompt").read_text()
        self.assertIn(f"Q1. {Q568}", prompt)
        self.assertIn(ACCOUNT, prompt)
        self.assertIn("=== ACCESS: SEARCH THIS MAC FIRST, THEN ASK ===", prompt)
        self.assertIn(KEYS_RULE, prompt)
        # triage never settled it: the question still went to the owner
        self.assertEqual(self.escalation_lines(tid)[0], f"- {Q568}")
        self.assertTrue(self.notifications(tid, ("blocked",)), "The owner has to be told")


if __name__ == "__main__":
    unittest.main()
