"""A ticket whose base is a remote branch lands by a push, never through the main checkout.

PR #100 (6 Dec 2026) files a ticket without --base on what the checkout's main follows,
`origin/main`. `_merge` then refused every one of them ("is on 'main', not 'origin/main'"),
the held-checkout push told the owner the checkout was on another branch, and #22 and #11
were landed by hand. Now the fresh remote branch is merged into the ticket branch in the
worktree, the check runs again when that moved anything, and the verified head is pushed to
the remote as a fast-forward. The checkout's updater moves the live checkout from there.

The repo here is a clone of a bare remote, checked out on main, with somebody else's work
in it (an unstaged edit and a staged file) that nothing may touch. A second clone plays the
person who pushes to the remote while the ticket runs. Same harness as test_loop (the fake
`claude` in tests/fakebin), one tick at a time.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_autoclean import ENDED  # noqa: E402
from test_held_checkout import HeldCheckoutCase  # noqa: E402
from test_loop import _git  # noqa: E402
from ustabasi import supervisor  # noqa: E402

GIT = ["git", "-c", "user.email=t@x", "-c", "user.name=t"]


class RemoteBaseCase(HeldCheckoutCase):
    def setUp(self):
        super().setUp()
        self.remote = self.tmp / "remote.git"
        _git(self.tmp, "clone", "-q", "--bare", str(self.repo), str(self.remote))
        shutil.rmtree(self.repo)
        _git(self.tmp, "clone", "-q", str(self.remote), str(self.repo))
        self.other = self.tmp / "other"
        _git(self.tmp, "clone", "-q", str(self.remote), str(self.other))
        # what the live checkout usually looks like: a file of the remote's that the ticket
        # rewrites, edited and not committed, and a new file staged by somebody mid-commit
        self.push_from_other("feature.txt", "feature v0\n", "feature v0")
        _git(self.repo, "pull", "-q", "--ff-only")
        (self.repo / "feature.txt").write_text("a chat is editing this right now\n")
        (self.repo / "staged.txt").write_text("staged by a chat, not committed\n")
        _git(self.repo, "add", "staged.txt")
        (self.repo / "scratch.txt").write_text("untracked\n")

    # ------------------------------------------------------------------ helpers

    def push_from_other(self, path: str, text: str, msg: str) -> str:
        """Somebody else ships a commit to the remote. Returns its sha."""
        _git(self.other, "pull", "-q", "--ff-only")
        (self.other / path).write_text(text)
        _git(self.other, "add", "-A")
        subprocess.run(GIT + ["-C", str(self.other), "commit", "-qm", msg], check=True, capture_output=True)
        _git(self.other, "push", "-q", "origin", "HEAD:main")
        return self.remote_head()

    def remote_git(self, *a: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "--git-dir", str(self.remote), *a], capture_output=True, text=True)

    def remote_head(self) -> str:
        return self.remote_git("rev-parse", "refs/heads/main").stdout.strip()

    def on_remote(self, rev: str) -> bool:
        """Is `rev` in the history of the remote's main?"""
        return self.remote_git("merge-base", "--is-ancestor", rev, "refs/heads/main").returncode == 0

    def remote_ticket(self, **card) -> int:
        """A ticket filed the way `add` files one without --base: on what main follows."""
        spec = {"title": "Fake feature", "repo": str(self.repo),
                "card": {"goal": "add feature.txt", "done_criteria": ["feature.txt exists", "has a test"],
                         "verify_cmd": "test -f feature.txt", **card}}
        p = self.tmp / "t.json"
        p.write_text(json.dumps(spec))
        tid = int(self.cli("add", "--json", str(p)).split("#")[1].split()[0])
        self.assertEqual(self.ticket_row(tid)["base_branch"], "origin/main")
        return tid

    def checkout_state(self) -> dict:
        """Everything about the main checkout a merge into it would change."""
        files = {}
        for f in sorted(self.repo.rglob("*")):
            if ".git" not in f.relative_to(self.repo).parts and f.is_file():
                files[str(f.relative_to(self.repo))] = f.read_bytes()
        return {
            "HEAD": self.git("symbolic-ref", "-q", "HEAD").stdout,
            "head sha": self.git("rev-parse", "HEAD").stdout,
            # the ticket's own branch lives in the same repo, as for any ticket; the
            # checkout's branches are every other one
            "local branches": [l for l in self.git("for-each-ref", "refs/heads").stdout.splitlines()
                               if "refs/heads/ustabasi/" not in l],
            "index": self.git("ls-files", "--stage").stdout,
            "staged": self.git("diff", "--cached", "--name-status").stdout,
            "status": self.git("status", "--porcelain", "--untracked-files=all").stdout,
            "files": files,
            "operation": [m for m in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge")
                          if (self.repo / ".git" / m).exists()],
            "stash": self.git("stash", "list").stdout,
        }

    def merge_events(self, tid: int) -> list[str]:
        """The ticket's merge events in full, in order (`show` shortens a long one)."""
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = conn.execute("SELECT msg FROM events WHERE ticket_id=? AND kind='merge' ORDER BY id", (tid,))
        out = [r[0] for r in rows]
        conn.close()
        return out

    def check_runs(self, tid: int, rnd: int) -> list[Path]:
        return sorted((self.state / "runs").glob(f"{tid}-*/r{rnd}-check-*"))

    def assert_landed(self, tid: int) -> str:
        """Done, with the ticket's own verified head as the remote's main."""
        row, show = self.ticket_row(tid), self.events(tid)
        self.assertEqual(row["status"], "done", show)
        tip = self.git("rev-parse", row["branch"]).stdout.strip()
        self.assertEqual(self.remote_head(), tip, "the remote's main is the verified head")
        self.assertIn("feature.txt", self.remote_git("ls-tree", "--name-only", "main").stdout)
        self.assertIn("test_feature.txt", self.remote_git("ls-tree", "--name-only", "main").stdout)
        # the push moved the repo's own idea of origin/main too: nothing waits on a fetch
        self.assertEqual(self.git("rev-parse", "origin/main").stdout.strip(), tip)
        self.assertIn("merged into origin/main (", show)
        self.assertIn("pushed to origin as a fast-forward", show)
        self.assertEqual(self.repo_pushes(), [], "nothing about a held checkout")
        return show


