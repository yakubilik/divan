"""The queue's own files: where its push goes by default, what a broken config.json still
lets through, who may read its state, and what the launcher runs.

A copy of ustabasi is laid out beside a Divan daemon of its own (`daemon/.venv/bin/python`,
a stand-in that writes down what it was handed), so the defaults it derives from where it
lives can be seen without reaching the real daemon or the phone.

Run: python3 -m unittest discover -s tests -p test_owner_state.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)

#: A daemon interpreter that records its arguments and what it read, and exits FAKE_PY_EXIT.
FAKE_PYTHON = """#!/bin/sh
{ printf '%s\\n' "$*"; cat; printf '\\n--\\n'; } >> "$FAKE_PY_LOG"
exit "${FAKE_PY_EXIT:-0}"
"""


class OwnerStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-owner-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.checkout = self.tmp / "divan"
        self.copy = self.checkout / "ustabasi"
        for part in ("bin", "ustabasi"):
            shutil.copytree(ROOT / part, self.copy / part,
                            ignore=shutil.ignore_patterns("__pycache__", "config.json"))
        self.log = self.tmp / "daemon-python.log"
        self.state = self.tmp / "state"
        self.config = self.tmp / "config.json"
        self.env = {**os.environ, "PYTHONPATH": str(self.copy), "USTABASI_STATE_DIR": str(self.state),
                    "USTABASI_CONFIG": str(self.config), "DIVAN_HOME": str(self.tmp / "divan-home"),
                    "DIVAN_LANG_DIR": str(self.tmp / "lang"), "USTABASI_FAKE_NET": "up",
                    "FAKE_PY_LOG": str(self.log)}
        for k in ("USTABASI_NOTIFY_FALLBACK", "USTABASI_TELEGRAM_FALLBACK", "USTABASI_CONFIG_LENIENT"):
            self.env.pop(k, None)

    def daemon_venv(self, name: str = ".venv") -> Path:
        python = self.checkout / "daemon" / name / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text(FAKE_PYTHON)
        python.chmod(0o755)
        return python

    def py(self, code: str) -> str:
        r = subprocess.run([sys.executable, "-c", code], cwd=str(self.tmp), env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_the_default_push_uses_the_daemon_of_an_installed_checkout(self):
        """`install.sh` and the shared-computer set-up make daemon/.venv, not .venv312."""
        python = self.daemon_venv(".venv")
        got = json.loads(self.py("import json; from ustabasi import config; "
                                 "print(json.dumps(config.DEFAULTS['divan_push_cmd']))"))
        self.assertEqual(got, [str(python), str(self.copy / "bin" / "divan_push.py")])

    def test_a_config_that_does_not_parse_still_lets_the_dead_mans_alert_out(self):
        self.daemon_venv(".venv")
        self.config.write_text('{"slots": 2,}\n')       # the trailing comma of a hand edit

        def deadman() -> subprocess.CompletedProcess:
            return subprocess.run(["/bin/sh", str(self.copy / "bin" / "deadman.sh"), "30"], cwd=str(self.tmp),
                                  env=self.env, capture_output=True, text=True, timeout=60)

        # no path takes it: nothing says it was told, so the next run tries again
        self.env["FAKE_PY_EXIT"] = "1"
        deadman()
        self.assertFalse((self.state / "deadman.alerted").exists())
        self.env["FAKE_PY_EXIT"] = "0"
        r = deadman()
        self.assertEqual(r.returncode, 0, r.stderr)
        pushes = [p for p in self.log.read_text().split("\n--\n") if "divan_push.py" in p]
        self.assertEqual(len(pushes), 2, self.log.read_text())
        self.assertIn('"kind": "deadman"', pushes[-1])
        self.assertTrue((self.state / "deadman.alerted").exists())
        conn = sqlite3.connect(self.state / "ustabasi.db")
        told = [r[0] for r in conn.execute("SELECT text FROM notifications WHERE kind='deadman' AND ok=1")]
        conn.close()
        self.assertEqual(len(told), 1, told)
        self.assertIn(f"{self.config} cannot be read", told[0])
        self.assertIn("cannot be read", (self.state / "supervisor.log").read_text())
        deadman()                                        # the same outage: told once
        self.assertEqual(self.log.read_text().count("divan_push.py"), 2)

    def test_the_state_directory_is_the_owners_alone(self):
        self.py("from ustabasi import config; config.ensure_dirs()")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        self.state.chmod(0o755)                          # one made by an older copy
        self.py("from ustabasi import db; db.connect().close()")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)

    def test_the_launcher_runs_its_own_code_whatever_folder_it_is_typed_in(self):
        other = self.tmp / "another-checkout"
        (other / "ustabasi").mkdir(parents=True)
        mark = self.tmp / "other-code-ran"
        for name in ("json.py", "ustabasi/__init__.py", "ustabasi/cli.py"):
            (other / name).write_text(f"open({str(mark)!r}, 'a').write({name!r} + '\\n')\n")
        r = subprocess.run([str(self.copy / "bin" / "ustabasi"), "ls"], cwd=str(other), env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.config.write_text("{")                      # the dead man's alert reads it too
        subprocess.run(["/bin/sh", str(self.copy / "bin" / "deadman.sh"), "30"], cwd=str(other),
                       env=self.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        self.assertIn("cannot be read", (self.state / "supervisor.log").read_text())
        self.assertFalse(mark.exists(), mark.read_text() if mark.exists() else "")


if __name__ == "__main__":
    unittest.main()
