"""State from a newer version is refused, never migrated (the move into the Divan repo).

A copy of ustabasi that opens a state directory a newer copy wrote must not add its own
columns, stamp its own version or write rows in its own shape beside the newer ones: it
stops with a message and leaves the database byte for byte as it was. A database from
before the stamp is this version's own and is stamped on first open.

Run: python3 -m unittest discover -s tests -p test_state_version.py -v
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import db  # noqa: E402


class StateVersionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-version-"))
        self.state = self.tmp / "state"
        self.env = {**os.environ, "USTABASI_STATE_DIR": str(self.state),
                    "USTABASI_CONFIG": str(self.tmp / "config.json"), "PYTHONPATH": str(ROOT)}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "ustabasi.cli", *args], cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=120)

    def version(self) -> int:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        try:
            return conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()

    def test_a_new_state_is_stamped_with_this_version(self):
        r = self.cli("ls")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.version(), db.SCHEMA_VERSION)

    def test_an_unstamped_state_from_before_the_stamp_opens_and_is_stamped(self):
        self.state.mkdir(parents=True)
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.executescript(db.SCHEMA)
        conn.execute("INSERT INTO tickets (slug,title,card,repo,created_at,updated_at)"
                     " VALUES ('old','Old ticket','{}','/r',1,1)")
        conn.commit()
        conn.close()
        r = self.cli("ls", "--all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Old ticket", r.stdout)
        self.assertEqual(self.version(), db.SCHEMA_VERSION)

    def test_a_newer_state_is_refused_and_left_untouched(self):
        self.state.mkdir(parents=True)
        path = self.state / "ustabasi.db"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE tickets (id INTEGER PRIMARY KEY, shape_from_the_future TEXT)")
        conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
        conn.commit()
        conn.close()
        before = path.read_bytes()
        for args in (("ls",), ("tick",), ("add", "--repo", str(self.tmp), "--title", "x", "--goal", "g",
                                          "--done", "d")):
            r = self.cli(*args)
            self.assertEqual(r.returncode, 3, (args, r.stdout, r.stderr))
            self.assertIn("written by a newer ustabasi", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(path.read_bytes(), before, "the newer database was changed")
        self.assertEqual(self.version(), db.SCHEMA_VERSION + 1)


if __name__ == "__main__":
    unittest.main()