class LandsOnTheRemoteTest(RemoteBaseCase):
    def test_a_remote_base_ticket_is_pushed_and_the_checkout_is_untouched(self):
        """Criterion 1: done, its commits on the remote branch, the checkout as it was."""
        before = self.checkout_state()
        start = self.remote_head()
        tid = self.remote_ticket()
        wt = self.started(tid)
        branch = self.ticket_row(tid)["branch"]
        head = self.run_until(tid, ENDED)
        self.assertIn("[done", head, self.events(tid))
        show = self.assert_landed(tid)

        # a fast-forward: what was there is still there, under the ticket's commits
        self.assertTrue(self.on_remote(start))
        self.assertEqual(self.remote_git("rev-list", "--count", f"{start}..main").stdout.strip(),
                         self.git("rev-list", "--count", f"{start}..{branch}").stdout.strip())
        self.assertNotIn("merge held", show, "a branch up to date with the remote needs no second check")
        self.assertEqual(len(self.check_runs(tid, self.ticket_row(tid)["round"])), 1, show)

        # the main checkout: same branch, same commit, same index, same files, nothing begun
        self.assertEqual(self.checkout_state(), before)
        self.assertEqual((self.repo / "feature.txt").read_text(), "a chat is editing this right now\n")
        self.assertNotIn("Merge ustabasi", self.git("log", "--oneline", "-3").stdout)

        # what follows a merge still follows it: the done message, the worktree gone, branch kept
        self.assert_cleaned(tid, wt, branch)
        done = self.notifications(tid, ("done",))
        self.assertEqual(len(done), 1)
        self.assertIn("🔀 merged into origin/main (", done[0]["text"])
        self.assertEqual(self.notifications(tid, ("blocked", "reminder", "last_call")), [])

    def test_a_checkout_on_another_branch_does_not_hold_it(self):
        """Criterion 3: a remote base is not waiting on the checkout, so no push says it is
        on another branch, and the ticket is not held at all."""
        self._cfg(merge_retry_minutes=0)
        _git(self.repo, "checkout", "-q", "-b", "someone-else")
        before = self.checkout_state()
        tid = self.remote_ticket()
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        show = self.assert_landed(tid)
        for _ in range(2):
            self.cli("tick")
        self.assertEqual(self.repo_pushes(), [])
        self.assertNotIn("is on '", show)
        self.assertNotIn("another branch", show)
        self.assertNotIn("checkout busy", show)
        row = self.ticket_row(tid)
        self.assertIsNone(row["checkout_held"])
        self.assertIsNone(row["escalation"])
        self.assertEqual(self.checkout_state(), before)
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD").stdout.strip(), "someone-else")

    def test_a_ticket_held_by_the_old_refusal_lands_by_itself(self):
        """#22 and #11 sat blocked on "is on 'main', not 'origin/main'". A ticket left like that
        is retried every tick, and the next one now lands it without a word to the owner."""
        tid = self.remote_ticket(allowed=["no-merge"])
        self.assertIn("[done", self.run_until(tid, ENDED))
        row = self.ticket_row(tid)
        self.assertTrue(Path(row["worktree"]).is_dir(), "an unmerged branch keeps its worktree")
        before = self.checkout_state()
        card = json.loads(row["card"])
        card["allowed"] = []
        outcome = f"merge skipped: {self.repo} is on 'main', not 'origin/main'"
        self.set_row(tid, status="blocked", card=json.dumps(card), checkout_held=time.time(),
                     escalation=f"{supervisor.MERGE_ESCALATION_HEAD} — 2 commit(s) on {row['branch']} — "
                                f"but it never reached origin/main: {outcome}.")
        self.cli("tick")
        show = self.assert_landed(tid)
        self.assertIn("checkout free again: merged by itself", show)
        row = self.ticket_row(tid)
        self.assertIsNone(row["checkout_held"])
        self.assertIsNone(row["escalation"])
        self.assertEqual(self.checkout_state(), before)


