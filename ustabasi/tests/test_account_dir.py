"""An account directory written with a "~" is the one in the home folder.

7 Dec 2026: config.json named the main account "~/.claude". A ticket moving back to it had
its session copied into a literal "~" folder under the supervisor's working directory,
Claude Code looked in the real ~/.claude, and every resume died with "No conversation
found" until the ticket failed.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401

from ustabasi import supervisor  # noqa: E402


class TildeTest(unittest.TestCase):
    def test_a_tilde_dir_is_expanded(self):
        cfg = {"claude_accounts": [{"name": "main", "dir": "~/.claude"}]}
        self.assertEqual(supervisor.accounts(cfg)[0]["dir"], str(Path.home() / ".claude"))


if __name__ == "__main__":
    unittest.main()
