"""A run sees the same environment whoever started the pass, and a check that names a
missing program is refused when it is filed.

6 Dec 2026: #12's check ran from a tick started inside a Divan chat, inherited the chat's
CLAUDE_CODE_DISABLE_AUTO_MEMORY and failed Divan's own tests; #12 and #15 each lost a round
to `python`, which this Mac does not have.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import supervisor, wrap

CHAT = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s",
        "DIVAN_CHAT_ID": "c1"}


class RunEnvTest(unittest.TestCase):
    def test_a_chat_session_does_not_reach_the_run(self):
        with mock.patch.dict(os.environ, {**CHAT, "PATH": "/bin", "HOME": "/h"}, clear=True):
            env = wrap.run_env({"env": {"USTABASI_ROLE": "check"}})
        self.assertEqual(env, {"PATH": "/bin", "HOME": "/h", "USTABASI_ROLE": "check"})

    def test_divan_home_is_kept(self):
        """The delivery stage restarts the daemon this names; a test points it at its own."""
        with mock.patch.dict(os.environ, {"DIVAN_HOME": "/d"}, clear=True):
            self.assertEqual(wrap.run_env({}), {"DIVAN_HOME": "/d"})

    def test_a_launchd_run_is_unchanged(self):
        base = {"PATH": "/bin", "HOME": "/h", "USTABASI_CONFIG": "/c", "CLAUDE_CONFIG_DIR": "/x"}
        with mock.patch.dict(os.environ, base, clear=True):
            env = wrap.run_env({"env": {"CLAUDE_CONFIG_DIR": None, "TMPDIR": "/t"}})
        self.assertEqual(env, {"PATH": "/bin", "HOME": "/h", "USTABASI_CONFIG": "/c", "TMPDIR": "/t"})


class MissingProgramsTest(unittest.TestCase):
    def test_a_missing_program_is_named(self):
        with mock.patch.object(supervisor.shutil, "which", lambda w: None if w == "python" else "/bin/" + w):
            self.assertEqual(supervisor.missing_programs("sh scripts/check.sh && python scripts/audit.py"),
                             ["python"])
            self.assertEqual(supervisor.missing_programs("sh scripts/check.sh && python3 scripts/audit.py"), [])
            self.assertEqual(supervisor.missing_programs(
                "PYTHONPATH=/d:. python3 a.py && cd web && ./run.sh | tee log; [ -f x ]"), [])
            self.assertEqual(supervisor.missing_programs("FOO=1 python x.py"), ["python"])


if __name__ == "__main__":
    unittest.main()