class RemoteMovedTest(RemoteBaseCase):
    def test_a_remote_that_moved_while_the_ticket_ran_is_merged_in_and_checked_again(self):
        """The base check, for a remote base: the fetched head goes into the branch in the
        worktree and the check runs on the combined tree before anything is pushed."""
        before = self.checkout_state()
        tid = self.remote_ticket()
        self.started(tid)
        theirs = self.push_from_other("OTHER.md", "someone else shipped this\n", "unrelated work")
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        show = self.assert_landed(tid)
        self.assertTrue(self.on_remote(theirs), "their commit is still on the remote: nothing was forced")
        self.assertIn("OTHER.md", self.remote_git("ls-tree", "--name-only", "main").stdout)
        self.assertLess(show.index("merge held: origin/main merged into the branch"),
                        show.index("verify_cmd passed with origin/main merged in"))
        self.assertLess(show.index("verify_cmd passed with origin/main merged in"),
                        show.index("merged into origin/main ("))
        self.assertEqual(len(self.check_runs(tid, self.ticket_row(tid)["round"])), 2, show)
        self.assertEqual(self.checkout_state(), before)

    def test_a_push_refused_because_the_remote_moved_is_merged_checked_and_pushed_again(self):
        """Criterion 2: the remote moves between the fetch and the push. The push is refused as
        not a fast-forward, nothing forces it: the new head is merged into the branch, the
        check runs again, and only then does the ticket land."""
        before = self.checkout_state()
        # their commit is ready in the other clone; the remote gets it the moment the queue's
        # fetch has read the remote's main, so the push right after it is the one that is late
        (self.other / "INTRUDER.md").write_text("pushed while the queue was pushing\n")
        _git(self.other, "add", "-A")
        subprocess.run(GIT + ["-C", str(self.other), "commit", "-qm", "theirs"], check=True, capture_output=True)
        theirs = self.git("-C", str(self.other), "rev-parse", "HEAD").stdout.strip()
        armed = self.tmp / "ARMED"
        armed.write_text("once\n")
        wrapper = self.tmp / "upload-pack"
        wrapper.write_text(
            "#!/bin/sh\n"
            'git upload-pack "$@"\n'
            "rc=$?\n"
            f'if [ -f "{armed}" ]; then\n'
            f'  rm -f "{armed}"\n'
            f'  git -C "{self.other}" push -q origin HEAD:main </dev/null >/dev/null 2>&1\n'
            "fi\n"
            "exit $rc\n")
        wrapper.chmod(0o755)
        _git(self.repo, "config", "remote.origin.uploadpack", str(wrapper))

        tid = self.remote_ticket()
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        self.assertFalse(armed.exists(), "the remote never moved: the case did not test anything")
        show = self.assert_landed(tid)

        # refused as not a fast-forward, then merged into the branch, and only then pushed
        merges = self.merge_events(tid)
        self.assertEqual(len(merges), 3, merges)
        refused, held, landed = merges
        self.assertRegex(refused, r"^push to origin/main refused, origin/main moved on meanwhile "
                                  r"\(! \[rejected\] [0-9a-f]+ -> main \((fetch first|non-fast-forward)\)\); "
                                  r"merging it in again, never forcing$")
        self.assertTrue(held.startswith("merge held: origin/main merged into the branch"), held)
        self.assertTrue(landed.startswith("merged into origin/main ("), landed)
        self.assertTrue(self.on_remote(theirs), "their commit survived: the push was never forced")
        self.assertIn("INTRUDER.md", self.remote_git("ls-tree", "--name-only", "main").stdout)
        # and the check ran between the two: refused, merged, checked, pushed
        order = [show.index("push to origin/main refused"), show.index("merge held: origin/main merged into the branch"),
                 show.index("verify_cmd passed with origin/main merged in"), show.index("merged into origin/main (")]
        self.assertEqual(order, sorted(order), show)
        self.assertEqual(len(self.check_runs(tid, self.ticket_row(tid)["round"])), 2, show)
        self.assertEqual(show.count("merged into origin/main ("), 1)
        self.assertEqual(self.checkout_state(), before)


