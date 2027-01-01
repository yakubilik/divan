"""The four things a person can do to a ticket without opening the database.

    python3 -m unittest discover -s tests

The queue could be read from the panel and answered — a note on a red ticket —
and that was all. A worker going the wrong way could be watched at length and
not stopped; a ticket written by mistake sat on the wall for ever; a brief with
a typo in its done criteria could only be cancelled and written again. So:
`priority`, `restart`, `edit`, `delete`.

Each of them has one rule worth holding, and it is the rule rather than the
happy path that is checked here: what a *running* ticket refuses, and what a
delete keeps when the branch has work nobody merged.
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import ROOT, LoopCase


class HandsOnTest(LoopCase):
    def run_cli(self, *args, check=True, env=None):
        """The CLI, with its exit code and its words — the refusals are the point."""
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", *args],
                           cwd=ROOT, env={**self.env, **(env or {})}, capture_output=True, text=True)
        if check and r.returncode != 0:
            self.fail(f"cli {args} failed: {r.stdout}\n{r.stderr}")
        return r

    def row(self, tid: int) -> sqlite3.Row:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        finally:
            conn.close()

    def set_status(self, tid: int, **fields) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE tickets SET {sets} WHERE id=?", (*fields.values(), tid))
        conn.commit()
        conn.close()

    # ── which one goes next ────────────────────────────────────────────────

    def test_priority_moves_a_waiting_ticket_to_the_front(self):
        first, second = self.ticket(), self.ticket()
        self.run_cli("priority", str(second))
        self.assertEqual(self.row(second)["priority"], 1)
        self.assertEqual(self.row(first)["priority"], 5)
        # The queue picks `ORDER BY priority, id`, so that is the whole of it.
        conn = sqlite3.connect(self.state / "ustabasi.db")
        order = [r[0] for r in conn.execute(
            "SELECT id FROM tickets WHERE status='queued' ORDER BY priority, id")]
        conn.close()
        self.assertEqual(order, [second, first])

    def test_priority_refuses_one_that_is_already_running(self):
        tid = self.ticket()
        self.set_status(tid, status="running")
        r = self.run_cli("priority", str(tid), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("running", r.stdout + r.stderr)

    # ── stopping and starting again ────────────────────────────────────────

    def test_a_cancelled_ticket_can_be_put_back(self):
        tid = self.ticket()
        self.run_cli("cancel", str(tid))
        self.assertEqual(self.row(tid)["status"], "cancelled")
        self.run_cli("restart", str(tid))
        row = self.row(tid)
        self.assertEqual((row["status"], row["stage"]), ("queued", "worker"))
        self.assertIsNone(row["finished_at"])

    def test_restart_keeps_the_rounds_it_has_already_spent(self):
        """What has been tried is what makes the next round different."""
        tid = self.ticket()
        self.set_status(tid, status="failed", round=3)
        self.run_cli("restart", str(tid))
        self.assertEqual(self.row(tid)["round"], 3)

    def test_restart_after_a_merge_only_round_is_a_whole_round_again(self):
        """A round that only resolved a merge conflict is not what a restart asks for: the
        worker's own brief and the verifier come back, whatever round the ticket ended in."""
        from ustabasi import supervisor
        tid = self.ticket()
        self.set_status(tid, status="done", round=2, merge_round=2, wake_at=4102444800)
        self.run_cli("restart", str(tid))
        row = self.row(tid)
        self.assertFalse(supervisor.in_merge_round(row))
        self.assertIsNone(row["wake_at"])

    def test_restart_refuses_one_that_is_running(self):
        tid = self.ticket()
        self.set_status(tid, status="running")
        r = self.run_cli("restart", str(tid), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("note --now", r.stdout + r.stderr)

    # ── rewriting the brief ────────────────────────────────────────────────

    def test_edit_rewrites_the_card_and_leaves_the_rest_alone(self):
        tid = self.ticket()
        self.run_cli("edit", str(tid), "--goal", "add feature.txt and a test for it",
                     "--criteria", "feature.txt exists", "npm test passes",
                     "--verify", "npm test")
        card = json.loads(self.row(tid)["card"])
        self.assertEqual(card["goal"], "add feature.txt and a test for it")
        self.assertEqual(card["done_criteria"], ["feature.txt exists", "npm test passes"])
        self.assertEqual(card["verify_cmd"], "npm test")
        self.assertEqual(self.row(tid)["title"], "Fake feature")

    def test_edit_will_not_leave_a_ticket_nobody_can_verify(self):
        tid = self.ticket()
        r = self.run_cli("edit", str(tid), "--goal", "  ", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("goal", r.stdout + r.stderr)
        self.assertEqual(json.loads(self.row(tid)["card"])["goal"], "add feature.txt")

    def test_edit_refuses_a_criteria_list_emptied_out(self):
        tid = self.ticket()
        for args in (["--criteria"], ["--criteria", "  "], ["--title", "New title", "--criteria"]):
            r = self.run_cli("edit", str(tid), *args, check=False)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("no done criteria", r.stdout + r.stderr)
        self.assertEqual(json.loads(self.row(tid)["card"])["done_criteria"],
                         ["feature.txt exists", "has a test"])
        self.assertEqual(self.row(tid)["title"], "Fake feature")

    def test_edit_refuses_the_card_a_worker_is_holding(self):
        tid = self.ticket()
        self.set_status(tid, status="running")
        r = self.run_cli("edit", str(tid), "--goal", "something else", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("note", r.stdout + r.stderr)

    def test_edit_fixes_the_check_of_a_running_ticket(self):
        """The one field a running ticket may still change: the worker does not run the
        mechanical check, the supervisor does, after it has finished. A command naming a
        tool the repo does not have fails every round, and a card only editable once the
        ticket stops makes waking the owner the way to correct a typo (1 Oct 2026, #94)."""
        tid = self.ticket()
        self.set_status(tid, status="running")
        self.run_cli("edit", str(tid), "--verify", "python3 -m unittest discover -s tests")
        card = json.loads(self.row(tid)["card"])
        self.assertEqual(card["verify_cmd"], "python3 -m unittest discover -s tests")
        self.assertEqual(card["goal"], "add feature.txt")

    def test_edit_of_a_running_ticket_refuses_everything_but_the_check(self):
        tid = self.ticket()
        self.set_status(tid, status="running")
        for arg in (("--title", "other"), ("--criteria", "something else")):
            r = self.run_cli("edit", str(tid), *arg, "--verify", "true", check=False)
            self.assertNotEqual(r.returncode, 0, arg)
            self.assertIn("only --verify", r.stdout + r.stderr)
        self.assertEqual(json.loads(self.row(tid)["card"])["verify_cmd"], "test -f feature.txt")

    def test_a_session_the_queue_started_cannot_edit_its_own_card(self):
        """`--verify` being open on a running ticket must not become a worker making its own
        check pass. A session's route is its report; the CLI is for the people outside."""
        tid = self.ticket()
        r = self.run_cli("edit", str(tid), "--verify", "true", check=False,
                         env={"USTABASI_ROLE": "worker"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not edit the card", r.stdout + r.stderr)
        self.assertEqual(json.loads(self.row(tid)["card"])["verify_cmd"], "test -f feature.txt")

    def test_edit_refuses_an_empty_check(self):
        """A31: an emptied verify_cmd exits 126 on every check until somebody restores it."""
        tid = self.ticket()
        for blank in ("", "   ", "\t", '""'):
            for status in ("queued", "running"):
                self.set_status(tid, status=status)
                r = self.run_cli("edit", str(tid), "--verify", blank, check=False)
                self.assertNotEqual(r.returncode, 0, (blank, status))
                self.assertIn("--verify is blank", r.stdout + r.stderr)
                self.assertEqual(json.loads(self.row(tid)["card"])["verify_cmd"], "test -f feature.txt")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        edits = conn.execute("SELECT count(*) FROM events WHERE ticket_id=? AND kind='edited'", (tid,)).fetchone()[0]
        conn.close()
        self.assertEqual(edits, 0)

    def add_spec(self, **card) -> subprocess.CompletedProcess:
        spec = {"title": "Fake feature", "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": "add feature.txt", "done_criteria": ["feature.txt exists"], **card}}
        p = self.tmp / "blank.json"
        p.write_text(json.dumps(spec))
        return self.run_cli("add", "--json", str(p), check=False)

    def test_add_refuses_a_blank_check_but_not_a_missing_one(self):
        self.ticket()  # the database exists from the first ticket on
        before = sqlite3.connect(self.state / "ustabasi.db").execute("SELECT count(*) FROM tickets").fetchone()[0]
        for blank in ("", "  ", "''"):
            r = self.add_spec(verify_cmd=blank)
            self.assertNotEqual(r.returncode, 0, blank)
            self.assertIn("verify_cmd is blank", r.stdout + r.stderr)
        r = self.run_cli("add", "--repo", str(self.repo), "--title", "Fake feature", "--goal", "g",
                         "--done", "d", "--verify", " ", check=False)
        self.assertNotEqual(r.returncode, 0)
        after = sqlite3.connect(self.state / "ustabasi.db").execute("SELECT count(*) FROM tickets").fetchone()[0]
        self.assertEqual(after, before)
        # leaving it out is still fine
        self.assertEqual(self.add_spec().returncode, 0)
        self.assertEqual(self.add_spec(verify_cmd=None).returncode, 0)

    # ── taking one off the wall ────────────────────────────────────────────

    def test_delete_takes_the_ticket_and_its_trail(self):
        tid = self.ticket()
        self.run_cli("delete", str(tid))
        self.assertIsNone(self.row(tid))
        conn = sqlite3.connect(self.state / "ustabasi.db")
        left = conn.execute("SELECT count(*) FROM events WHERE ticket_id=?", (tid,)).fetchone()[0]
        conn.close()
        self.assertEqual(left, 0)

    def test_delete_keeps_a_branch_that_has_work_nobody_merged(self):
        """Commits are the one thing here that cannot be written again."""
        tid = self.ticket()
        work = self.tmp / "wt"
        subprocess.run(["git", "worktree", "add", "-q", "-b", f"ustabasi/{tid}-x", str(work)],
                       cwd=self.repo, check=True, capture_output=True)
        (work / "feature.txt").write_text("done\n")
        subprocess.run(["git", "add", "-A"], cwd=work, check=True, capture_output=True)
        subprocess.run(["git", "-c", "user.email=t@x", "-c", "user.name=t",
                        "commit", "-qm", "work"], cwd=work, check=True, capture_output=True)
        self.set_status(tid, worktree=str(work), branch=f"ustabasi/{tid}-x")

        out = self.run_cli("delete", str(tid)).stdout
        self.assertIn("kept the branch", out)
        self.assertIsNone(self.row(tid))
        branches = subprocess.run(["git", "branch", "--list", f"ustabasi/{tid}-x"],
                                  cwd=self.repo, capture_output=True, text=True).stdout
        self.assertIn(f"ustabasi/{tid}-x", branches)

    def test_delete_of_a_done_ticket_frees_the_ones_waiting_for_it(self):
        done, waiting = self.ticket(), self.ticket()
        self.set_status(done, status="done")
        self.set_status(waiting, depends_on=done)
        out = self.run_cli("delete", str(done)).stdout
        self.assertIn(f"#{waiting} no longer wait", out)
        self.assertIsNone(self.row(waiting)["depends_on"])
        self.assertIn("depends", self.run_cli("show", str(waiting), "--events", "20").stdout)

    def test_delete_of_an_unfinished_ticket_others_wait_for_is_refused(self):
        first, waiting = self.ticket(), self.ticket()
        self.set_status(waiting, depends_on=first)
        r = self.run_cli("delete", str(first), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"#{waiting} waits for it", r.stdout + r.stderr)
        self.assertIsNotNone(self.row(first))
        self.assertEqual(self.row(waiting)["depends_on"], first)

    def test_delete_of_an_unknown_ticket_says_so(self):
        r = self.run_cli("delete", "4242", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no such ticket", r.stdout + r.stderr)


    # ── a worktree taken away by hand ──────────────────────────────────────

    def test_clean_refuses_a_ticket_whose_work_is_under_way(self):
        tid = self.ticket()
        work = self.tmp / "wt"
        subprocess.run(["git", "worktree", "add", "-q", "-b", f"ustabasi/{tid}-x", str(work)],
                       cwd=self.repo, check=True, capture_output=True)
        (work / "half-done.txt").write_text("not committed yet\n")
        for fields in ({"status": "running"}, {"status": "queued", "stage": "check"},
                       {"status": "held", "held_from": "queued"}):
            self.set_status(tid, worktree=str(work), **fields)
            r = self.run_cli("clean", str(tid), check=False)
            self.assertNotEqual(r.returncode, 0, fields)
            self.assertIn("work in progress", r.stdout + r.stderr)
            self.assertTrue((work / "half-done.txt").exists(), fields)
        self.set_status(tid, status="blocked")
        self.assertIn("worktree removed", self.run_cli("clean", str(tid)).stdout)
        self.assertFalse(work.exists())

    # ── a word to a ticket nobody is running ───────────────────────────────

    def test_say_to_a_blocked_ticket_answers_it(self):
        tid = self.ticket()
        self.set_status(tid, status="blocked", escalation="Which option?")
        out = self.run_cli("say", str(tid), "the second one").stdout
        self.assertIn("re-queued for the worker", out)
        row = self.row(tid)
        self.assertEqual((row["status"], row["escalation"]), ("queued", None))
        self.assertEqual(json.loads(row["notes"])[-1]["text"], "the second one")

    # ── where the work is ──────────────────────────────────────────────────

    def test_add_keeps_the_repository_it_was_typed_in_and_refuses_one_that_is_not(self):
        flags = ("--title", "Here", "--goal", "g", "--done", "d")
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "add", "--repo", ".", *flags],
                           cwd=self.repo, env={**self.env, "PYTHONPATH": str(ROOT)},
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        tid = int(r.stdout.split("#")[1].split()[0])
        self.assertEqual(self.row(tid)["repo"], str(self.repo))
        plain = self.tmp / "not-a-repo"
        plain.mkdir()
        r = self.run_cli("add", "--repo", str(plain), *flags, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a git repository", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
