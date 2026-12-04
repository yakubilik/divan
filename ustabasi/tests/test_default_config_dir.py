"""A run on Claude Code's own account leaves CLAUDE_CONFIG_DIR unset.

4 Dec 2026: with no `claude_accounts` (or one naming ~/.claude) every run was started with
CLAUDE_CONFIG_DIR=~/.claude. Claude Code then reads ~/.claude/.claude.json and a Keychain
item keyed by that path, neither of which `claude /login` writes, so every worker failed to
sign in and the queue paused, while `claude` in a terminal was signed in.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401

from ustabasi import supervisor  # noqa: E402


class ConfigDirEnvTest(unittest.TestCase):
    def test_default_dir_is_left_unset(self):
        self.assertIsNone(supervisor.config_dir_env(str(Path.home() / ".claude")))
        self.assertIsNone(supervisor.config_dir_env("~/.claude"))

    def test_other_dir_is_passed(self):
        d = str(Path.home() / ".divan" / "accounts" / "claude-1")
        self.assertEqual(supervisor.config_dir_env(d), d)

    def test_wrapper_removes_a_null_variable(self):
        tmp = Path(tempfile.mkdtemp())
        out = tmp / "env.json"
        spec = {"argv": [sys.executable, "-c",
                         "import json,os,sys; json.dump(dict(os.environ), open(sys.argv[1], 'w'))", str(out)],
                "cwd": str(tmp), "env": {"CLAUDE_CONFIG_DIR": None, "USTABASI_ROLE": "worker"}}
        (tmp / "cmd.json").write_text(json.dumps(spec))
        env = {**os.environ, "CLAUDE_CONFIG_DIR": "/somewhere/else", "PYTHONPATH": str(ROOT)}
        subprocess.run([sys.executable, "-m", "ustabasi.wrap", str(tmp)], cwd=ROOT, env=env, timeout=60)
        seen = json.loads(out.read_text())
        self.assertNotIn("CLAUDE_CONFIG_DIR", seen)
        self.assertEqual(seen["USTABASI_ROLE"], "worker")


if __name__ == "__main__":
    unittest.main()
