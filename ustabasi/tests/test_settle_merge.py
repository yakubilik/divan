"""What the queue does about a merge of the base without an agent, and what it has read.

24 Dec 2026: 78 of 261 merges of navi's main conflicted, most of them over a number two branches
both took or a file a generator writes. A repo's `settle_merge` command does those in the
worktree. The other way round, two rules that contradict each other in different lines are no
conflict to git, so rules both sides changed get the merge-only round anyway.

Run: python3 -m unittest discover -s tests -p test_settle_merge.py -v
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_automerge import MergeRoundCase  # noqa: E402
from ustabasi import config, prompts, supervisor  # noqa: E402

#: Resolves the one conflict of these cases the way a repo's own script would.
SETTLE = "printf 'both\\n' > a.txt && git add a.txt && git commit -q --no-edit"


class SettleMergeTest(unittest.TestCase):
    """`_merge_base_into_branch` on a throwaway repo."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.events: list[str] = []
        for target, name, double in ((supervisor, "log", lambda _: None),
                                     (supervisor.db, "event", lambda *a: self.events.append(a[-1]))):
            patch = mock.patch.object(target, name, double)
            patch.start()
            self.addCleanup(patch.stop)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@x")
        self.git("config", "user.name", "t")
        self.commit("base", {"a.txt": "base\n", "AGENTS.md": "# Rules\n\n1\n\n\n\n\n\n2\n"})
        self.git("checkout", "-qb", "topic")
        self.t = {"id": 1, "round": 2, "repo": str(self.repo), "worktree": str(self.repo), "base_branch": "main",
                  "branch": "topic", "card": "{}", "merge_rounds": 0, "merge_base_sha": None}

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, message: str, files: dict[str, str]) -> None:
        for path, text in files.items():
            (self.repo / path).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def sides(self, ours: dict[str, str], theirs: dict[str, str]) -> str:
        """The branch's commit and then the base's; returns the branch's."""
        self.commit("ours", ours)
        self.git("checkout", "-q", "main")
        self.commit("theirs", theirs)
        self.git("checkout", "-q", "topic")
        return self.git("rev-parse", "HEAD")

    def merge(self, cmd: str | None = None) -> str | None:
        cfg = {**config.load(), "settle_merge": {str(self.repo): cmd} if cmd else {}}
        return supervisor._merge_base_into_branch(None, self.t, cfg)

    def assert_clean(self) -> None:
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_conflict_the_command_settles_needs_no_round(self):
        self.sides({"a.txt": "ours\n"}, {"a.txt": "theirs\n"})
        self.assertIsNone(self.merge(SETTLE + " && echo 'read a.txt:1'"))
        self.assertIn("read a.txt:1", self.events[0])
        self.assertEqual((self.repo / "a.txt").read_text(), "both\n")
        self.assertEqual(self.git("log", "--oneline", "HEAD..main"), "")
        self.assert_clean()

    def test_a_conflict_it_leaves_is_the_conflict_it_always_was(self):
        for cmd in (None, "printf 'half\n' > a.txt; touch b.txt; git add -A; exit 1", "true", "git merge --abort"):
            with self.subTest(cmd=cmd):
                self.git("checkout", "-qB", "topic", self.git("rev-list", "--max-parents=0", "HEAD"))
                self.git("branch", "-qf", "main", "topic")
                before = self.sides({"a.txt": "ours\n"}, {"a.txt": "theirs\n"})
                self.assertIn("merge blocked: main moved on and conflicts with the branch in a.txt",
                              self.merge(cmd))
                self.assertEqual(self.git("rev-parse", "HEAD"), before)
                self.assert_clean()

    def test_it_runs_after_a_clean_merge_too_and_knows_the_base(self):
        self.sides({"b.txt": "ours\n"}, {"c.txt": "theirs\n"})
        self.assertIsNone(self.merge("printf %s {base} > d.txt && git add d.txt && git commit -qm settled"))
        self.assertEqual((self.repo / "d.txt").read_text(), self.git("rev-parse", "main"))
        self.assertEqual(self.events, [])
        self.assert_clean()

    def test_a_clean_merge_it_breaks_stays_the_clean_merge(self):
        self.sides({"b.txt": "ours\n"}, {"c.txt": "theirs\n"})
        self.assertIsNone(self.merge("printf 'half\n' > a.txt; exit 1"))
        self.assertEqual((self.repo / "a.txt").read_text(), "base\n")
        self.assertEqual(self.git("log", "--oneline", "HEAD..main"), "")
        self.assert_clean()

    def test_one_that_hangs_is_stopped_with_what_it_started(self):
        before = self.sides({"a.txt": "ours\n"}, {"a.txt": "theirs\n"})
        with mock.patch.object(supervisor, "SETTLE_TIMEOUT", 1):
            self.assertIn("merge blocked", self.merge("sleep 300 & sleep 300"))
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assert_clean()

    def test_rules_both_sides_changed_get_a_round_though_git_merges_them(self):
        before = self.sides({"AGENTS.md": "# Rules\n\n1 always\n\n\n\n\n\n2\n"},
                            {"AGENTS.md": "# Rules\n\n1\n\n\n\n\n\n2 never\n"})
        outcome = self.merge()
        self.assertIn("changed the same rules as the branch", outcome)
        self.assertIn("AGENTS.md", outcome)
        self.assertTrue(supervisor._may_merge_round(self.t, outcome))
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        # ...the round is told which, and what holds when they contradict each other
        cfg = {**config.load(), "settle_merge": {str(self.repo): "settle {base}"}}
        p = supervisor._merge_round_prompt({**self.t, "title": "T"}, {"goal": "G"}, [], cfg)
        self.assertIn("Rules both sides changed", p)
        self.assertIn("  - AGENTS.md", p)
        self.assertIn("+1 always", p)
        self.assertIn("+2 never", p)
        self.assertIn("contradict each other are never both kept", p)
        self.assertIn("Then run `settle main`", p)

    def test_rules_are_no_reason_not_to_land(self):
        """The round for this base was had, or the rounds are spent: it is merged like anything."""
        self.sides({"AGENTS.md": "# Rules\n\n1 always\n\n\n\n\n\n2\n"},
                   {"AGENTS.md": "# Rules\n\n1\n\n\n\n\n\n2 never\n"})
        self.t.update(merge_rounds=1, merge_base_sha=self.git("rev-parse", "main"))
        self.assertIsNone(self.merge())
        self.assertEqual((self.repo / "AGENTS.md").read_text(), "# Rules\n\n1 always\n\n\n\n\n\n2 never\n")

    def test_a_round_for_rules_that_dies_leaves_the_merge_to_git(self):
        self.sides({"AGENTS.md": "# Rules\n\n1 always\n\n\n\n\n\n2\n"},
                   {"AGENTS.md": "# Rules\n\n1\n\n\n\n\n\n2 never\n"})
        subprocess.run(["git", "-C", str(self.repo), "merge", "-q", "--no-commit", "main"], capture_output=True)
        with mock.patch.object(supervisor.db, "update") as update:
            self.assertTrue(supervisor._merge_without_round(None, self.t, "it crashed"))
        self.assertEqual(update.call_args.kwargs["stage"], "merge")
        self.assertEqual(update.call_args.kwargs["merge_round"], 0)
        self.assert_clean()
        # merged by the round already, and nobody checked it: not this way
        self.git("merge", "-q", "--no-edit", "main")
        self.assertFalse(supervisor._merge_without_round(None, self.t, "it crashed"))

    def test_a_round_for_a_conflict_that_dies_is_the_owners(self):
        self.sides({"a.txt": "ours\n"}, {"a.txt": "theirs\n"})
        self.assertFalse(supervisor._merge_without_round(None, self.t, "it crashed"))

    def test_only_rule_files_count(self):
        for path, is_rule in (("AGENTS.md", True), ("apps/koy/AGENTS.md", True), ("CLAUDE.md", True),
                              (".claude/rules/web.md", True), (".claude/rules/a/b.md", True),
                              ("docs/AGENTS.md.txt", False), ("MYAGENTS.md", False), ("README.md", False)):
            self.assertEqual(bool(supervisor.RULE_FILES.search(path)), is_rule, path)

    def test_the_prompt_says_nothing_of_them_where_there_are_none(self):
        t = {"round": 4, "title": "T", "worktree": "/w", "branch": "b", "base_branch": "main"}
        p = prompts.merge_round_prompt(t, {"goal": "G"}, ["x.py"], "", "")
        self.assertNotIn("Rules both sides changed", p)
        self.assertNotIn("Then run", p)


class SettledTicketTest(MergeRoundCase):
    def test_a_ticket_whose_conflict_is_settled_lands_without_a_round(self):
        self._cfg(settle_merge={str(self.repo): "printf 'feature v1\\nboth\\n' > feature.txt && "
                                                "git add feature.txt && git commit -q --no-edit"})
        tid = self.ticket()
        self.conflict_on_base(tid)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid), "--events", "300")
        self.assertIn("[done", head, show)
        self.assertEqual(self.ticket_row(tid)["merge_rounds"], 0, show)
        self.assertEqual((self.repo / "feature.txt").read_text(), "feature v1\nboth\n")
        self.assertIn("re-running the check first", show)


if __name__ == "__main__":
    unittest.main()
