"""bin/divan_push.py: the one step between ustabasi and the daemon's own Expo sender.

Its exit code is a contract — `notify.PUSH_ABSENT` reads it to tell "this Mac has no
divan" from "the push failed" — so it is tested against a stub of the daemon
package rather than against Expo. Nothing here reaches a phone.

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
SCRIPT = ROOT / "bin" / "divan_push.py"
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import notify  # noqa: E402


def _stub_package(tmp: Path, *, token: str | None, warn: str | None, record: Path) -> Path:
    """A `divan` just real enough: a device registry and an async send_push."""
    pkg = tmp / "divan"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "config.py").write_text(f'''
class _Device:
    def __init__(self, token):
        self.push_token = token

class Config:
    @staticmethod
    def load():
        c = Config()
        c.devices = {{"mac": _Device(None), "phone": _Device({token!r})}}
        return c
''')
    (pkg / "push.py").write_text(f'''
import json, logging
log = logging.getLogger("rac.push")

async def send_push(tokens, title, body, data=None):
    with open({str(record)!r}, "w") as f:
        json.dump({{"tokens": tokens, "title": title, "body": body, "data": data}}, f)
    warn = {warn!r}
    if warn:
        log.warning(warn)
''')
    return tmp


class RacPushTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-racpush-"))
        self.record = self.tmp / "sent.json"

    def run_push(self, payload: str, *, token: str | None = "ExponentPushToken[abc]",
                 warn: str | None = None, importable: bool = True):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        if importable:
            env["PYTHONPATH"] = str(_stub_package(self.tmp, token=token, warn=warn, record=self.record))
        else:
            env["PYTHONPATH"] = str(self.tmp / "empty")
        return subprocess.run([sys.executable, str(SCRIPT)], input=payload, text=True,
                              capture_output=True, env=env, cwd=str(self.tmp))

    def test_a_push_reaches_the_daemons_sender_unchanged(self):
        payload = notify._rac_payload(7, "a blocked ticket reaches the owner", "blocked")
        r = self.run_push(payload)
        self.assertEqual(r.returncode, 0, r.stderr)
        sent = json.loads(self.record.read_text())
        self.assertEqual(sent["tokens"], ["ExponentPushToken[abc]"])   # the device without a token is skipped
        self.assertIn("#7", sent["title"])
        self.assertIn("a blocked ticket", sent["body"])
        self.assertEqual(sent["data"]["ticket"], 7)
        self.assertEqual(sent["data"]["source"], "ustabasi")
        self.assertEqual(sent["data"]["screen"], "ustabasi")

    @unittest.skipIf(subprocess.run([sys.executable, "-c", "import divan"],
                                    capture_output=True).returncode == 0,
                     "this interpreter can import the daemon, so it cannot play a Mac without one")
    def test_no_daemon_here_is_exit_three_and_ustabasi_calls_that_absent(self):
        r = self.run_push('{"title": "t", "body": "b"}', importable=False)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn(r.returncode, notify.PUSH_ABSENT)

    def test_no_paired_phone_is_exit_four_and_also_absent(self):
        r = self.run_push('{"title": "t", "body": "b"}', token=None)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn(r.returncode, notify.PUSH_ABSENT)
        self.assertFalse(self.record.exists())

    def test_a_refused_send_is_a_failure_not_an_absence(self):
        r = self.run_push('{"title": "t", "body": "b"}', warn="expo push failed: 400 bad token")
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertNotIn(r.returncode, notify.PUSH_ABSENT)
        self.assertIn("400 bad token", r.stdout + r.stderr)

    def test_a_broken_payload_is_our_bug_not_an_absence(self):
        r = self.run_push("not json at all")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn(r.returncode, notify.PUSH_ABSENT)


if __name__ == "__main__":
    unittest.main()
