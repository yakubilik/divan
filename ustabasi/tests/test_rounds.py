"""What happens when the verifier will not pass a ticket: advisory findings, the round
ceiling, and the lead's look before the owner is told.

Same harness as test_loop; the fake `claude` plays the verifier (FAKE_VERIFIER_MODE) and
the lead (FAKE_CEILING_MODE).

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ustabasi import prompts  # noqa: E402


class RoundsTest(LoopCase):
    def cfg_rounds(self, n: int) -> None:
        cfg = json.loads(self.cfg.read_text())
        cfg["max_rounds"] = n
        self.cfg.write_text(json.dumps(cfg))

    def test_missing_tests_alone_do_not_fail_a_ticket(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "advisory_only"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", self.status(tid), show)
        self.assertEqual(self.ticket_row(tid)["round"], 1, show)
        self.assertIn("advisory", show)
        self.assertIn("survives a reboot", show)

    def test_a_defect_fails_the_round_even_beside_a_pass(self):
        """23 Dec 2026: the verifier is the code review, and a bug it lists next to `pass` merged
        with the finding dropped unread."""
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "pass_with_defect"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=60, env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", self.status(tid), show)
        self.assertEqual(self.ticket_row(tid)["round"], 2, show)
        worker = (self.state / "runs" / f"{tid}-r2-worker.prompt").read_text()
        self.assertIn("an empty upload overwrites the saved file", worker)

    def test_a_criterion_not_met_fails_the_round_even_beside_a_pass(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "pass_with_unmet"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=60, env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", self.status(tid), show)
        self.assertEqual(self.ticket_row(tid)["round"], 2, show)
        worker = (self.state / "runs" / f"{tid}-r2-worker.prompt").read_text()
        self.assertIn("no test reads feature.txt", worker)

    def test_out_of_rounds_on_a_red_check_the_lead_cannot_accept_it(self):
        """The last round's check failed and the verdict on file is an earlier round's (here
        none): the lead reads the check, and its accept is a retry, then the owner's."""
        self.cfg_rounds(1)
        tid = self.ticket(verify_cmd="echo 'FAIL: test_upload' && false")
        env = {**self.env, "FAKE_CEILING_MODE": "accept"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=60, env=env)
        show = self.cli("show", str(tid), "--events", "200")
        self.assertIn("[blocked", self.status(tid), show)
        self.assertEqual(self.ticket_row(tid)["round"], 2, show)
        self.assertEqual(show.count("accept refused"), 2, show)
        self.assertNotIn("merged into", show)
        lead = (self.state / "runs" / f"{tid}-r1-triage.prompt").read_text()
        self.assertIn("in the last one its own mechanical check failed", lead)
        self.assertIn("ACCEPT — NOT AVAILABLE THIS TIME: the last mechanical check is red", lead)
        self.assertIn("FAIL: test_upload", lead)
        retry = (self.state / "runs" / f"{tid}-r2-worker.prompt").read_text()
        self.assertIn("Make `echo 'FAIL: test_upload' && false` pass", retry)
        self.assertIn("mechanical check", self.ticket_row(tid)["escalation"])

    def test_a_pass_sent_back_over_a_defect_is_stored_as_a_fail(self):
        # `show`, the panel and the lead out of rounds read the stored verdict
        self.cfg_rounds(1)
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "pass_with_defect", "FAKE_CEILING_MODE": "ask"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=env)
        verdict = json.loads(self.ticket_row(tid)["verdict"])
        self.assertEqual(verdict["verdict"], "fail")
        self.assertEqual(verdict["defects"], ["feature.txt:1 - an empty upload overwrites the saved file"])
        self.assertNotIn("[done", self.status(tid))

    def test_a_diff_past_the_cut_waits_whole_in_a_file_the_verifier_is_pointed_at(self):
        cfg = json.loads(self.cfg.read_text())
        cfg["verifier_diff_chars"] = 40
        self.cfg.write_text(json.dumps(cfg))
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40)
        prompt = (self.state / "runs" / f"{tid}-r1-verifier.prompt").read_text()
        full = self.state / "runs" / f"{tid}-r1-verifier.diff"
        self.assertIn(f"The whole diff is in {full}", prompt)
        self.assertIn("+feature v1", full.read_text())
        self.assertNotIn("+feature v1", prompt.split("=== DIFF", 1)[1].split("diff truncated")[0])

    def test_out_of_rounds_the_lead_accepts_and_it_merges(self):
        self.cfg_rounds(1)
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "fail", "FAKE_CEILING_MODE": "accept"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", self.status(tid), show)
        self.assertIn("merged into main", show)
        self.assertIn("[triage] Lead, after 1 rounds: accept", show)
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [], show)
        self.assertEqual(json.loads(self.ticket_row(tid)["triage"])["decision"], "accept")

    def test_out_of_rounds_the_lead_asks_one_question(self):
        self.cfg_rounds(1)
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "fail", "FAKE_CEILING_MODE": "ask"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=env)
        self.assertIn("[blocked", self.status(tid))
        sent = self.notifications(tid, ("blocked",))
        self.assertEqual(len(sent), 1, sent)
        body = sent[0]["text"].split("\n\nAnswer:")[0]
        self.assertEqual(body.splitlines()[-1], "keep the old chat screen, or bring in the new one?", body)
        self.assertLessEqual(len(body.splitlines()), 4, body)

    def test_the_lead_gets_one_retry_then_must_decide(self):
        self.cfg_rounds(1)
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "fail", "FAKE_CEILING_MODE": "retry"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=60, env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", self.status(tid), show)
        self.assertEqual(self.ticket_row(tid)["round"], 2, show)
        self.assertIn("Scope for this extra round", show)
        self.assertIn("second retry", show)

    def test_a_lead_that_crashes_falls_back_to_the_old_message(self):
        self.cfg_rounds(1)
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "fail", "FAKE_CEILING_MODE": "crash"}
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=env)
        self.assertIn("[blocked", self.status(tid))
        self.assertTrue(self.ticket_row(tid)["escalation"].startswith("1 round did not pass"))

    def test_round_two_is_the_verifier_s_split_not_the_whole_card(self):
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=self.env)
        self.assertEqual(self.ticket_row(tid)["round"], 2)
        r2 = (self.state / "runs" / f"{tid}-r2-worker.prompt").read_text()
        self.assertIn("ALREADY PASSED", r2)
        self.assertIn("✓ feature.txt exists", r2)
        self.assertIn("✗ has a test: untested", r2)
        r1 = (self.state / "runs" / f"{tid}-r1-worker.prompt").read_text()
        self.assertNotIn("=== THIS ROUND", r1)
        show = self.cli("show", str(tid))
        self.assertIn("passed, leave alone: feature.txt exists", show)

    def test_a_hermes_note_is_not_a_user_note(self):
        tid = self.ticket()
        self.cli("note", str(tid), "scope narrowed", "--from", "hermes")
        self.assertIn("[hermes] scope narrowed", self.cli("show", str(tid), "--events", "50"))


