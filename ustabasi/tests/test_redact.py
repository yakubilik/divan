"""What `redact` must catch, and what it must leave alone.

Catching too much would be safe but useless: the whole point of triage is that the note
tells the worker *where* the value is, and those pointers — paths, keychain item names,
`op://` references, commit shas — have to survive intact.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import redact  # noqa: E402

# Fake, and put together at run time: written whole, each would be a finding of the
# repository's own secret scan (scripts/audit.py), which cannot tell a fixture from a key.
SECRETS = [
    "cfpat-" + "9f3Ka82ZmQ1xYtVbN0pLr7sD4eH6",
    "sk-" + "ant-api03-AbCdEfGhIjKlMnOpQrStUvWx",
    "ghp" + "_AbCdEfGhIjKlMnOpQrStUvWxYz012345",
    "xox" + "b-1234567890-AbCdEfGhIjKl",
    "AKIA" + "IOSFODNN7EXAMPLE",
    "9f3Ka82ZmQ1xYtVbN0pLr7sD4eH6Qw",
]

KEEP = [
    "op://Private/cloudflare-deploy/credential",
    "keychain item ustabasi-cf-token (service ustabasi)",
    # this queue's own worktree and branch, at full length: long, hyphenated, letters and
    # digits — the exact shape of a token, and the pointer a triage note is made of
    "/Users/you/projects/.ustabasi/wt/11-ustabasi-worker-asks-hermes-first/.env.ustabasi",
    "commit ddc74d8 on branch ustabasi/11-ustabasi-worker-asks-hermes-first",
    "where: ~/projects/.ustabasi/wt/11-ustabasi-worker-asks-hermes-first/.env.ustabasi",
    "the Apple Team ID is 9QK2L4ZX7T",
    "set CF_ACCOUNT_ID to the beta account",
    "bill the beta in EUR, not USD",
    # the sentence a triage note is actually made of: the label is followed by where the
    # value lives, and blanking the next word out of it turns the pointer into a riddle
    "the Cloudflare deploy token is stored in 1Password",
    "CF_API_TOKEN is exported from .env.ustabasi",
    "the password is already in the keychain",
]


class RedactTest(unittest.TestCase):
    def test_credentials_are_masked_wherever_they_sit(self):
        for value in SECRETS:
            for line in (value, f"the token is {value}", f"CF_API_TOKEN={value}", f"answer: {value}."):
                out = redact.scrub_text(line)
                self.assertNotIn(value, out, f"{value!r} survived in {line!r}")
                self.assertIn(redact.MASK, out)

    def test_a_labelled_value_loses_the_value_and_keeps_the_label(self):
        out = redact.scrub_text("CF_API_TOKEN=hunter2andthensome")
        self.assertEqual(out, f"CF_API_TOKEN={redact.MASK}")
        self.assertEqual(redact.scrub_text("password: correcthorsebattery"), f"password: {redact.MASK}")

    def test_every_shared_secret_sample_is_masked(self):
        sys.path.insert(0, str(ROOT.parent / "scripts"))
        from secret_samples import SECRET_SAMPLES

        for label, text, value in SECRET_SAMPLES:
            out = redact.scrub_text(text)
            self.assertNotIn(value, out, f"{label}: {value!r} survived in {text!r}")
            self.assertIn(redact.MASK, out, label)
        self.assertEqual(redact.scrub_text("security unlock-keychain -p $PW login.keychain"),
                         "security unlock-keychain -p $PW login.keychain")
        self.assertEqual(redact.scrub_text("echo $PW | sudo -S ls"), "echo $PW | sudo -S ls")

    def test_pointers_and_prose_survive_untouched(self):
        for line in KEEP:
            self.assertEqual(redact.scrub_text(line), line)

    def test_a_value_after_the_word_is_still_goes_when_it_is_one(self):
        """Prose survives the `is` form, an actual value does not."""
        self.assertEqual(redact.scrub_text("the token is correcthorsebattery"),
                         f"the token is {redact.MASK}")
        self.assertEqual(redact.scrub_text("the token is hunter2andthensome"),
                         f"the token is {redact.MASK}")

    def test_a_credential_after_a_header_a_flag_a_quoted_label_or_in_a_url_goes(self):
        hexed = "9f8e7d6c5b4a3928" * 4          # lowercase hex, which elsewhere reads as a digest
        for line, value in (
            (f"Authorization: Bearer {hexed}", hexed),
            ("Authorization: Bearer tok_9a8b7c6d5e4f3a2b", "tok_9a8b7c6d5e4f3a2b"),
            ('curl -H "Authorization: Bearer ab/cdEF+gh/ij=="', "ab/cdEF+gh/ij=="),
            (f"Authorization: token {hexed}", hexed),
            ('{"password": "hunter2andthensome"}', "hunter2andthensome"),
            (f'{{"client_secret": "{hexed}"}}', hexed),
            (f"--token {hexed}", hexed),
            ("mysql --password hunter2x -h db", "hunter2x"),
            ("postgres://app:hunter2x@db.internal/app", "hunter2x"),
        ):
            out = redact.scrub_text(line)
            self.assertNotIn(value, out, f"{value!r} survived in {line!r}")
            self.assertIn(redact.MASK, out)

    def test_a_long_line_of_near_misses_is_read_quickly(self):
        import time
        for unit in ("__token", "token", "-----BEGIN RSA " + "PRIVATE KEY-----\n", "--token-x "):
            line = (unit * (20000 // len(unit) + 1))[:20000]
            began = time.process_time()
            redact.scrub_text(line)
            self.assertLess(time.process_time() - began, 0.1, unit)

    def test_a_pem_block_goes_whole(self):
        pem = ("-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEow...\nlines\n-----END RSA PRIVATE KEY-----")
        self.assertEqual(redact.scrub_text(f"key:\n{pem}\nthat is it"), f"key:\n{redact.MASK}\nthat is it")

    def test_scrub_walks_a_whole_structured_result(self):
        out = redact.scrub({
            "resolved": [{"question": "which token?", "answer": f"it is {SECRETS[0]}",
                          "where": "op://Private/cf/credential"}],
            "remaining": [], "count": 1, "ok": True,
        })
        self.assertNotIn(SECRETS[0], str(out))
        self.assertEqual(out["resolved"][0]["where"], "op://Private/cf/credential")
        self.assertEqual(out["resolved"][0]["question"], "which token?")
        self.assertEqual(out["count"], 1)
        self.assertIs(out["ok"], True)


class MigrationTest(unittest.TestCase):
    """The live database predates the triage columns; connect() has to add them."""

    def test_connect_adds_the_triage_columns_to_an_old_database(self):
        import json
        import os
        import shutil
        import subprocess
        import tempfile

        tmp = Path(tempfile.mkdtemp(prefix="ustabasi-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "runs").mkdir(parents=True, exist_ok=True)
        old = sqlite3.connect(tmp / "ustabasi.db")
        old.executescript("""
            CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL,
              title TEXT NOT NULL, card TEXT NOT NULL, repo TEXT NOT NULL,
              base_branch TEXT NOT NULL DEFAULT 'main', priority INTEGER NOT NULL DEFAULT 5,
              status TEXT NOT NULL DEFAULT 'queued', stage TEXT NOT NULL DEFAULT 'worker',
              round INTEGER NOT NULL DEFAULT 1, crashes INTEGER NOT NULL DEFAULT 0,
              created_at REAL NOT NULL, updated_at REAL NOT NULL, started_at REAL,
              finished_at REAL, deadline_at REAL, worktree TEXT, branch TEXT, run_dir TEXT,
              pid INTEGER, notes TEXT NOT NULL DEFAULT '[]', report TEXT, verdict TEXT,
              escalation TEXT, restart_requested INTEGER NOT NULL DEFAULT 0);
            INSERT INTO tickets (slug,title,card,repo,created_at,updated_at)
              VALUES ('old','Old ticket','{}','/tmp/x',1.0,1.0);
        """)
        old.commit()
        old.close()

        env = {**os.environ, "USTABASI_STATE_DIR": str(tmp), "PYTHONPATH": str(ROOT),
               "USTABASI_CONFIG": str(tmp / "no-such-config.json")}
        r = subprocess.run([sys.executable, "-c",
                            "from ustabasi import db\n"
                            "with db.tx() as c:\n"
                            "    t = db.all_tickets(c)[0]\n"
                            "    db.update(c, t['id'], triage={'resolved': [], 'remaining': []}, triage_round=2)\n"
                            "with db.tx() as c:\n"
                            "    t = db.all_tickets(c)[0]\n"
                            "    print(t['title'], t['triage'], t['triage_round'])"],
                           cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Old ticket", r.stdout)
        self.assertIn(json.dumps({"resolved": [], "remaining": []}), r.stdout)
        self.assertIn("2", r.stdout.split()[-1])


if __name__ == "__main__":
    unittest.main()
