"""An account Divan manages is found by its label, not by an id Divan may have dropped.

25 Nov 2026: config.json still named work and spare by directories Divan had replaced
when the accounts were re-added (claude-000002, claude-000003), so the queue would have run
them on dead sign-ins. Accounts now carry a Divan `label` and get today's home for it.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401

from ustabasi import config, supervisor  # noqa: E402

HELPER = Path(config.DEFAULTS["divan_accounts_py"])


@unittest.skipUnless(HELPER.is_file(), "disk-cleaner's accounts.py is not on this machine")
class LabelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "claude-new"
        self.home.mkdir()
        (self.tmp / "config.toml").write_text(
            f'[accounts.claude-new]\nprovider = "claude"\nlabel = "spare"\nhome = "{self.home}"\n')
        self.cfg = {"divan_accounts_py": str(HELPER), "divan_config": str(self.tmp / "config.toml"),
                    "claude_accounts": [
                        {"name": "spare", "label": "spare"},
                        {"name": "work", "label": "work"},
                        {"name": "api", "dir": "/somewhere/api", "pinned_only": True}]}

    def test_a_label_gets_the_home_divan_has_today_and_a_missing_one_drops_out(self):
        got = {a["name"]: a.get("dir") for a in supervisor.accounts(self.cfg)}
        self.assertEqual(got, {"spare": str(self.home), "api": "/somewhere/api"})


if __name__ == "__main__":
    unittest.main()