class RunEnvTest(unittest.TestCase):
    def test_extra_path_dirs_lead_the_run_s_path_when_they_exist(self):
        import tempfile
        from ustabasi import supervisor
        with tempfile.TemporaryDirectory() as d:
            cfg = {"claude_bin": "claude", "models": {"worker": "opus"}, "model_aliases": {},
                   "claude_common_flags": [], "extra_path": [d, d + "/does-not-exist"]}
            _, env = supervisor._claude_argv(cfg, "worker", {}, {}, {"dir": "/tmp", "name": "a"})
            self.assertTrue(env["PATH"].startswith(d + ":"), env["PATH"])
            self.assertNotIn("does-not-exist", env["PATH"])

    def test_worker_and_triage_runs_get_the_bash_timeouts_from_config(self):
        """Night watch A63 (27 Oct 2026): a Bash call past Claude Code's 120 s default went to
        the background and the worker parked as `waiting` mid-work."""
        from ustabasi import config, supervisor
        cfg = {"claude_bin": "claude", "models": {"worker": "opus", "triage": "opus", "verifier": "sonnet"},
               "model_aliases": {}, "claude_common_flags": [], "triage_agent": "hermes",
               "bash_default_timeout_ms": config.DEFAULTS["bash_default_timeout_ms"],
               "bash_max_timeout_ms": config.DEFAULTS["bash_max_timeout_ms"]}
        self.assertEqual(cfg["bash_default_timeout_ms"], 600000)
        self.assertEqual(cfg["bash_max_timeout_ms"], 1800000)
        for role in ("worker", "triage"):
            _, env = supervisor._claude_argv(cfg, role, {}, {}, {"dir": "/tmp", "name": "a"})
            self.assertEqual(env["BASH_DEFAULT_TIMEOUT_MS"], "600000", role)
            self.assertEqual(env["BASH_MAX_TIMEOUT_MS"], "1800000", role)
        _, env = supervisor._claude_argv(cfg, "verifier", {}, {}, {"dir": "/tmp", "name": "a"})
        self.assertNotIn("BASH_DEFAULT_TIMEOUT_MS", env)

    def test_a_zero_or_empty_bash_timeout_leaves_the_variable_out(self):
        from ustabasi import supervisor
        for off in (0, "", None):
            cfg = {"claude_bin": "claude", "models": {"worker": "opus"}, "model_aliases": {},
                   "claude_common_flags": [], "bash_default_timeout_ms": off, "bash_max_timeout_ms": off}
            _, env = supervisor._claude_argv(cfg, "worker", {}, {}, {"dir": "/tmp", "name": "a"})
            self.assertNotIn("BASH_DEFAULT_TIMEOUT_MS", env, off)
            self.assertNotIn("BASH_MAX_TIMEOUT_MS", env, off)
        cfg["bash_max_timeout_ms"] = 900000
        _, env = supervisor._claude_argv(cfg, "worker", {}, {}, {"dir": "/tmp", "name": "a"})
        self.assertNotIn("BASH_DEFAULT_TIMEOUT_MS", env)
        self.assertEqual(env["BASH_MAX_TIMEOUT_MS"], "900000")

    def test_the_configured_effort_reaches_every_role_and_empty_leaves_the_flag_out(self):
        """6 Dec 2026: with no --effort every ticket ran on Claude Code's default (medium)."""
        from ustabasi import config, supervisor
        cfg = {"claude_bin": "claude", "models": {"worker": "opus", "triage": "opus", "verifier": "sonnet"},
               "model_aliases": {}, "claude_common_flags": [], "triage_agent": "hermes", "effort": "xhigh"}
        for role in ("worker", "triage", "verifier"):
            argv, _ = supervisor._claude_argv(cfg, role, {}, {}, {"dir": "/tmp", "name": "a"})
            self.assertEqual(argv[argv.index("--effort") + 1], "xhigh", role)
        self.assertEqual(config.DEFAULTS["effort"], "")
        for off in ("", None):
            cfg["effort"] = off
            argv, _ = supervisor._claude_argv(cfg, "worker", {}, {}, {"dir": "/tmp", "name": "a"})
            self.assertNotIn("--effort", argv, off)