class RefusedTest(RemoteBaseCase):
    def test_a_remote_that_refuses_for_its_own_reason_is_an_ordinary_merge_block(self):
        """A push the remote declines while it has not moved: no retry, no force, no
        held-checkout push. The owner hears it as a merge block, with a way out by hand that
        works in the worktree and never in the main checkout."""
        self._cfg(merge_retry_minutes=0)
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'main is frozen today' >&2\nexit 1\n")
        hook.chmod(0o755)
        self.remote_git("config", "core.hooksPath", str(self.remote / "hooks"))
        start, before = self.remote_head(), self.checkout_state()
        tid = self.remote_ticket()
        head = self.run_until(tid, ENDED)
        row, show = self.ticket_row(tid), self.events(tid)
        self.assertIn("[blocked", head, show)
        self.assertIn("origin refused the push", show)
        self.assertIn("main is frozen today", show)
        self.assertNotIn("moved on meanwhile", show)
        self.assertEqual(self.remote_head(), start, "the remote is where it was")
        self.assertEqual(self.repo_pushes(), [])
        self.assertIsNone(row["checkout_held"])
        wt = row["worktree"]
        self.assertTrue(Path(wt).is_dir(), "work that never reached its base keeps its worktree")
        self.assertIn(f"git -C {wt} pull --no-rebase origin main && git -C {wt} push origin HEAD:main",
                      row["escalation"])
        self.assertNotIn(f"git -C {self.repo} merge", row["escalation"])
        self.assertEqual(self.checkout_state(), before)

    def test_a_file_left_outside_commits_is_not_pushed_without_it(self):
        self._cfg(merge_retry_minutes=0)
        start = self.remote_head()
        tid = self.remote_ticket(goal="add feature.txt FAKE_FILE=feature.txt FAKE_LOOSE=helper.py",
                                 verify_cmd="test -f feature.txt && test -f helper.py")
        head = self.run_until(tid, ENDED)
        row, show = self.ticket_row(tid), self.events(tid)
        self.assertIn("[blocked", head, show)
        self.assertIn("worker left work outside commits: helper.py", show)
        self.assertEqual(self.remote_head(), start, "nothing was pushed")
        self.assertTrue((Path(row["worktree"]) / "helper.py").exists())

    def test_a_pre_push_hook_that_refuses_is_told_in_its_own_words(self):
        """Divan's checkout runs scripts/hooks/pre-push on every push, the queue's included,
        and a red scan refuses it before the remote hears anything. What the hook printed is
        what the owner needs, not git's "failed to push some refs"."""
        hooks = self.tmp / "hooks"
        hooks.mkdir()
        (hooks / "pre-push").write_text("#!/bin/sh\necho 'pre-push: the scan found a personal path' >&2\nexit 1\n")
        (hooks / "pre-push").chmod(0o755)
        _git(self.repo, "config", "core.hooksPath", str(hooks))
        start, before = self.remote_head(), self.checkout_state()
        tid = self.remote_ticket()
        self.assertIn("[blocked", self.run_until(tid, ENDED), self.events(tid))
        refused = [m for m in self.merge_events(tid) if "refused the push" in m]
        self.assertEqual(len(refused), 1, self.merge_events(tid))
        self.assertIn("pre-push: the scan found a personal path", refused[0])
        self.assertNotIn("hint:", refused[0])
        self.assertIn("the scan found a personal path", self.ticket_row(tid)["escalation"])
        self.assertEqual(self.remote_head(), start)
        self.assertEqual(self.repo_pushes(), [])
        self.assertEqual(self.checkout_state(), before)


