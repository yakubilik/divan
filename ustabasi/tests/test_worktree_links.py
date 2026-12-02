"""A new worktree gets the main checkout's venvs and node_modules linked in, and loses the links
again without ever following one.

#138, #142 and #143 (Oct 2026) each failed the mechanical check with exit 127: the worktree had
no daemon/.venv312. The workers made one by hand or symlinked it, and some deleted the link
before reporting. config `worktree_links` now names what the supervisor links in itself.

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
from test_autoclean import ENDED, AutoCleanCase  # noqa: E402
from test_loop import _git  # noqa: E402
from ustabasi import config, prompts, supervisor  # noqa: E402

LINKS = ["daemon/.venv312", "app/node_modules", "web/node_modules"]


class LinksCase(AutoCleanCase):
    def setUp(self):
        super().setUp()
        # `.venv*` matches the link as well as the folder; `node_modules/` only matches a
        # folder, which is what the Divan repo's .gitignore says and what a link is not
        (self.repo / ".gitignore").write_text(".venv*\nnode_modules/\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "ignore")
        self.python = self.repo / "daemon" / ".venv312" / "bin" / "python"
        self.python.parent.mkdir(parents=True)
        self.python.write_text("#!/bin/sh\n")
        self.module = self.repo / "app" / "node_modules" / "left-pad" / "index.js"
        self.module.parent.mkdir(parents=True)
        self.module.write_text("module.exports = 1\n")
        # web/node_modules is deliberately missing from the main checkout
        self.cfg_links = {"worktree_links": {str(self.repo): LINKS}}
        self._cfg(**self.cfg_links)

    def bare_worktree(self, name: str = "wt-x") -> Path:
        wt = self.tmp / name
        _git(self.repo, "worktree", "add", "-q", "-b", name, str(wt), "main")
        return wt

    def assert_main_intact(self) -> None:
        self.assertTrue(self.python.is_file(), "the main checkout's venv was deleted through the link")
        self.assertTrue(self.module.is_file(), "the main checkout's node_modules was deleted through the link")


class LinkingTest(LinksCase):
    def test_existing_paths_are_linked_and_a_missing_one_is_skipped(self):
        wt = self.bare_worktree()
        said = supervisor._link_worktree(str(self.repo), str(wt), self.cfg_links)
        for rel in ("daemon/.venv312", "app/node_modules"):
            self.assertTrue((wt / rel).is_symlink(), said)
            self.assertEqual((wt / rel).resolve(), (self.repo / rel).resolve())
        self.assertTrue((wt / "daemon/.venv312/bin/python").is_file())
        self.assertFalse((wt / "web/node_modules").exists() or (wt / "web/node_modules").is_symlink())
        self.assertIn("link web/node_modules skipped: not in the main checkout", said)

    def test_the_links_never_show_in_git_status(self):
        wt = self.bare_worktree()
        supervisor._link_worktree(str(self.repo), str(wt), self.cfg_links)
        out = subprocess.run(["git", "-C", str(wt), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(out, "")
        main = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(main, "", "the main checkout must not change either")
        # the dir-only `node_modules/` pattern was covered by an exact local exclude
        exclude = (self.repo / ".git" / "info" / "exclude").read_text().splitlines()
        self.assertIn("/app/node_modules", exclude)
        self.assertNotIn("/daemon/.venv312", exclude, "already ignored as a link, nothing to add")
        # a second worktree does not add it twice
        supervisor._link_worktree(str(self.repo), str(self.bare_worktree("wt-y")), self.cfg_links)
        self.assertEqual((self.repo / ".git" / "info" / "exclude").read_text().splitlines().count("/app/node_modules"), 1)

    def test_a_path_git_does_not_ignore_is_refused(self):
        (self.repo / "data").mkdir()
        (self.repo / "data" / "x.txt").write_text("1\n")
        cfg = {"worktree_links": {str(self.repo): ["data", "README.md"]}}
        wt = self.bare_worktree()
        said = supervisor._link_worktree(str(self.repo), str(wt), cfg)
        self.assertFalse((wt / "data").exists() or (wt / "data").is_symlink())
        self.assertIn("link data refused: not gitignored, it would end up in a commit", said)
        # a tracked file is already in the worktree: never replaced by a link
        self.assertFalse((wt / "README.md").is_symlink())
        self.assertIn("link README.md skipped: the worktree already has it", said)
        self.assertNotIn("/data", (self.repo / ".git" / "info" / "exclude").read_text().splitlines())

    def test_other_repos_get_nothing(self):
        self.assertEqual(supervisor.worktree_links(str(self.tmp), self.cfg_links), [])
        self.assertEqual(supervisor._link_worktree(str(self.tmp), str(self.tmp / "nowhere"), self.cfg_links), [])

    def test_removal_unlinks_without_following(self):
        wt = self.bare_worktree()
        supervisor._link_worktree(str(self.repo), str(wt), self.cfg_links)
        supervisor.remove_worktree(str(self.repo), str(wt))
        self.assertFalse(wt.exists())
        self.assert_main_intact()

    def test_removal_puts_the_venvs_own_path_back(self):
        # night watch A67: uv run in a worktree wrote the worktree's path into the shared
        # venv's launchers; once the worktree was gone the main checkout's pytest was broken
        venv = self.repo / "daemon" / ".venv312"
        (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
        wt = self.bare_worktree()
        supervisor._link_worktree(str(self.repo), str(wt), self.cfg_links)
        through = str(wt / "daemon" / ".venv312")
        launcher = venv / "bin" / "pytest"
        launcher.write_text(f"#!{through}/bin/python\nimport pytest\n")
        activate = venv / "bin" / "activate"
        activate.write_text(f"VIRTUAL_ENV='{through}'\nexport VIRTUAL_ENV\n")
        untouched = venv / "bin" / "other"
        untouched.write_text("#!/usr/bin/env python3\n")
        supervisor.unlink_worktree_links(str(self.repo), str(wt), self.cfg_links)
        supervisor.remove_worktree(str(self.repo), str(wt))
        real = str(venv.resolve())
        self.assertEqual(launcher.read_text(), f"#!{real}/bin/python\nimport pytest\n")
        self.assertEqual(activate.read_text(), f"VIRTUAL_ENV='{real}'\nexport VIRTUAL_ENV\n")
        self.assertEqual(untouched.read_text(), "#!/usr/bin/env python3\n")
        self.assert_main_intact()

    def test_a_folder_that_is_not_a_venv_is_not_rewritten(self):
        wt = self.bare_worktree()
        supervisor._link_worktree(str(self.repo), str(wt), self.cfg_links)
        through = str(wt / "app" / "node_modules")
        bin_file = self.repo / "app" / "node_modules" / "bin" / "tool"
        bin_file.parent.mkdir(parents=True)
        bin_file.write_text(f"#!{through}/x\n")
        supervisor.unlink_worktree_links(str(self.repo), str(wt), self.cfg_links)
        self.assertEqual(bin_file.read_text(), f"#!{through}/x\n")


class SupervisorTest(LinksCase):
    def test_a_ticket_worktree_is_linked_and_says_what_was_skipped(self):
        tid = self.ticket()
        wt = self.started(tid)
        self.assertTrue((wt / "daemon/.venv312").is_symlink())
        self.assertTrue((wt / "app/node_modules").is_symlink())
        events = self.events(tid)
        self.assertIn("linked daemon/.venv312", events)
        self.assertIn("link web/node_modules skipped: not in the main checkout", events)
        self.assertIn("link web/node_modules skipped", (self.state / "supervisor.log").read_text())

    def test_clean_leaves_the_main_checkouts_venv(self):
        tid, wt, _ = self.blocked_unmerged()
        self.assertTrue((wt / "daemon/.venv312").is_symlink())
        self.cli("clean", str(tid))
        self.assertFalse(wt.exists())
        self.assert_main_intact()

    def test_auto_clean_after_a_merge_leaves_the_main_checkouts_venv(self):
        tid = self.ticket()
        wt = self.started(tid)
        self.assertTrue((wt / "daemon/.venv312").is_symlink())
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        self.assertFalse(wt.exists())
        self.assertTrue((self.repo / "feature.txt").exists(), "the links did not block the merge")
        self.assert_main_intact()

    def test_delete_leaves_the_main_checkouts_venv(self):
        tid, wt, _ = self.blocked_unmerged()
        self.assertTrue((wt / "daemon/.venv312").is_symlink())
        self.cli("delete", str(tid), "--force")
        self.assertFalse(wt.exists())
        self.assert_main_intact()


class ConfigAndPromptTest(unittest.TestCase):
    def test_divan_entry(self):
        from isolate import DIVAN_CHECKOUT, example_config
        self.assertEqual(config.DEFAULTS["worktree_links"], {}, "a link list is a machine's own")
        rac = str(DIVAN_CHECKOUT)
        self.assertEqual(example_config()["worktree_links"][rac],
                         ["daemon/.venv312", "app/node_modules", "web/node_modules"])

    def test_worker_prompt_says_the_links_are_not_its_to_delete(self):
        t = {"id": 1, "title": "x", "repo": "/r", "worktree": "/w", "branch": "b", "base_branch": "main",
             "round": 1}
        text = prompts.worker_prompt(t, {"goal": "g", "done_criteria": ["c"]}, [])
        self.assertIn("symlinks the supervisor made", text)
        self.assertIn("never delete", text)


if __name__ == "__main__":
    unittest.main()
