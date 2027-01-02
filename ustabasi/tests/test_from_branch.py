"""Tickets started from a separate branch (`--from` and `--from-commit`).

A production request imports a colleague's prototype branch into the admin's
clone while the clone itself stays on `main`. Filing the ticket with `--from`
and `--from-commit` starts the worktree at that exact commit, includes the
prototype's commits in the verifier's diff against `main`, and merges the
verified work onto `main`. A missing or moved starting branch fails at once
instead of falling back to `HEAD`.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401
from test_loop import LoopCase, _git  # noqa: E402


class FromBranchTest(LoopCase):
    def test_from_branch_reviews_starting_commits_and_lands_on_main(self):
        # Build a request branch off main while leaving the checkout on main.
        _git(self.repo, "checkout", "-qb", "request/mira-20261206-101500-a1b2c3")
        (self.repo / "prototype.txt").write_text("draft from mira\n")
        _git(self.repo, "add", "prototype.txt")
        _git(self.repo, "-c", "user.email=m@x", "-c", "user.name=m", "commit", "-qm", "mira prototype")
        tip = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
        _git(self.repo, "checkout", "-q", "main")
        self.assertFalse((self.repo / "prototype.txt").exists())

        out = self.cli(
            "add", "--repo", str(self.repo),
            "--from", "request/mira-20261206-101500-a1b2c3",
            "--from-commit", tip,
            "--title", "Production request from mira: Dark mode",
            "--goal", "add feature.txt on top of the prototype",
            "--done", "feature.txt exists",
            "--done", "has a test",
            "--verify", "test -f prototype.txt && test -f feature.txt",
        )
        tid = int(out.split("#")[1].split()[0])
        self.assertEqual(self.ticket_row(tid)["base_branch"], "main")

        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[done", head, show)
        self.assertIn("merged into main", show)

        # Both the prototype file and the worker's file landed on main.
        self.assertEqual((self.repo / "prototype.txt").read_text(), "draft from mira\n")
        self.assertTrue((self.repo / "feature.txt").exists())

        # The verifier's diff was taken against main, so it included prototype.txt.
        v_prompts = list((self.state / "runs").glob(f"{tid}-*verifier*.prompt"))
        if not v_prompts:
            v_prompts = list((self.state / "runs").glob(f"{tid}-*/r*-verifier-*/prompt.txt"))
        self.assertTrue(v_prompts, f"verifier prompt not found under {list((self.state / 'runs').rglob('*'))}")
        v_text = v_prompts[-1].read_text()
        self.assertIn("prototype.txt", v_text)
        self.assertIn("draft from mira", v_text)

    def test_missing_or_moved_starting_branch_refuses_instead_of_using_head(self):
        # 1. Missing --from branch does not fall back to main.
        out = self.cli(
            "add", "--repo", str(self.repo),
            "--from", "request/gone-branch",
            "--title", "Missing start branch",
            "--goal", "add feature.txt",
            "--done", "feature.txt exists",
            "--verify", "true",
        )
        tid1 = int(out.split("#")[1].split()[0])
        head1 = self.run_until(tid1, ["[done", "[blocked", "[failed"])
        self.assertIn("[failed", head1)
        self.assertFalse((self.repo / "feature.txt").exists())

        # 2. Moved --from branch (commit mismatch) is refused too.
        _git(self.repo, "checkout", "-qb", "request/moved")
        (self.repo / "p.txt").write_text("v1\n")
        _git(self.repo, "add", "p.txt")
        _git(self.repo, "-c", "user.email=m@x", "-c", "user.name=m", "commit", "-qm", "v1")
        approved_sha = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                      capture_output=True, text=True, check=True).stdout.strip()
        (self.repo / "p.txt").write_text("v2\n")
        _git(self.repo, "-c", "user.email=m@x", "-c", "user.name=m", "commit", "-qam", "v2")
        _git(self.repo, "checkout", "-q", "main")

        out2 = self.cli(
            "add", "--repo", str(self.repo),
            "--from", "request/moved",
            "--from-commit", approved_sha,
            "--title", "Moved start branch",
            "--goal", "add feature.txt",
            "--done", "feature.txt exists",
            "--verify", "true",
        )
        tid2 = int(out2.split("#")[1].split()[0])
        head2 = self.run_until(tid2, ["[done", "[blocked", "[failed"])
        self.assertIn("[failed", head2)
        self.assertIn("not " + approved_sha[:12], self.ticket_row(tid2)["escalation"] or "")