class OfflineMergeTest(RemoteBaseCase):
    def test_a_merge_that_cannot_reach_the_remote_offline_waits_for_the_network(self):
        """14 Dec 2026: #183 went blocked on "Could not resolve host: github.com" and waited
        three hours for a person. Offline, the finished ticket waits in the merge stage and
        lands by itself on the first tick the network is back."""
        helper = self.tmp / "bin" / "git-remote-offline"
        helper.parent.mkdir()
        helper.write_text("#!/bin/sh\necho \"fatal: unable to access 'https://github.com/x.git/': "
                          "Could not resolve host: github.com\" >&2\nexit 128\n")
        helper.chmod(0o755)
        down = {**self.env, "PATH": f"{helper.parent}:{self.env['PATH']}", "USTABASI_FAKE_NET": "down"}
        _git(self.repo, "remote", "set-url", "origin", "offline::x")
        tid = self.remote_ticket()
        for _ in range(30):
            self.tick_and_settle(tid, env=down)
            row = self.ticket_row(tid)
            if (row["status"], row["stage"]) == ("queued", "merge"):
                break
        else:
            self.fail(self.events(tid))
        for _ in range(2):
            self.tick_and_settle(tid, env=down)
        row, show = self.ticket_row(tid), self.events(tid)
        self.assertEqual((row["status"], row["stage"]), ("queued", "merge"), show)
        self.assertFalse(row["escalation"])
        conn = sqlite3.connect(self.state / "ustabasi.db")
        waits = conn.execute("SELECT msg FROM events WHERE ticket_id=? AND kind='network'", (tid,)).fetchall()
        conn.close()
        self.assertEqual(len(waits), 1, show)
        self.assertIn("Could not resolve host", waits[0][0])
        self.assertEqual(self.notifications(tid, ("done", "blocked", "failed")), [])

        _git(self.repo, "remote", "set-url", "origin", str(self.remote))
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        self.assert_landed(tid)
        done = self.notifications(tid, ("done",))
        self.assertEqual(len(done), 1)
        self.assertIn("the network was down", done[0]["text"])


class RemoteBaseNameTest(unittest.TestCase):
    """Which bases are remote ones. Plain git, no queue."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-remote-name-"))
        self.repo = self.tmp / "repo"
        _git(self.tmp, "init", "-q", "-b", "main", str(self.repo))
        subprocess.run(GIT + ["-C", str(self.repo), "commit", "-q", "--allow-empty", "-m", "x"],
                       check=True, capture_output=True)
        _git(self.repo, "remote", "add", "origin", str(self.tmp / "nowhere.git"))
        _git(self.repo, "remote", "add", "up/stream", str(self.tmp / "elsewhere.git"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_names(self):
        rb = lambda base: supervisor.remote_base(str(self.repo), base)  # noqa: E731
        self.assertIsNone(rb("main"))
        self.assertEqual(rb("origin/main"), ("origin", "main"))
        self.assertEqual(rb("origin/feature/x"), ("origin", "feature/x"))
        self.assertEqual(rb("up/stream/main"), ("up/stream", "main"))
        self.assertIsNone(rb("nowhere/main"), "not a remote of this repo")
        self.assertIsNone(rb("origin/"))
        _git(self.repo, "branch", "origin/local")
        self.assertIsNone(rb("origin/local"), "a local branch of that name is what git means by it")

    def test_a_local_base_keeps_the_hand_merge_it_always_had(self):
        t = {"repo": str(self.repo), "base_branch": "main", "branch": "ustabasi/1-x", "worktree": "/wt"}
        self.assertEqual(supervisor._hand_merge_cmd(t), f"git -C {self.repo} merge --no-ff ustabasi/1-x")
        t = {**t, "base_branch": "origin/main"}
        self.assertEqual(supervisor._hand_merge_cmd(t),
                         "git -C /wt pull --no-rebase origin main && git -C /wt push origin HEAD:main")
        t = {**t, "worktree": None}
        self.assertEqual(supervisor._hand_merge_cmd(t), f"git -C {self.repo} push origin ustabasi/1-x:main")


if __name__ == "__main__":
    unittest.main()
