"""A finished ticket's worktree goes away by itself; nothing else's ever does.

A worktree is a whole checkout — 1-2 GB once node_modules is in it — and `clean N` was the
only thing that removed one. Nobody typed it: on the night of 2026-10-01 nine of them filled
the Data volume and every run after that died on ENOSPC. The supervisor now cleans up after
a merge and after a cancel, and what these cases pin down is mostly the other side of that:
the branch always stays, and a ticket that is still open, or whose work never reached its
base, keeps its worktree whatever else is true of it.

Same harness as test_loop (the fake `claude` in tests/fakebin), one tick at a time.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import re
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402
from ustabasi import supervisor  # noqa: E402

#: the event as `show` prints it: the kind, padded into its column, then the message
AUTO = re.compile(r"\bclean\s+worktree removed \(auto\)")
ENDED = ["[done", "[blocked", "[failed"]


class AutoCleanCase(LoopCase):
    def git(self, *a: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(self.repo), *a], capture_output=True, text=True)

    def set_row(self, tid: int, **fields) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE tickets SET {sets} WHERE id=?", (*fields.values(), tid))
        conn.commit()
        conn.close()

    def events(self, tid: int) -> str:
        return self.cli("show", str(tid), "--events", "300")

    def worktrees(self) -> list[str]:
        """Every checkout git has on record for the repo, the main one included."""
        return [l.split(" ", 1)[1] for l in self.git("worktree", "list", "--porcelain").stdout.splitlines()
                if l.startswith("worktree ")]

    def ahead(self, branch: str) -> int:
        return int(self.git("rev-list", "--count", f"main..{branch}").stdout.strip() or 0)

    def started(self, tid: int, env=None) -> Path:
        """Tick until the ticket has a worktree, and hand that back."""
        for _ in range(30):
            self.cli("tick", env=env)
            wt = self.ticket_row(tid)["worktree"]
            if wt:
                return Path(wt)
            time.sleep(0.2)
        self.fail(f"#{tid} never got a worktree")

    def blocked_unmerged(self) -> tuple[int, Path, str]:
        """A ticket whose work is finished and verified and never reached main: the checkout
        is dirty, so the merge is refused. Blocked, with commits only its branch has."""
        self._cfg(merge_retry_minutes=0)
        self.dirty_a_file_the_branch_touches()
        tid = self.ticket()
        head = self.run_until(tid, ENDED)
        self.assertIn("[blocked", head, self.events(tid))
        row = self.ticket_row(tid)
        self.assertGreater(self.ahead(row["branch"]), 0, "the case needs commits that are not on main")
        return tid, Path(row["worktree"]), row["branch"]

    def assert_kept(self, tid: int, wt: Path, why: str) -> None:
        self.assertTrue(wt.is_dir(), f"{why}: the worktree is gone")
        self.assertEqual(self.ticket_row(tid)["worktree"], str(wt), why)
        self.assertIsNone(AUTO.search(self.events(tid)), why)

    def assert_cleaned(self, tid: int, wt: Path, branch: str) -> None:
        self.assertFalse(wt.exists(), "the worktree folder is still on disk")
        self.assertIsNone(self.ticket_row(tid)["worktree"])
        self.assertNotIn(str(wt), " ".join(self.worktrees()), "git still has the worktree on record")
        self.assertEqual(self.ticket_row(tid)["branch"], branch)
        self.assertIn(branch, self.git("branch", "--list", branch).stdout, "the branch has to stay")
        self.assertEqual(len(AUTO.findall(self.events(tid))), 1, self.events(tid))


class AfterAMergeTest(AutoCleanCase):
    def test_a_merged_ticket_loses_its_worktree_and_keeps_its_branch(self):
        tid = self.ticket()
        wt = self.started(tid)
        self.assertTrue(wt.is_dir())
        branch = self.ticket_row(tid)["branch"]
        head = self.run_until(tid, ENDED)
        show = self.events(tid)
        self.assertIn("[done", head, show)
        self.assertIn("merged into main", show)
        self.assert_cleaned(tid, wt, branch)
        self.assertEqual(self.ahead(branch), 0, "the branch that stays is the merged one")
        self.assertTrue((self.repo / "feature.txt").exists())
        # it happened in the pass that merged, not in a later one: the event follows the merge
        self.assertLess(show.index("merged into main"), AUTO.search(show).start(), show)
        # and the message that says "done" does not point at a folder that is no longer there
        done = [n for n in self.notifications(tid) if n["kind"] == "done"][-1]["text"]
        self.assertNotIn(str(wt), done)
        self.assertIn("worktree removed, branch kept", done)

    def test_further_passes_do_not_clean_it_twice(self):
        tid = self.ticket()
        self.run_until(tid, ENDED)
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(len(AUTO.findall(self.events(tid))), 1)

    def test_manual_clean_still_works_on_what_auto_clean_leaves(self):
        """`clean N` is the hand tool for exactly the worktrees this refuses to touch."""
        tid, wt, branch = self.blocked_unmerged()
        out = self.cli("clean", str(tid))
        self.assertIn("worktree removed (branch kept)", out)
        self.assertFalse(wt.exists())
        self.assertGreater(self.ahead(branch), 0)
        self.assertIsNone(AUTO.search(self.events(tid)), "a clean typed by hand is not the automatic one")

    def test_a_stale_record_is_pruned_after_the_cleanup(self):
        """A worktree whose folder somebody deleted by hand stays on git's record until a
        prune, and a record like that is what the next `worktree add` trips over."""
        tid = self.ticket()
        self.started(tid)
        gone = self.tmp / "gone-by-hand"
        self.assertEqual(self.git("worktree", "add", "-q", "-b", "side", str(gone)).returncode, 0)
        subprocess.run(["rm", "-rf", str(gone)], check=True)
        self.assertIn("gone-by-hand", " ".join(self.worktrees()), "the case needs a stale record")
        self.assertIn("[done", self.run_until(tid, ENDED))
        self.assertEqual([Path(w).resolve() for w in self.worktrees()], [self.repo.resolve()])

    def test_an_unregistered_folder_does_not_stop_the_worktree_being_made(self):
        """#86, 2026-10-01: a folder at the worktree's path that git has no record of.
        `worktree remove` refuses it, `prune` has nothing to forget, `worktree add` dies."""
        tid = self.ticket()
        row = self.ticket_row(tid)
        stray = self.state / "wt" / f"{tid}-{row['slug']}"
        (stray / "node_modules").mkdir(parents=True)
        (stray / "node_modules" / "left-over.js").write_text("x\n")
        head = self.run_until(tid, ENDED)
        show = self.events(tid)
        self.assertIn("[done", head, show)
        self.assertNotIn("could not start", show)
        self.assertNotIn("already exists", show)


class AfterACancelTest(AutoCleanCase):
    def test_a_cancelled_running_ticket_loses_its_worktree_on_the_next_pass(self):
        self._cfg(stale_minutes=60)
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        tid = self.ticket()
        wt = self.started(tid, env=env)
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "running")
        self.cli("cancel", str(tid))
        self.assertFalse(supervisor._group_alive(row["pid"]), "cancel stops the run first")
        self.cli("tick", env=env)
        self.assertIn("[cancelled", self.status(tid))
        self.assert_cleaned(tid, wt, row["branch"])

    def test_a_cancelled_ticket_keeps_the_commits_nobody_merged(self):
        """The worktree goes, the work does not: the branch is still ahead of main by exactly
        what it was, and `orphans` is where it shows up afterwards."""
        tid, wt, branch = self.blocked_unmerged()
        ahead = self.ahead(branch)
        tip = self.git("rev-parse", branch).stdout.strip()
        self.cli("cancel", str(tid))
        self.cli("tick")
        self.assert_cleaned(tid, wt, branch)
        self.assertEqual(self.ahead(branch), ahead)
        self.assertEqual(self.git("rev-parse", branch).stdout.strip(), tip)
        orphans = self.cli("orphans")
        self.assertIn(f"#{tid}", orphans)
        self.assertIn("no worktree", orphans)

    def test_a_restart_after_the_cleanup_gets_the_branch_back_not_a_new_one(self):
        """`restart` puts a cancelled ticket back in the queue. Its worktree is gone by then,
        and the one made for it has to be a checkout of the branch it had, commits and all."""
        self._cfg(stale_minutes=60)
        tid, wt, branch = self.blocked_unmerged()
        tip = self.git("rev-parse", branch).stdout.strip()
        self.cli("cancel", str(tid))
        self.cli("tick")
        self.assertFalse(wt.exists())
        self.cli("restart", str(tid))
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        again = self.started(tid, env=env)
        try:
            self.assertTrue(again.is_dir())
            self.assertEqual(self.ticket_row(tid)["branch"], branch)
            self.assertEqual(self.git("merge-base", "--is-ancestor", tip, branch).returncode, 0,
                             "the branch was reset: the commits it had are no longer on it")
            self.assertTrue((again / "feature.txt").exists(), "the new worktree is not on the old work")
        finally:
            self.cli("cancel", str(tid))


class OpenTicketsAreLeftAloneTest(AutoCleanCase):
    """queued, running, blocked: the next round, the answer and the hand merge happen there."""

    def test_a_running_ticket_keeps_its_worktree(self):
        self._cfg(stale_minutes=60)
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        tid = self.ticket()
        wt = self.started(tid, env=env)
        try:
            for _ in range(3):
                self.cli("tick", env=env)
            self.assertIn("[running", self.status(tid))
            self.assert_kept(tid, wt, "running")
        finally:
            self.cli("cancel", str(tid))

    def test_no_open_status_is_cleaned_even_when_the_branch_is_already_in_main(self):
        """The hardest version of it: the branch is fully merged, so nothing about the work
        argues for keeping the checkout — only the status does, and the status is enough.
        The same worktree goes the moment the ticket is `done`, which is what shows that it
        was the status holding it and not something else about the setup."""
        tid, wt, branch = self.blocked_unmerged()
        self.git("checkout", "--", "feature.txt")
        self.assertEqual(self.git("-c", "user.email=t@x", "-c", "user.name=t", "merge", "--no-ff",
                                  "--no-edit", branch).returncode, 0)
        self.assertEqual(self.ahead(branch), 0)
        # blocked on something other than the merge: a merge block whose branch is in main is
        # closed as merged by hand (test_busy_checkout.py), this one is still open
        self.set_row(tid, escalation="a question that is not about the merge")

        self.cli("tick")
        self.assert_kept(tid, wt, "blocked, branch merged by hand")

        # queued: a ticket between two stages, or waiting its turn. The queue is paused so
        # the pass has nothing to start and the row stays exactly as it was put.
        self.pause_queue()
        self.set_row(tid, status="queued", stage="worker")
        self.cli("tick")
        self.assertIn("[queued", self.status(tid))
        self.assert_kept(tid, wt, "queued, branch merged by hand")

        self.set_row(tid, status="failed")
        self.cli("tick")
        self.assert_kept(tid, wt, "failed, branch merged by hand")

        self.set_row(tid, status="done")
        self.cli("tick")
        self.assert_cleaned(tid, wt, branch)

    def test_the_rule_itself_names_every_open_status(self):
        base = {"worktree": "/w", "pid": None, "repo": str(self.repo), "branch": "main", "base_branch": "main"}
        for status in ("queued", "running", "blocked", "failed"):
            self.assertEqual(supervisor.auto_clean_reason({**base, "status": status}), f"ticket is {status}")
        for status in ("done", "cancelled"):
            self.assertIsNone(supervisor.auto_clean_reason({**base, "status": status}))
        self.assertEqual(supervisor.auto_clean_reason({**base, "status": "done", "worktree": None}), "no worktree")


class UnmergedWorkIsLeftAloneTest(AutoCleanCase):
    def test_a_blocked_ticket_with_unmerged_commits_keeps_its_worktree(self):
        tid, wt, branch = self.blocked_unmerged()
        for _ in range(3):
            self.cli("tick")
        self.assertIn("[blocked", self.status(tid))
        self.assert_kept(tid, wt, "blocked, unmerged")
        self.assertTrue((wt / "feature.txt").exists())

    def test_a_failed_ticket_with_unmerged_commits_keeps_its_worktree(self):
        tid, wt, branch = self.blocked_unmerged()
        self.set_row(tid, status="failed")
        for _ in range(3):
            self.cli("tick")
        self.assertIn("[failed", self.status(tid))
        self.assert_kept(tid, wt, "failed, unmerged")
        self.assertGreater(self.ahead(branch), 0)

    def test_a_done_ticket_that_was_never_merged_keeps_its_worktree(self):
        """No merge right on the ticket: it is `done` and its commits are only on the branch.
        `done` alone is not the condition — done *and in the base* is."""
        self._cfg(default_allowed=[])
        tid = self.ticket()
        head = self.run_until(tid, ENDED)
        self.assertIn("[done", head, self.events(tid))
        row = self.ticket_row(tid)
        self.assertGreater(self.ahead(row["branch"]), 0)
        for _ in range(3):
            self.cli("tick")
        self.assert_kept(tid, Path(row["worktree"]), "done, unmerged")
        done = [n for n in self.notifications(tid) if n["kind"] == "done"][-1]["text"]
        self.assertIn(row["worktree"], done, "the message still says where the unmerged work is")


class OldLogsTest(AutoCleanCase):
    """What a ticket's runs wrote goes `runs_keep_days` after it ended, and only then."""

    def ended(self, days_ago: float, **row) -> tuple[int, Path, Path]:
        """A finished ticket with a picture in each of its runs: (id, its folder, its last run)."""
        tid = self.ticket()
        self.run_until(tid, ENDED)
        folder = next((self.state / "runs").glob(f"{tid}-*/"))
        for d in folder.iterdir():
            (d / "shots").mkdir(exist_ok=True)
            (d / "shots" / "screen.png").write_bytes(b"png")
        self.set_row(tid, finished_at=time.time() - days_ago * 86400, **row)
        return tid, folder, Path(self.ticket_row(tid)["run_dir"])

    def sweep(self) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("DELETE FROM meta WHERE key='runs_sweep_at'")
        conn.commit()
        conn.close()
        self.cli("tick")

    def files(self, folder: Path) -> list[str]:
        return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())

    def prompts(self, tid: int) -> list[Path]:
        return list((self.state / "runs").glob(f"{tid}-r*.prompt"))

    def test_only_the_last_pictures_of_a_long_ended_ticket_stay(self):
        old, old_dir, last = self.ended(15)
        recent, recent_dir, _ = self.ended(13)
        blocked, blocked_dir, _ = self.ended(15, status="blocked")
        self.assertGreater(len(list(old_dir.iterdir())), 1, "the case needs an earlier run")
        kept = self.files(recent_dir), self.files(blocked_dir)
        self.sweep()
        self.assertEqual(self.files(old_dir), [f"{last.name}/shots/screen.png"])
        self.assertEqual([p.name for p in old_dir.iterdir()], [last.name])
        self.assertEqual(self.prompts(old), [])
        self.assertEqual((self.files(recent_dir), self.files(blocked_dir)), kept)
        self.assertTrue(self.prompts(recent) and self.prompts(blocked))

    def test_zero_days_keeps_everything(self):
        self._cfg(runs_keep_days=0)
        tid, folder, _ = self.ended(400)
        before = self.files(folder)
        self.sweep()
        self.assertEqual(self.files(folder), before)
        self.assertTrue(self.prompts(tid))


if __name__ == "__main__":
    unittest.main()
