"""Merging into a checkout somebody is working in, and noticing a merge somebody did by hand.

Night watch A17, 8 Oct 2026: any uncommitted change in the main checkout refused the merge,
though git only refuses when a dirty file is one the merge touches. Night watch A14: a
ticket the owner merged by hand stayed blocked, and so did the one depending on it.

Same harness as test_loop (the fake `claude` in tests/fakebin), one tick at a time.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_autoclean import ENDED, AutoCleanCase  # noqa: E402
from test_loop import _git  # noqa: E402


class BusyCheckoutCase(AutoCleanCase):
    def commit(self, path: str, text: str, msg: str) -> None:
        (self.repo / path).write_text(text)
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", msg)

    def short(self, rev: str) -> str:
        return self.git("rev-parse", "--short", rev).stdout.strip()


class DirtyCheckoutTest(BusyCheckoutCase):
    def test_a_dirty_file_the_branch_does_not_touch_is_merged_around(self):
        (self.repo / "README.md").write_text("a chat is editing this right now\n")
        tid = self.ticket()
        head = self.run_until(tid, ENDED)
        show = self.events(tid)
        self.assertIn("[done", head, show)
        self.assertIn("merged into main", show)
        self.assertIn(f"Merge ustabasi #{tid}", self.git("log", "--oneline", "-1").stdout)
        self.assertTrue((self.repo / "feature.txt").exists())
        # the human's edit is exactly as it was, and still uncommitted
        self.assertEqual((self.repo / "README.md").read_text(), "a chat is editing this right now\n")
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, " M README.md\n")
        self.assertEqual(self.git("show", "HEAD:README.md").stdout, "hello\n")
        self.assertNotIn("checkout busy", show)

    def test_a_dirty_file_the_branch_touches_is_waited_for_then_blocked(self):
        self.dirty_a_file_the_branch_touches()
        tid = self.ticket()
        before = self.git("rev-parse", "HEAD").stdout
        head = self.run_until(tid, ["merge r", "[done", "[blocked", "[failed"])
        self.assertIn("[queued", head)                          # held in the window, not red
        self.assertIn("checkout busy; retrying every tick", self.events(tid))
        self.cli("tick")
        self.assertIn("merge r", self.status(tid), "the retry goes on every tick")
        self.assertEqual(self.notifications(tid, ("blocked",)), [])

        self._cfg(merge_retry_minutes=0)                         # the window is spent
        self.cli("tick")
        show = self.events(tid)
        self.assertIn("[blocked", self.status(tid), show)
        self.assertIn("would overwrite (feature.txt)", show)
        self.assertEqual(before, self.git("rev-parse", "HEAD").stdout, "main must not move")
        self.assertEqual((self.repo / "feature.txt").read_text(), "edited by a human meanwhile\n")

    def test_an_untracked_file_in_the_way_is_a_busy_checkout_too(self):
        self._cfg(merge_retry_minutes=0)
        (self.repo / "feature.txt").write_text("not committed by anyone\n")
        tid = self.ticket()
        head = self.run_until(tid, ENDED)
        self.assertIn("[blocked", head, self.events(tid))
        self.assertIn("would overwrite", self.events(tid))
        self.assertEqual((self.repo / "feature.txt").read_text(), "not committed by anyone\n")


class NeverMergedIntoTest(BusyCheckoutCase):
    def test_another_branch_checked_out(self):
        self._cfg(merge_retry_minutes=0)
        tid = self.ticket()
        self.started(tid)
        _git(self.repo, "checkout", "-q", "-b", "someone-else")
        head = self.run_until(tid, ENDED)
        show = self.events(tid)
        self.assertIn("[blocked", head, show)
        self.assertIn("is on 'someone-else'", show)
        self.assertEqual(self.ahead(self.ticket_row(tid)["branch"]) > 0, True)
        self.assertNotIn(f"Merge ustabasi #{tid}", self.git("log", "--oneline", "--all").stdout)

    def test_a_merge_in_progress(self):
        self._cfg(merge_retry_minutes=0)
        _git(self.repo, "checkout", "-q", "-b", "side")
        self.commit("SIDE.md", "side\n", "side work")
        _git(self.repo, "checkout", "-q", "main")
        tid = self.ticket()
        self.started(tid)
        _git(self.repo, "merge", "--no-ff", "--no-commit", "side")    # a human, half way
        before = self.git("rev-parse", "HEAD").stdout
        head = self.run_until(tid, ENDED)
        show = self.events(tid)
        self.assertIn("[blocked", head, show)
        self.assertIn("in the middle of a merge", show)
        self.assertEqual(before, self.git("rev-parse", "HEAD").stdout)
        self.assertEqual(self.git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode, 0,
                         "the human's merge is still theirs to finish")
        self.assertFalse((self.repo / "feature.txt").exists())

    def test_a_rebase_in_progress(self):
        self._cfg(merge_retry_minutes=0)
        _git(self.repo, "checkout", "-q", "-b", "side")
        self.commit("README.md", "side says\n", "side readme")
        _git(self.repo, "checkout", "-q", "main")
        self.commit("README.md", "main says\n", "main readme")
        tid = self.ticket()
        self.started(tid)
        _git(self.repo, "checkout", "-q", "side")
        r = self.git("rebase", "main")                                  # stops on the conflict
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        head = self.run_until(tid, ENDED)
        show = self.events(tid)
        self.assertIn("[blocked", head, show)
        self.assertIn("merge skipped", show)
        self.assertNotIn(f"Merge ustabasi #{tid}", self.git("log", "--oneline", "--all").stdout)


class MergedByHandTest(BusyCheckoutCase):
    def depends_on(self, dep: int) -> int:
        spec = {"title": "On top", "repo": str(self.repo), "base_branch": "main", "depends_on": dep,
                "card": {"goal": "build on it", "done_criteria": ["feature.txt exists"],
                         "verify_cmd": "test -f feature.txt"}}
        p = self.tmp / "dep.json"
        p.write_text(json.dumps(spec))
        return int(self.cli("add", "--json", str(p)).split("#")[1].split()[0])

    def test_a_blocked_merge_done_by_hand_closes_the_ticket(self):
        tid, wt, branch = self.blocked_unmerged()
        child = self.depends_on(tid)
        self.cli("tick")
        self.assertIn("[blocked", self.status(tid), "not merged yet: stays blocked")
        self.assertIsNone(self.ticket_row(child)["worktree"], "the dependent still waits")

        # what the escalation tells the owner to do, done by the owner
        _git(self.repo, "checkout", "feature.txt")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "merge", "--no-ff", "--no-edit", branch)
        sha = self.short("HEAD")
        self.cli("tick")

        row = self.ticket_row(tid)
        show = self.events(tid)
        self.assertEqual(row["status"], "done", show)
        self.assertIn(f"merged by hand ({sha})", show)
        self.assertIsNone(row["escalation"])
        self.assert_cleaned(tid, wt, branch)
        self.assertIsNotNone(self.ticket_row(child)["worktree"], "the dependent started in the same pass")
        self.assertNotIn("waiting for", self.cli("ls", "--all"))

    def test_a_merge_in_the_checkout_wait_done_by_hand_closes_the_ticket(self):
        tid = self.ticket()
        self.started(tid)
        _git(self.repo, "checkout", "-q", "-b", "someone-else")
        head = self.run_until(tid, ["merge r", "[done", "[blocked", "[failed"])
        self.assertIn("[queued", head)
        row = self.ticket_row(tid)
        wt, branch = Path(row["worktree"]), row["branch"]

        # the human merges it into main from a second checkout and stays on their branch
        side = self.tmp / "side"
        _git(self.repo, "worktree", "add", "-q", str(side), "main")
        _git(side, "-c", "user.email=t@x", "-c", "user.name=t", "merge", "--no-ff", "--no-edit", branch)
        sha = self.short("main")
        _git(self.repo, "worktree", "remove", str(side))
        self.cli("tick")

        show = self.events(tid)
        self.assertEqual(self.ticket_row(tid)["status"], "done", show)
        self.assertIn(f"merged by hand ({sha})", show)
        self.assert_cleaned(tid, wt, branch)
        self.assertNotIn(f"Merge ustabasi #{tid}", self.git("log", "--oneline", "--all").stdout)

    def test_uncommitted_work_in_the_worktree_is_not_closed_away(self):
        tid, wt, branch = self.blocked_unmerged()
        _git(self.repo, "checkout", "feature.txt")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "merge", "--no-ff", "--no-edit", branch)
        (wt / "feature.txt").write_text("more work nobody committed\n")
        self.cli("tick")
        self.assertIn("[blocked", self.status(tid))
        self.assertTrue(wt.is_dir())


if __name__ == "__main__":
    unittest.main()
