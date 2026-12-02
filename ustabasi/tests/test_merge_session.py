"""The merge-only round runs in a fresh, small session of its own.

Night watch A46 (19 Oct 2026): the round used to `--resume` the ticket's own session, and on a
content ticket that is 100M+ tokens of cache: #376's merge rounds were 8-12 turns each and still
added ~$10 apiece on a paid account, all of it to resolve the same four files. Now it starts a
new session whose prompt carries the conflict, and the ticket's own session is left for the
rounds (and `ustabasi attach`) that need its history. `merge_round_fresh_session: false` brings
the resume back.

Same harness as test_automerge (the fake `claude` in tests/fakebin).

Run: python3 -m unittest discover -s tests -p test_merge_session.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_automerge import CONFLICT, MergeRoundCase  # noqa: E402
from ustabasi import prompts, supervisor  # noqa: E402


def _flag(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


class FreshMergeSessionTest(MergeRoundCase):
    def merge_round_cmd(self, tid: int, rnd: int = 3) -> dict:
        runs = sorted((self.state / "runs").glob(f"{tid}-*/r{rnd}-worker-*/cmd.json"))
        self.assertTrue(runs, f"no round-{rnd} worker run for #{tid}")
        return json.loads(runs[-1].read_text())

    def test_the_merge_round_starts_a_new_session_with_the_conflict_in_its_prompt(self):
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix"}
        tid = self.ticket()
        self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)
        row = self.ticket_row(tid)

        # the round before it was the worker's own session, resumed
        r2 = self.merge_round_cmd(tid, 2)["argv"]
        own = _flag(r2, "--resume")
        self.assertTrue(own, r2)

        # 1. the merge-only round: a brand-new session, no --resume
        argv = self.merge_round_cmd(tid, 3)["argv"]
        self.assertNotIn("--resume", argv)
        fresh = _flag(argv, "--session-id")
        self.assertTrue(fresh, argv)
        self.assertNotEqual(fresh, own)

        # ...whose prompt carries what it needs and none of the resume framing
        prompt = (self.state / "runs" / f"{tid}-r3-worker.prompt").read_text()
        self.assertNotIn("[SAME SESSION", prompt)
        self.assertIn("Title: Fake feature", prompt)
        self.assertIn("add feature.txt", prompt)                  # the goal
        self.assertIn(f"Branch: {row['branch']}", prompt)
        self.assertIn("Conflicting files:\n  - feature.txt", prompt)
        self.assertIn("git diff of main since the merge base", prompt)
        self.assertIn(f"git diff of {row['branch']} since the merge base", prompt)
        self.assertIn("+" + CONFLICT.strip(), prompt)             # main's side of the conflict
        self.assertIn("+feature v1", prompt)                      # the branch's side
        self.assertIn("git merge --no-ff main", prompt)
        self.assertIn("`test -f feature.txt`", prompt)           # re-run verify_cmd
        self.assertIn("merge-only round in a fresh session", show)

        # 2. the ticket's own session is untouched: a later round or `attach` resumes it
        self.assertEqual(row["session_id"], own)
        self.assertEqual(row["session_account"], self.merge_round_cmd(tid, 2)["env"]["USTABASI_ACCOUNT"])
        self.assertIn(f"claude --resume {own}", self.cli("attach", str(tid)))

    def test_a_fresh_round_that_gives_up_takes_the_merge_round_failure_path(self):
        env = {**self.env, "FAKE_WORKER_MODE": "merge_blocked"}
        tid = self.ticket()
        human = self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[blocked", head)
        self.assertNotIn("--resume", self.merge_round_cmd(tid, 3)["argv"])
        row = self.ticket_row(tid)
        self.assertIn("stopped without landing the merge", row["escalation"])   # _merge_round_failed
        self.assertIn("already tried", row["escalation"])
        self.assertEqual(row["merge_round"], 0)
        self.assertEqual(human, self.base_sha())

    def test_knob_off_resumes_the_ticket_session_as_before(self):
        self._cfg(merge_round_fresh_session=False)
        env = {**self.env, "FAKE_WORKER_MODE": "merge_fix"}
        tid = self.ticket()
        self.conflict_on_base(tid, env=env)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[done", head)
        own = self.ticket_row(tid)["session_id"]
        argv = self.merge_round_cmd(tid, 3)["argv"]
        self.assertEqual(_flag(argv, "--resume"), own, argv)
        prompt = (self.state / "runs" / f"{tid}-r3-worker.prompt").read_text()
        self.assertTrue(prompt.startswith("[SAME SESSION, CONTINUED]"), prompt[:200])
        self.assertNotIn("Conflicting files:", prompt)


class ConflictFilesTest(unittest.TestCase):
    """`_conflict_files` against a throwaway repo, without touching its worktree."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        g = ["git", "-C", str(self.tmp), "-c", "user.email=t@x", "-c", "user.name=t"]
        self.g = g
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.tmp)], check=True)
        for name in ("a.txt", "b.txt", "c.txt"):
            (self.tmp / name).write_text("base\n")
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", "base"], check=True)
        subprocess.run(g + ["checkout", "-qb", "topic"], check=True)
        (self.tmp / "a.txt").write_text("topic\n")
        (self.tmp / "b.txt").write_text("topic\n")
        subprocess.run(g + ["commit", "-qam", "topic"], check=True)
        subprocess.run(g + ["checkout", "-q", "main"], check=True)
        (self.tmp / "a.txt").write_text("main\n")
        (self.tmp / "c.txt").write_text("main\n")
        subprocess.run(g + ["commit", "-qam", "main"], check=True)
        subprocess.run(g + ["checkout", "-q", "topic"], check=True)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_only_the_conflicting_file_and_the_worktree_is_left_alone(self):
        self.assertEqual(supervisor._conflict_files(str(self.tmp), "main"), ["a.txt"])
        status = subprocess.run(self.g + ["status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(status, "")

    def test_the_prompt_template_lists_files_and_both_diffs(self):
        t = {"round": 4, "title": "T", "worktree": "/w", "branch": "b", "base_branch": "main"}
        p = prompts.merge_round_prompt(t, {"goal": "G", "verify_cmd": "make test"}, ["x.py", "y.py"],
                                       "BASE-DIFF", "BRANCH-DIFF", "note text")
        for s in ("Title: T", "G", "Branch: b", "  - x.py\n  - y.py", "BASE-DIFF", "BRANCH-DIFF",
                  "note text", "git merge --no-ff main", "`make test`", "merge-only round 4"):
            self.assertIn(s, p)


if __name__ == "__main__":
    unittest.main()