class VerifierPromptTest(unittest.TestCase):
    def test_round_two_is_held_to_round_one(self):
        t = {"round": 2, "title": "t", "worktree": "/w", "branch": "b", "base_branch": "main"}
        previous = {"findings": [{"criterion": "has a test", "status": "untested", "detail": "none"}],
                    "defects": [], "missing_tests": ["a reboot test"]}
        p = prompts.verifier_prompt(t, {"goal": "g", "done_criteria": ["has a test"]}, [], None, "", "", None, previous)
        self.assertIn("YOUR VERDICT LAST ROUND", p)
        self.assertIn("advisory (missing test): a reboot test", p)
        self.assertNotIn("YOUR VERDICT LAST ROUND", prompts.verifier_prompt(t, {"goal": "g"}, [], None, "", "", None))

    def test_verifier_rejects_an_unnamed_test_expectation_change(self):
        # #411: #394 round 3 rewrote another ticket's regression test to expect main's bug
        t = {"round": 1, "title": "t", "worktree": "/w", "branch": "b", "base_branch": "main"}
        p = prompts.verifier_prompt(t, {"goal": "g", "done_criteria": ["c"]}, [], None, "", "", None)
        self.assertIn("A diff that changes the expected outcome of an existing test", p)
        self.assertIn("an assertion removed or loosened", p)
        self.assertIn("an input changed so the test no longer exercises its case", p)
        self.assertIn("`unmet`", p)
        self.assertIn("unless the card names that test or asks for that change", p)
        self.assertIn("20 Oct 2026", p)

    def test_the_verifier_is_the_code_review_and_runs_on_opus(self):
        """23 Dec 2026: nothing reviewed a ticket's code before it merged; the verifier (sonnet)
        judged only the card's list and was told to leave everything else alone."""
        from ustabasi import config
        self.assertEqual(config.DEFAULTS["models"]["verifier"], "opus")
        t = {"round": 1, "title": "t", "worktree": "/w", "branch": "b", "base_branch": "main"}
        p = prompts.verifier_prompt(t, {"goal": "g", "done_criteria": ["c"]}, [], None, "", "", None)
        self.assertIn("=== CODE REVIEW ===", p)
        self.assertLess(p.index("=== DIFF"), p.index("=== CODE REVIEW ==="))
        self.assertIn("search the repository for the callers", p)
        for area in ("correctness:", "concurrency and lifecycle:", "security:", "data loss:", "the codebase:"):
            self.assertIn(area, p)
        # the bar that keeps it from bouncing work on taste
        self.assertIn("A finding is a defect when you can state the concrete input or sequence that goes wrong", p)
        self.assertIn("neither is taste", p)
        self.assertIn("a problem that was there before, which the diff neither causes nor makes reachable, "
                      "is not a defect", p)
        # the lead out of rounds never waves a real bug through
        ceiling = prompts.ceiling_prompt(t, {"goal": "g", "done_criteria": ["c"]}, [], None, None, 3, False)
        self.assertIn("It is never the answer to a defect that shows a concrete case going wrong", ceiling)
        spent = prompts.ceiling_prompt(t, {"goal": "g", "done_criteria": ["c"]}, [], None, None, 3, True)
        self.assertIn("a real bug still in the code is an ask", spent)
        # a later round may still fail on a real bug the earlier review missed, but not on advice
        previous = {"findings": [{"criterion": "1. c", "status": "met", "detail": "ok"}], "defects": [],
                    "missing_tests": []}
        p2 = prompts.verifier_prompt({**t, "round": 2}, {"goal": "g", "done_criteria": ["c"]}, [], None,
                                     "", "", None, previous)
        self.assertIn("is a concrete case that goes wrong (a bug, a race, a security hole, lost data)", p2)
        self.assertIn("anything weaker goes under `missing_tests`", p2)


if __name__ == "__main__":
    unittest.main()
