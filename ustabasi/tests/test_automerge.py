"""The conflict the queue resolves by itself, and the one it hands over.

A finished, verified branch that conflicts with the base used to go straight to the owner: on
2026-09-29 a one-line TOKENS.md conflict held the divan-mobile lane for hours (#32). Now the
supervisor starts one merge-only round first. What these cases pin down is the shape of that:
it happens without a human, it happens once per base (a base that moved on during the round
gets another, up to MERGE_ROUNDS_PER_TICKET — #228, 13 Oct 2026), and everything it does not
fix still reaches the owner with the base untouched.

Same harness as test_loop (the fake `claude` in tests/fakebin), one tick at a time.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402
from ustabasi import supervisor  # noqa: E402


CONFLICT = "a human wrote a different feature\n"


class MergeRoundCase(LoopCase):
    def merge_events(self, tid: int) -> list[str]:
        """The merge lines of the ticket's event log, in order."""
        show = self.cli("show", str(tid), "--events", "300")
        return [l.strip() for l in show.splitlines() if " merge " in l]

    def started_rounds(self, tid: int) -> list[str]:
        return [l for l in self.merge_events(tid) if "merge-only round" in l and "before the owner" in l]

    def conflict_on_base(self, tid: int, env=None) -> str:
        """The human commit on main that the ticket's own feature.txt cannot merge with."""
        return self.commit_on_base(tid, "feature.txt", CONFLICT, "conflicting work on main", env=env)


