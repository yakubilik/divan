"""The stage between a blocked worker and the owner.

Same harness as test_loop: the fake `claude` in tests/fakebin plays the triage session
too (FAKE_TRIAGE_MODE), so none of this costs a token.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase

SECRET = "cfpat-" + "9f3Ka82ZmQ1xYtVbN0pLr7sD4eH6"  # fake, split so the repo scan reads no key
# no key, money or payer words: those skip triage altogether (#170, test_owner_only)
TWO_QUESTIONS = ["which Cloudflare zone should the deploy go to?",
                 "should the beta default to EUR or USD?"]


class TriageTest(LoopCase):
    def blocked_env(self, **extra):
        return {**self.env, "FAKE_WORKER_MODE": "blocked",
                "FAKE_BLOCKED_ON": json.dumps(TWO_QUESTIONS), "FAKE_SECRET": SECRET, **extra}

    # ------------------------------------------------ everything answered

    def test_all_questions_answered_requeues_the_worker_silently(self):
        tid = self.ticket()
        env = self.blocked_env(FAKE_TRIAGE_MODE="all")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)

        # triage ran, and show says what it settled
        self.assertIn("Triage (round 1): 2 settled, 0 left for you", show)
        for q in TWO_QUESTIONS:
            self.assertIn(q, show)
        self.assertIn("unblocked the ticket without waking the owner", show)

        # the answers reached the next worker as a note, exactly as `ustabasi note` writes one
        self.assertIn("[triage] Triage answered what you were blocked on", show)
        prompts = list((self.state / "runs").glob(f"{tid}-r*-worker.prompt"))
        self.assertTrue(any("Triage answered what you were blocked on" in p.read_text() for p in prompts),
                        "the note has to reach the worker's prompt")

        # and the owner was never told: no escalation, no blocked/failed event, and — the
        # proof #7 left behind — not one attempt to reach him about a block either
        self.assertNotIn("ESCALATION", show)
        self.assertNotIn("(unspecified)", show)
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [],
                         "triage unblocked it, so nothing about a block may have been sent")
        with open(self.state / "supervisor.log") as f:
            log = f.read()
        self.assertNotIn("blocked:", log)

    def test_ls_shows_that_triage_ran(self):
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked_env(FAKE_TRIAGE_MODE="all"))
        ls = self.cli("ls", "--all")
        self.assertRegex(ls, r"triage 2✓/0\?")

    # ------------------------------------------------ something left over

    def test_remaining_question_escalates_only_what_is_left(self):
        tid = self.ticket()
        env = self.blocked_env(FAKE_TRIAGE_MODE="partial")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)

        lines = self.escalation_lines(tid)
        esc = "\n".join(lines)
        # one line per open question, plus the single line saying what triage already did
        self.assertEqual(lines[0], f"- {TWO_QUESTIONS[1]}")
        self.assertEqual(len(lines), 2, f"escalation should be 2 lines, got:\n{esc}")
        self.assertTrue(lines[1].startswith("Triage solved:"), esc)
        self.assertIn(TWO_QUESTIONS[0][:30], lines[1], "he should be told which one not to redo")
        # the question triage settled is NOT asked again
        self.assertNotIn(f"- {TWO_QUESTIONS[0]}", esc)
        # and no worker essay pasted in (ticket #7's rule: the summary stays in the report column)
        self.assertNotIn("Wired the deploy", esc)
        self.assertIn("Wired the deploy", show, "the summary still lives in the report column")
        self.assertIn("Triage (round 1): 1 settled, 1 left for you", show)

    def test_a_question_triage_forgot_still_reaches_the_owner(self):
        """A session that answers one question and never mentions the other must not let it
        disappear: an unaccounted-for question is one only a person can settle."""
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"],
                              env=self.blocked_env(FAKE_TRIAGE_MODE="half"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertEqual(self.escalation_lines(tid)[0], f"- {TWO_QUESTIONS[1]}")
        self.assertIn("came back without an answer for this one", show)

    def test_a_partial_triage_still_hands_its_answers_to_the_worker(self):
        """The owner settles the rest; the session that resumes should not redo triage's half."""
        tid = self.ticket()
        self.run_until(tid, ["[blocked"], env=self.blocked_env(FAKE_TRIAGE_MODE="partial"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[triage] Triage answered some of what you were blocked on", show)
        self.cli("note", str(tid), "EUR")
        self.run_until(tid, ["[done", "[failed"], env=self.blocked_env(FAKE_TRIAGE_MODE="partial"))
        prompts = list((self.state / "runs").glob(f"{tid}-r*-worker.prompt"))
        self.assertTrue(any("Triage answered some of what" in p.read_text() for p in prompts))

    # ------------------------------------------------ secrets

    def test_a_secret_never_reaches_notes_events_or_escalation(self):
        """The fake triage tries to put the token in its own answer; nothing may carry it out."""
        # no merge right: a merged ticket's worktree is removed on the spot (test_autoclean),
        # and the last thing this case reads is the file triage left in it
        self._cfg(default_allowed=[])
        tid = self.ticket()
        env = self.blocked_env(FAKE_TRIAGE_MODE="leak")
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)

        everywhere = self.notes_events_escalation(tid)
        self.assertNotIn(SECRET, everywhere)
        self.assertIn("«redacted»", everywhere, "the leak attempt should be visible as a redaction")

        # straight from the database: notes, events, escalation and the stored triage report
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        for col in ("notes", "escalation", "triage", "report"):
            self.assertNotIn(SECRET, str(row[col] or ""), f"secret leaked into tickets.{col}")
        evs = "\n".join(r["msg"] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=?", (tid,)))
        self.assertNotIn(SECRET, evs, "secret leaked into an event")
        conn.close()

        # and out of every message that was ever sent, or tried: a notification is the one
        # copy of this text that leaves the Mac
        for n in self.notifications(tid):
            self.assertNotIn(SECRET, n["text"], f"secret leaked into a {n['kind']} notification")

        # every worker prompt is built from those notes, so the next session cannot see it either
        for p in (self.state / "runs").glob(f"{tid}-r*-worker.prompt"):
            self.assertNotIn(SECRET, p.read_text())

        # the value itself is where triage put it, in the worktree, where the worker can read it
        wt = Path([l for l in self.cli("show", str(tid)).splitlines() if l.startswith("worktree")][0].split()[1])
        self.assertIn(SECRET, (wt / ".env.ustabasi").read_text())
        # and it stays out of the ticket's diff: triage excluded it, so git does not see it
        porcelain = subprocess.run(["git", "-C", str(wt), "status", "--porcelain"],
                                   capture_output=True, text=True).stdout
        self.assertNotIn(".env.ustabasi", porcelain)

    def test_a_leaking_triage_with_a_question_left_leaks_into_no_escalation(self):
        """The case above resolves everything, so there is no escalation and no message to
        The owner — the two surfaces that actually leave the Mac are asserted against nothing.
        Here triage leaks the token into the one question it hands back, so the value rides
        the escalation column and the blocked notification unless redaction stops it."""
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"],
                              env=self.blocked_env(FAKE_TRIAGE_MODE="leak_partial"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)

        # the surfaces exist and carry the open question — without this the asserts below
        # would pass on an empty string, which is the hole the first version of this had
        lines = self.escalation_lines(tid)
        self.assertTrue(lines, "triage left a question, so the owner has to have been told")
        self.assertIn(TWO_QUESTIONS[1][:30], lines[0])
        blocked = self.notifications(tid, ("blocked",))
        self.assertTrue(blocked, "a remaining question means a blocked notification went out")

        escalation = self.ticket_row(tid)["escalation"] or ""
        self.assertNotIn(SECRET, escalation, "secret leaked into the escalation column")
        self.assertIn("«redacted»", escalation, "the leak should be visible as a redaction")
        for n in self.notifications(tid):
            self.assertNotIn(SECRET, n["text"], f"secret leaked into a {n['kind']} notification")
        self.assertIn("«redacted»", blocked[0]["text"])

        # and the rest of the surfaces, as in the resolve-everything case
        for col in ("notes", "escalation", "triage", "report"):
            self.assertNotIn(SECRET, str(self.ticket_row(tid)[col] or ""), f"leaked into tickets.{col}")
        self.assertNotIn(SECRET, self.notes_events_escalation(tid))

    # ------------------------------------------------ once per round

    def test_triage_runs_at_most_once_per_round(self):
        """Triage answers nothing useful, the owner answers, the worker blocks again in the same
        round: the second block goes straight to him instead of round-tripping triage again."""
        tid = self.ticket()
        env = self.blocked_env(FAKE_WORKER_MODE="blocked_always", FAKE_TRIAGE_MODE="partial")
        self.run_until(tid, ["[blocked"], env=env)
        first = self.cli("show", str(tid), "--events", "100")
        self.assertEqual(first.count("question(s) to triage before the owner"), 1)

        # `ustabasi note` re-queues the worker in the same round; it blocks again
        self.cli("note", str(tid), "EUR, and use the beta account")
        head = self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertIn("r1]", head, "still the same round")
        self.assertEqual(show.count("question(s) to triage before the owner"), 1,
                         "triage must not run a second time in the same round")
        self.assertIn("already ran in round 1; escalating", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS],
                         "the worker's own questions, unchanged")

    # ------------------------------------------------ fallbacks

    def test_crashed_triage_escalates_the_original_questions(self):
        tid = self.ticket()
        env = self.blocked_env(FAKE_TRIAGE_MODE="crash")
        head = self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertIn("fell back to escalation", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS])

    def test_triage_that_answers_nothing_escalates_the_original_questions(self):
        tid = self.ticket()
        env = self.blocked_env(FAKE_TRIAGE_MODE="none")
        head = self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertIn("triage answered nothing", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS])

    def test_a_stuck_triage_is_killed_and_escalates(self):
        tid = self.ticket()
        env = self.blocked_env(FAKE_TRIAGE_MODE="hang")
        self.run_until(tid, ["triage"], env=env)   # status line carries the stage
        self.cli("tick", env=env)
        time.sleep(1.2)
        self.cli("tick", env=env)                  # stale_minutes=0 -> killed on the next pass
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", self.status(tid), show)
        self.assertIn("fell back to escalation", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS])

    def test_a_block_with_no_account_left_goes_straight_to_the_owner(self):
        """Triage is a session of its own, and with every account limited there is none to
        give it. A blocked ticket must not sit behind the queue pause waiting for one."""
        tid = self.ticket()
        env = self.blocked_env()
        self.cli("tick", env=env)                  # the worker runs and reports blocked
        self.wait_for_run_to_end(tid, "worker")
        self.limit_account("a")                    # the only account this config has
        self.cli("tick", env=env)                  # reaping it finds nothing to triage with
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", self.status(tid), show)
        self.assertIn("no Claude account available", show)
        self.assertNotIn("question(s) to triage", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS])

    def test_a_queue_pause_does_not_park_a_ticket_waiting_for_triage(self):
        """The pause is the same "no account for triage" case found one step earlier. A ticket
        that reached stage=triage just before it must not sit on a block nobody has been told
        about until the usage window reopens."""
        tid = self.ticket()
        env = self.blocked_env(FAKE_TRIAGE_MODE="all")
        self.cli("tick", env=env)                  # the worker runs and reports blocked
        self.wait_for_run_to_end(tid, "worker")
        self.pause_queue()
        self.cli("tick", env=env)                  # reaps the worker into triage, then finds the pause
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", self.status(tid), show)
        self.assertIn("queue paused", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS])
        self.assertEqual(list((self.state / "runs").glob(f"{tid}-*/r*-triage-*")), [],
                         "no triage session could have started with the queue paused")

    def test_without_the_hermes_agent_a_block_goes_straight_to_the_owner(self):
        (self.acct / "agents" / "hermes.md").unlink()
        tid = self.ticket()
        env = self.blocked_env()
        head = self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertIn("hermes agent not installed", show)
        self.assertNotIn("question(s) to triage", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS])

    def test_triage_runs_on_the_next_account_that_has_the_agent(self):
        """7-12 Nov 2026: main was re-added as a new account without hermes.md; ten blocks
        went straight to the phone although work and spare both carried the agent."""
        b = self.tmp / "acct-b"
        self.install_hermes(b)
        (self.acct / "agents" / "hermes.md").unlink()
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.acct)}, {"name": "b", "dir": str(b)}])
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked_env(FAKE_TRIAGE_MODE="all"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertIn("question(s) to triage", show)
        self.assertNotIn("not installed", show)
        self.assertEqual(self.last_run_cmd(tid, "triage")["env"]["CLAUDE_CONFIG_DIR"], str(b))
        self.assertEqual(self.escalation_lines(tid), [])

    # ------------------------------------------------ a card whose check cannot run

    BROKEN_CHECK = "npm test"          # this repository has no package.json
    GOOD_CHECK = "test -f feature.txt"

    def fix_env(self, mode: str, **extra):
        return self.blocked_env(FAKE_TRIAGE_MODE=mode, FAKE_TRIAGE_FIX=self.GOOD_CHECK, **extra)

    def test_triage_corrects_a_check_the_repo_cannot_run_and_the_owner_is_never_told(self):
        """#94: the card said `npm test` in a repository with no package.json, so the
        mechanical check failed whatever the worker did. The worker cannot change the card
        and triage could not either, so a typo reached his phone — and the block was what
        made the card editable at all."""
        tid = self.ticket(verify_cmd=self.BROKEN_CHECK)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.fix_env("fix_check"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)

        # the card carries the working command now, and nothing else about it moved
        card = json.loads(self.ticket_row(tid)["card"])
        self.assertEqual(card["verify_cmd"], self.GOOD_CHECK)
        self.assertEqual(card["goal"], "add feature.txt")
        self.assertEqual(card["done_criteria"], ["feature.txt exists", "has a test"])

        # it is on the record as an edit, with the old command and the reason
        self.assertIn("triage fixed verify_cmd", show)
        self.assertIn(self.BROKEN_CHECK, show)
        self.assertIn("no package.json", show)
        self.assertIn("fixed the card's check without waking the owner", show)
        self.assertIn(f"✎ The card's mechanical check was `{self.BROKEN_CHECK}`", show)

        # and he was not told: no escalation and no attempt to reach him
        self.assertEqual(self.escalation_lines(tid), [])
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [])

    def test_the_worker_is_told_its_card_changed_under_it(self):
        tid = self.ticket(verify_cmd=self.BROKEN_CHECK)
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.fix_env("fix_check"))
        self.assertIn("[triage] Triage: The card's mechanical check",
                      self.cli("show", str(tid), "--events", "100"))
        prompts = list((self.state / "runs").glob(f"{tid}-r*-worker.prompt"))
        self.assertTrue(any(self.GOOD_CHECK in p.read_text() and "could not run here" in p.read_text()
                            for p in prompts),
                        "the worker that resumes has to read that the check changed")

    def test_a_fix_and_the_answers_travel_in_one_note(self):
        tid = self.ticket(verify_cmd=self.BROKEN_CHECK)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.fix_env("fix_and_answer"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertEqual(json.loads(self.ticket_row(tid)["card"])["verify_cmd"], self.GOOD_CHECK)
        self.assertIn("Triage answered what you were blocked on", show)
        self.assertIn("triage fixed verify_cmd", show)
        # one note, carrying both halves — `show` trims it, the worker's prompt does not
        prompts = [p.read_text() for p in (self.state / "runs").glob(f"{tid}-r*-worker.prompt")]
        self.assertTrue(any("Triage answered what you were blocked on" in p
                            and "The card's mechanical check" in p for p in prompts), prompts)
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [])

    def test_a_rewrite_with_no_reason_leaves_the_card_alone(self):
        """The guard against this becoming a session quietly rewriting the brief: no reason,
        no change — and then there is nothing it settled, so the questions go to the owner."""
        tid = self.ticket(verify_cmd=self.BROKEN_CHECK)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.fix_env("fix_no_reason"))
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertEqual(json.loads(self.ticket_row(tid)["card"])["verify_cmd"], self.BROKEN_CHECK)
        self.assertIn("proposed a verify_cmd with no reason; card left alone", show)
        self.assertEqual(self.escalation_lines(tid), [f"- {q}" for q in TWO_QUESTIONS])

    def test_an_empty_fix_is_refused_and_the_card_keeps_its_check(self):
        """A31 (#202 on 13 Oct, #289 on 16 Oct 2026): triage emptied verify_cmd, the next
        checks exited 126 and a round was lost before it put the command back."""
        for blank in ("", "   ", "''"):
            with self.subTest(blank=blank):
                tid = self.ticket(verify_cmd=self.BROKEN_CHECK)
                env = self.blocked_env(FAKE_TRIAGE_MODE="fix_check", FAKE_TRIAGE_FIX=blank)
                head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
                show = self.cli("show", str(tid), "--events", "100")
                self.assertEqual(json.loads(self.ticket_row(tid)["card"])["verify_cmd"], self.BROKEN_CHECK)
                self.assertIn("refused triage's verify_cmd fix", show)
                self.assertNotIn("triage fixed verify_cmd", show)
                # nothing was settled, so the questions still go to the owner
                self.assertIn("[blocked", head, show)

    # ------------------------------------------------ what does NOT go through triage

    def test_a_crashing_worker_never_goes_through_triage(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "crash"}
        for _ in range(4):
            self.cli("tick", env=env)
            time.sleep(0.5)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[failed", self.status(tid), show)
        self.assertNotIn("triage", show.split("\nEvents:")[1], "a crash is not a question")
        self.assertNotIn("Triage (round", show)

    def test_a_usage_limit_never_goes_through_triage(self):
        """A limit is not a question either: the ticket waits for the window, it is not asked."""
        tid = self.ticket()
        env = self.blocked_env(FAKE_WORKER_MODE="limit")
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[queued", self.status(tid), show)
        self.assertNotIn("to triage before the owner", show)
        self.assertNotIn("Triage (round", show)
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [], show)
        self.cli("resume")

    def test_running_out_of_rounds_goes_to_the_lead_not_the_questions_path(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "fail", "FAKE_CEILING_MODE": "ask"}
        self.run_until(tid, ["[blocked", "[failed", "[done"], ticks=40, env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", self.status(tid), show)
        self.assertIn("the lead looks before the owner", show)
        self.assertNotIn("to triage before the owner", show)

    # ------------------------------------------------ how the session is started

    def test_the_triage_session_is_a_hermes_session_with_a_worker_s_tools(self):
        tid = self.ticket(constraints=["do not touch auth"])
        self.cli("note", str(tid), "the deploy goes to the beta account")
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.blocked_env(FAKE_TRIAGE_MODE="all"))
        cmd = self.last_run_cmd(tid, "triage")
        argv = cmd["argv"]

        # the account's own agent definition, loaded by name rather than copied into the prompt
        self.assertIn("--agent", argv)
        self.assertEqual(argv[argv.index("--agent") + 1], "hermes")
        self.assertEqual(cmd["env"]["CLAUDE_CONFIG_DIR"], str(self.acct),
                         "same account as the other stages, so his skills and memory are there")
        self.assertEqual(cmd["env"]["USTABASI_ROLE"], "triage")

        # a worker's tools, including Bash
        self.assertIn("--dangerously-skip-permissions", argv)
        for tool in ("Read", "Grep", "Glob"):
            self.assertNotIn(tool, argv, "triage is not restricted to a read-only tool list")
        # but no fan-out
        self.assertIn("--disallowedTools", argv)
        self.assertEqual(argv[argv.index("--disallowedTools") + 1:], ["Agent", "Task", "Workflow"])

        # the prompt carries the ticket, the card, the notes and the questions
        prompt = (self.state / "runs" / f"{tid}-r1-triage.prompt").read_text()
        self.assertIn("add feature.txt", prompt)                  # goal
        self.assertIn("feature.txt exists", prompt)               # done criteria
        self.assertIn("do not touch auth", prompt)                # the rest of the card
        self.assertIn("the deploy goes to the beta account", prompt)   # the ticket's notes
        self.assertIn("Wired the deploy", prompt)                 # worker summary
        for i, q in enumerate(TWO_QUESTIONS, 1):
            self.assertIn(f"Q{i}. {q}", prompt)

    def test_the_verifier_is_still_read_only(self):
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"])
        argv = self.last_run_cmd(tid, "verifier")["argv"]
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertNotIn("--agent", argv)
        self.assertEqual(argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")],
                         ["Read", "Grep", "Glob"])
        self.assertEqual(argv[argv.index("--disallowedTools") + 1:],
                         ["Edit", "Write", "Bash", "Agent", "Task", "Workflow"])


if __name__ == "__main__":
    unittest.main()
