"""artifact_language / owner_language: what lands in git versus what reaches the phone.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import config, prompts, supervisor  # noqa: E402
from test_loop import LoopCase  # noqa: E402

TICKET = {"title": "Fake feature", "worktree": "/tmp/wt", "branch": "ustabasi/1-fake", "base_branch": "main",
          "round": 1}
CARD = {"goal": "add feature.txt", "done_criteria": ["feature.txt exists"], "verify_cmd": "test -f feature.txt"}


class DefaultsTest(unittest.TestCase):
    def test_missing_values_default_to_english(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_file = Path(d) / "config.json"
            cfg_file.write_text(json.dumps({"slots": 4, "divan_config": str(Path(d) / "none.toml")}))
            with mock.patch.object(config, "CONFIG_FILE", cfg_file):
                cfg = config.load()
        self.assertEqual(cfg["artifact_language"], "en")
        self.assertEqual(cfg["owner_language"], "en")

    def test_owner_language_falls_back_to_divans_own(self):
        with tempfile.TemporaryDirectory() as d:
            toml = Path(d) / "config.toml"
            toml.write_text('port = 8790\nlanguage = "tr"\n')
            cfg_file = Path(d) / "config.json"
            with mock.patch.object(config, "CONFIG_FILE", cfg_file):
                cfg_file.write_text(json.dumps({"divan_config": str(toml)}))
                self.assertEqual(config.load()["owner_language"], "tr")
                cfg_file.write_text(json.dumps({"divan_config": str(toml), "owner_language": "de"}))
                self.assertEqual(config.load()["owner_language"], "de")
                toml.write_text("language = [")          # unreadable: the default stands
                cfg_file.write_text(json.dumps({"divan_config": str(toml)}))
                self.assertEqual(config.load()["owner_language"], "en")

    def test_config_values_are_read(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_file = Path(d) / "config.json"
            cfg_file.write_text(json.dumps({"artifact_language": "de", "owner_language": "en"}))
            with mock.patch.object(config, "CONFIG_FILE", cfg_file):
                cfg = config.load()
        self.assertEqual((cfg["artifact_language"], cfg["owner_language"]), ("de", "en"))


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.cfg_file = Path(self.dir.name) / "config.json"
        patcher = mock.patch.object(config, "CONFIG_FILE", self.cfg_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.dir.cleanup)

    def test_asks_when_unset_and_writes_the_answer(self):
        self.cfg_file.write_text(json.dumps({"slots": 4}))
        out = io.StringIO()
        self.assertEqual(config.setup_artifact_language(io.StringIO("de\n"), out), "de")
        self.assertIn("Which language", out.getvalue())
        self.assertEqual(json.loads(self.cfg_file.read_text()), {"slots": 4, "artifact_language": "de"})

    def test_empty_answer_takes_the_default(self):
        config.setup_artifact_language(io.StringIO("\n"), io.StringIO())
        self.assertEqual(json.loads(self.cfg_file.read_text())["artifact_language"], "en")

    def test_asks_only_once(self):
        self.cfg_file.write_text(json.dumps({"artifact_language": "tr"}))
        out = io.StringIO()
        inp = io.StringIO("de\n")
        self.assertEqual(config.setup_artifact_language(inp, out), "tr")
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(inp.read(), "de\n")   # nothing was read
        self.assertEqual(json.loads(self.cfg_file.read_text())["artifact_language"], "tr")

    def test_setup_command_with_fake_stdin(self):
        self.cfg_file.write_text(json.dumps({"slots": 2}))
        env = {"USTABASI_CONFIG": str(self.cfg_file), "USTABASI_STATE_DIR": str(Path(self.dir.name) / "state"),
               "PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"}
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "setup"], cwd=ROOT, env=env,
                           input="fr\n", capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(self.cfg_file.read_text()), {"slots": 2, "artifact_language": "fr"})
        # a second run keeps the answer and does not ask
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "setup"], cwd=ROOT, env=env,
                           input="de\n", capture_output=True, text=True)
        self.assertNotIn("Which language", r.stderr)
        self.assertEqual(json.loads(self.cfg_file.read_text())["artifact_language"], "fr")


class WorkerPromptTest(unittest.TestCase):
    def test_worker_is_told_the_artifact_language(self):
        for code, name in (("en", "English"), ("de", "German")):
            p = prompts.worker_prompt(TICKET, CARD, [], artifact_language=code)
            self.assertIn(f"Write everything that lands in git in {name}: commit messages, code comments", p)

    def test_default_is_english(self):
        self.assertIn("lands in git in English", prompts.worker_prompt(TICKET, CARD, []))


class OwnerPromptTest(unittest.TestCase):
    def _all_owner_text(self, lang: str) -> str:
        return "\n".join([
            prompts.triage_prompt(TICKET, CARD, [], ["which token?"], "summary", owner_language=lang),
            json.dumps(prompts.triage_schema(lang)),
            prompts.ceiling_prompt(TICKET, CARD, [], {}, {}, 3, retry_used=False, owner_language=lang),
            json.dumps(prompts.ceiling_schema(lang)),
            prompts.plain_ask(lang),
            prompts.worker_prompt(TICKET, CARD, [], owner_language=lang),
        ])

    def test_owner_language_en_has_no_turkish(self):
        text = self._all_owner_text("en")
        self.assertNotIn("Turkish", text)
        self.assertIn("plain English", text)

    def test_owner_language_tr_still_asks_in_turkish(self):
        text = self._all_owner_text("tr")
        self.assertIn("plain Turkish", text)
        # the example of a choice stays English: no file here carries the owner's language
        self.assertIn("A or B?", text)
        self.assertIn("in Turkish", prompts.ceiling_prompt(TICKET, CARD, [], {}, {}, 3, retry_used=False, owner_language="tr"))


#: a title in the owner's language, as escapes
# audit: language-data — a title the language check must refuse has to be Turkish
TITLE_TR = "Giri\u015f"
# audit: end-language-data


class TitleLanguageTest(LoopCase):
    def add(self, title: str):
        p = self.tmp / "t.json"
        p.write_text(json.dumps({"title": title, "repo": str(self.repo), "base_branch": "main",
                                 "card": {"goal": "g", "done_criteria": ["c"]}}, ensure_ascii=False))
        return subprocess.run([sys.executable, "-m", "ustabasi.cli", "add", "--json", str(p)], cwd=ROOT,
                              env=self.env, capture_output=True, text=True)

    def test_english_artifacts_take_an_owner_language_title_and_keep_git_ascii(self):
        # written as escapes (scripts/audit.py): a dotted capital I and the six lowercase letters
        # audit: language-data — a title in the owner's language, which git must not carry
        title = "\u0130lk \u00e7\u011f\u0131\u00f6\u015f\u00fc ekran\u0131"
        # audit: end-language-data
        r = self.add(title)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"queued: {title}", r.stdout)
        conn = sqlite3.connect(self.state / "ustabasi.db")
        t = conn.execute("SELECT title, slug FROM tickets ORDER BY id DESC LIMIT 1").fetchone()
        conn.close()
        self.assertEqual(t, (title, "ilk-cgiosu-ekrani"))

    def test_edit_takes_an_owner_language_title_too(self):
        tid = self.ticket()
        env = {k: v for k, v in self.env.items() if k != "USTABASI_ROLE"}   # a session may not edit at all
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "edit", str(tid), "--title", TITLE_TR],
                           cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_merge_commit_names_the_workers_commit_not_the_title(self):
        git = lambda *a: subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@x", "-c", "user.name=t",
                                         *a], capture_output=True, text=True, check=True).stdout
        self.assertEqual(supervisor.merge_message(str(self.repo), "main", "main", 7), "Merge ustabasi #7")
        git("switch", "-qc", "ustabasi/7-x")
        for n in (1, 2):
            (self.repo / f"f{n}").write_text("x")
            git("add", "-A")
            git("commit", "-qm", f"Add file {n}")
        self.assertEqual(supervisor.merge_message(str(self.repo), "main", "ustabasi/7-x", 7),
                         "Merge ustabasi #7: Add file 1")


if __name__ == "__main__":
    unittest.main()