class MergeRoundTest(MergeRoundCase):
    def test_a_conflict_is_resolved_without_waking_anyone(self):
        """The whole point: main moved on in a way that conflicts, and the ticket still lands.
        The supervisor starts a merge-only round, the round resolves the conflict and commits,
        the ticket's own check is re-run, and only then is the branch merged."""
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix"}
        tid = self.ticket()
        human = self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)

        # 1. it went through a merge-only round instead of going red
        self.assertEqual(len(self.started_rounds(tid)), 1, show)
        self.assertEqual(self.ticket_row(tid)["merge_rounds"], 1)
        self.assertIsNone(self.ticket_row(tid)["escalation"], "nothing was ever escalated")
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [],
                         "The owner must not hear about a conflict the queue solved itself")

        # 2. the round used the note the supervisor already writes, not a new prompt language
        prompt = (self.state / "runs" / f"{tid}-r3-worker.prompt").read_text()
        self.assertIn("WORK IS DONE", prompt)
        self.assertIn("Do not add features, do not refactor", prompt)
        self.assertIn("Merge main into the branch, resolve exactly those conflicts", prompt)

        # 3. the ticket's own verify_cmd ran again after the resolution, and then the merge
        self.assertIn("merged into main", show)
        self.assertGreater(len(list((self.state / "runs").glob(f"{tid}-*/r3-check-*/exit.code"))), 0,
                           "the merge round has to be followed by the ticket's own check")
        self.assertEqual(list((self.state / "runs").glob(f"{tid}-*/r3-verifier-*")), [],
                         "the verifier already passed this work; it must not judge it twice")

        # 4. main really has both sides now: the human's line and the ticket's
        self.assertNotEqual(human, self.base_sha(), "main should have moved, by a merge")
        self.assertIn(f"Merge ustabasi #{tid}", subprocess.run(
            ["git", "-C", str(self.repo), "log", "--oneline", "-1"], capture_output=True, text=True).stdout)
        text = (self.repo / "feature.txt").read_text()
        self.assertIn(CONFLICT.strip(), text)
        self.assertIn("feature v1", text)

        # 5. the done message says, in one line, that the conflict was resolved automatically
        done = [n for n in self.notifications(tid) if n["kind"] == "done"]
        self.assertTrue(done, "a resolved conflict still ends in an ordinary done message")
        auto = [l for l in done[-1]["text"].splitlines() if "resolved the conflict" in l]
        self.assertEqual(len(auto), 1, done[-1]["text"])
        self.assertIn("main", auto[0])

    def test_a_second_conflict_goes_to_the_owner_instead_of_looping(self):
        """One round is the whole budget. A round that comes back without the conflict fixed
        hits the same conflict again, and that second time nobody starts another round: the
        ticket goes red, says what happened and how to do it by hand, and main is untouched."""
        tid = self.ticket()                       # the default worker never merges anything
        human = self.conflict_on_base(tid)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[blocked", head, show)

        row = self.ticket_row(tid)
        self.assertEqual(len(self.started_rounds(tid)), 1,
                         f"main never moved, so exactly one automatic round: {self.merge_events(tid)}")
        self.assertEqual(row["merge_rounds"], 1)
        self.assertEqual(row["merge_base_sha"], human, "the round was started against this base")
        self.assertEqual(row["merge_round"], 0,
                         "the attempt is over: an answer from the owner starts an ordinary round")

        esc = row["escalation"]
        self.assertIn("merge blocked", esc)                        # what happened
        self.assertIn("feature.txt", esc)                          # which file
        self.assertIn(f"git -C {self.repo} merge --no-ff", esc)     # the manual way out
        self.assertIn("already tried", esc)                        # and that the queue tried
        # …and what reaches his phone is the question, not that record: one plain sentence
        # with none of the branch, the path or the command in it.
        ask = row["ask"]
        self.assertTrue(ask.endswith("?"), ask)
        for word in (row["branch"], str(self.repo), "git ", "merge"):
            self.assertNotIn(word, ask)
        self.assertIn("WORK IS DONE", show)                        # the note a resuming worker reads
        self.assertTrue([n for n in self.notifications(tid) if n["kind"] == "blocked"])

        # main is exactly where the human left it, both times
        self.assertEqual(human, self.base_sha())
        self.assertEqual(CONFLICT, (self.repo / "feature.txt").read_text())

    def test_a_resolution_that_breaks_the_check_is_not_merged(self):
        """The round is allowed to resolve the conflict and nothing else. When what it commits
        makes the ticket's own verify_cmd red, the merge does not happen: the base stays where
        it is and the owner gets the same message as for a conflict nobody could resolve."""
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix", "FAKE_MERGE_BREAKS_CHECK": "1"}
        tid = self.ticket()
        human = self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[blocked", head, show)
        esc = self.ticket_row(tid)["escalation"]
        self.assertIn("test -f feature.txt", esc, "he is told which check went red")
        self.assertIn("nothing was merged", esc)
        self.assertIn(f"git -C {self.repo} merge --no-ff", esc)
        self.assertNotIn("merged into main", show)
        self.assertEqual(human, self.base_sha(), "a red check must leave the base alone")
        self.assertEqual(CONFLICT, (self.repo / "feature.txt").read_text())
        # its output names no failing test, so there is no worker round for it (#414)
        self.assertNotIn("back to the worker once, with its output", show)
        self.assertEqual(self.ticket_row(tid)["merge_repair_round"], 0)


class MergeRepairTest(MergeRoundCase):
    """Night watch A48 (20 Oct 2026): #375's merge-only round resolved the conflict, then
    scripts/test.sh failed in one module and the ticket went straight to the owner. A red check
    whose output names a failing test gets one ordinary worker round first, once per ticket."""

    #: a check that names the test it failed, the way scripts/test.sh and unittest do
    NAMED = 'test -f feature.txt || { echo "FAIL: test_feature (tests.test_feature)"; exit 1; }'

    def test_a_named_failing_test_gets_one_worker_round_and_then_lands(self):
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix", "FAKE_MERGE_BREAKS_CHECK": "1"}
        tid = self.ticket(verify_cmd=self.NAMED)
        human = self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)
        row = self.ticket_row(tid)
        self.assertEqual(len(self.started_rounds(tid)), 1, show)
        self.assertIn("merge-only round 3 resolved the conflict but the check named a failing test; "
                      "back to the worker once, with its output", show)
        self.assertEqual(row["merge_repair_round"], 4)
        self.assertIsNone(row["escalation"])
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [],
                         "The owner must not hear about a test the worker fixed")
        # the round was an ordinary one: the check output in its note, and the verifier again
        prompt = (self.state / "runs" / f"{tid}-r4-worker.prompt").read_text()
        self.assertIn("FAIL: test_feature (tests.test_feature)", prompt)
        self.assertIn("merge-only round merged main into the branch", prompt)
        self.assertTrue(list((self.state / "runs").glob(f"{tid}-*/r4-verifier-*")),
                        "the repair round is ordinary work and goes through the verifier")
        # and the merge landed, on top of the human's commit (the fake worker rewrites
        # feature.txt whole, so the file itself says nothing about the merge)
        self.assertIn("merged into main", show)
        self.assertNotEqual(human, self.base_sha())
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor",
                                         human, "main"]).returncode, 0)

    def test_the_second_named_failure_goes_to_the_owner(self):
        """The base moves again during the first merge-only round, so the repaired branch
        conflicts again and gets a second merge-only round; its check names a failing test
        too, and this time the budget is spent: the owner hears as before."""
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix", "FAKE_MERGE_BREAKS_CHECK": "1",
               "FAKE_MOVE_BASE": "1"}
        tid = self.ticket(verify_cmd=self.NAMED)
        self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[blocked", head, show)
        self.assertEqual(len(self.started_rounds(tid)), 2, show)
        self.assertEqual(show.count("back to the worker once, with its output"), 1, show)
        row = self.ticket_row(tid)
        self.assertEqual(row["merge_repair_round"], 4)
        self.assertIn("test_feature (tests.test_feature)", (self.state / "runs" / f"{tid}-r4-worker.prompt").read_text())
        esc = row["escalation"]
        self.assertIn("resolved the conflict but", esc)
        self.assertIn("nothing was merged", esc)
        self.assertIn("already tried", esc)
        self.assertTrue([n for n in self.notifications(tid) if n["kind"] == "blocked"])
        self.assertNotIn(f"Merge ustabasi #{tid}", subprocess.run(
            ["git", "-C", str(self.repo), "log", "--oneline", "-3"], capture_output=True, text=True).stdout)


    def test_a_round_that_cannot_resolve_it_says_so_as_the_merge_being_left(self):
        """A merge-only round has one job, so a question from it is not an ordinary block: it
        does not go round triage, it goes to the owner as the merge that is still missing."""
        env = {**self.env, "FAKE_WORKER_MODE": "merge_blocked"}
        tid = self.ticket()
        human = self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[blocked", head, show)
        self.assertEqual(list((self.state / "runs").glob(f"{tid}-*/r3-triage-*")), [],
                         "triage has nothing to answer about a conflict; it must not be asked")
        esc = self.ticket_row(tid)["escalation"]
        self.assertIn("stopped without landing the merge", esc)
        self.assertIn(f"git -C {self.repo} merge --no-ff", esc)
        self.assertIn("already tried", esc)
        self.assertEqual(self.ticket_row(tid)["merge_rounds"], 1)
        self.assertEqual(human, self.base_sha(), "main stays where the human left it")


class BaseMovedTest(MergeRoundCase):
    """13 Oct 2026: main moved again during each 9-15 min check, so #228 and #229 conflicted a
    second time after a merge-only round had resolved the first conflict, and each time the owner
    was asked a question whose answer was always "Evet". A new conflict against a base that
    moved is new work, not the old round failing."""

    def test_a_base_that_moved_during_the_round_gets_another_round(self):
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix", "FAKE_MOVE_BASE": "1"}
        tid = self.ticket()
        self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=40, env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)
        self.assertEqual(len(self.started_rounds(tid)), 2, self.merge_events(tid))
        row = self.ticket_row(tid)
        self.assertEqual(row["merge_rounds"], 2)
        self.assertIsNone(row["escalation"], "nothing was ever escalated")
        self.assertEqual(self.notifications(tid, ("blocked", "failed", "reminder")), [],
                         "The owner must not hear about a conflict the queue solved itself")
        self.assertIn("merged into main", show)
        text = (self.repo / "feature.txt").read_text()
        self.assertIn("moved again while merge round 1 ran", text)
        self.assertIn("feature v1", text)

    def test_a_base_that_keeps_moving_stops_after_three_rounds(self):
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix", "FAKE_MOVE_BASE": "99"}
        tid = self.ticket()
        self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], ticks=50, env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[blocked", head, show)
        self.assertEqual(len(self.started_rounds(tid)), supervisor.MERGE_ROUNDS_PER_TICKET,
                         self.merge_events(tid))
        self.assertEqual(supervisor.MERGE_ROUNDS_PER_TICKET, 3)
        row = self.ticket_row(tid)
        self.assertEqual(row["merge_rounds"], 3)
        self.assertEqual(row["merge_round"], 0,
                         "the attempt is over: an answer from the owner starts an ordinary round")
        # the fourth conflict escalates exactly as one always did
        esc = row["escalation"]
        self.assertIn("merge blocked", esc)
        self.assertIn("feature.txt", esc)
        self.assertIn(f"git -C {self.repo} merge --no-ff", esc)
        self.assertIn("already tried", esc)
        self.assertTrue(row["ask"].endswith("?"), row["ask"])
        self.assertIn("my own try at resolving it failed", row["ask"])
        self.assertEqual(len([n for n in self.notifications(tid) if n["kind"] == "blocked"]), 1,
                         "he hears about it once, at the end")
        self.assertIn("moved again while merge round 3 ran", (self.repo / "feature.txt").read_text(),
                      "main is where the human left it, not merged into")


class MayMergeRoundTest(unittest.TestCase):
    """`_may_merge_round` on its own, against a throwaway repo: which outcomes and which
    bases get another automatic round."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-mmr-"))
        self.git("init", "-q", "-b", "main")
        self.commit("one")

    def tearDown(self):
        subprocess.run(["rm", "-rf", str(self.tmp)])

    def git(self, *a) -> str:
        return subprocess.run(["git", "-C", str(self.tmp), "-c", "user.email=t@x", "-c", "user.name=t", *a],
                              capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, text: str) -> str:
        (self.tmp / "f.txt").write_text(text + "\n")
        self.git("add", "-A")
        self.git("commit", "-qm", text)
        return self.git("rev-parse", "HEAD")

    def row(self, rounds: int, sha):
        return {"repo": str(self.tmp), "base_branch": "main", "merge_rounds": rounds, "merge_base_sha": sha}

    CONFLICT = "merge blocked: main moved on and conflicts with the branch in package.json; main untouched"

    def test_the_first_conflict_always_gets_a_round(self):
        self.assertTrue(supervisor._may_merge_round(self.row(0, None), self.CONFLICT))

    def test_a_moved_base_gets_another_round_up_to_the_budget(self):
        before = self.git("rev-parse", "HEAD")
        self.commit("two")
        for done in (1, 2):
            self.assertTrue(supervisor._may_merge_round(self.row(done, before), self.CONFLICT), done)
        self.assertFalse(supervisor._may_merge_round(self.row(3, before), self.CONFLICT))

    def test_an_unmoved_base_escalates(self):
        now = self.git("rev-parse", "HEAD")
        self.assertFalse(supervisor._may_merge_round(self.row(1, now), self.CONFLICT))

    def test_a_row_from_before_the_sha_was_recorded_escalates(self):
        self.commit("two")
        self.assertFalse(supervisor._may_merge_round(self.row(1, None), self.CONFLICT))

    def test_refusals_that_are_not_conflicts_never_get_a_round(self):
        before = self.git("rev-parse", "HEAD")
        self.commit("two")
        for outcome in (f"merge skipped: {self.tmp} is on 'feature', not 'main'",
                        f"merge skipped: {self.tmp} has uncommitted changes the merge would overwrite (f.txt)",
                        "merge skipped: worktree has uncommitted changes (worker left work outside commits)"):
            for done in (0, 1):
                self.assertFalse(supervisor._may_merge_round(self.row(done, before), outcome), outcome)


if __name__ == "__main__":
    unittest.main()
