"""Work left on a branch nobody will come back for has to be visible before it is deleted.

`clean` removes a worktree and keeps the branch on purpose — the commits are the work. The
cost of that choice is that the branch then appears nowhere: 8 of the first 43 tickets were
cancelled and four left commits behind, #5 sixteen of them, and nothing ever said so.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402


class OrphansTest(LoopCase):

    def _branches(self) -> list[str]:
        out = subprocess.run(["git", "-C", str(self.repo), "for-each-ref", "--format=%(refname:short)",
                              "refs/heads"], capture_output=True, text=True).stdout
        return out.split()

    def _abandoned(self) -> int:
        """A ticket cancelled with commits on its branch — the shape this is all about."""
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        # re-open it as cancelled, the way `ustabasi cancel` leaves a ticket that had worked
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET status='cancelled' WHERE id=?", (tid,))
        conn.commit()
        conn.close()
        # and undo the auto-merge, so the branch really is ahead of main
        subprocess.run(["git", "-C", str(self.repo), "reset", "--hard", "HEAD~1"],
                       capture_output=True)
        return tid

    def test_a_cancelled_ticket_with_commits_is_listed(self):
        tid = self._abandoned()
        out = self.cli("orphans")
        self.assertIn(f"#{tid}", out, out)
        self.assertIn("cancelled", out)
        self.assertIn("commit(s) on ustabasi/", out)
        self.assertIn("clean", out, "the listing does not say how to deal with what it found")

    def test_a_merged_done_ticket_is_not_listed(self):
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        out = self.cli("orphans")
        self.assertIn("nothing orphaned", out, out)

    def test_an_unmerged_branch_is_not_deleted_without_force(self):
        tid = self._abandoned()
        branch = self.ticket_row(tid)["branch"]
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "clean", str(tid), "--branch"],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--force", r.stdout + r.stderr)
        self.assertIn(branch, self._branches(), "an unmerged branch was deleted on one word")

    def test_force_deletes_it_and_says_what_was_lost(self):
        tid = self._abandoned()
        branch = self.ticket_row(tid)["branch"]
        out = self.cli("clean", str(tid), "--branch", "--force")
        self.assertIn("branch deleted", out)
        self.assertIn("unmerged", out, "deleting unmerged work said nothing about it")
        self.assertNotIn(branch, self._branches())
        self.assertIn("branch deleted", self.cli("show", str(tid), "--events", "60"))

    def test_without_the_flag_clean_still_keeps_the_branch(self):
        """`clean` by hand, on the kind of worktree the supervisor leaves standing: a ticket
        that is `done` without ever being merged (no merge right), so its commits are only
        on the branch."""
        self._cfg(default_allowed=[])
        tid = self.ticket()
        self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        row = self.ticket_row(tid)
        self.assertTrue(Path(row["worktree"]).is_dir())
        out = self.cli("clean", str(tid))
        self.assertIn("branch kept", out)
        self.assertFalse(Path(row["worktree"]).exists())
        self.assertIn(row["branch"], self._branches())


if __name__ == "__main__":
    unittest.main()
