"""A run sees the same environment whoever started the pass, and a check that names a
missing program is refused when it is filed.

6 Dec 2026: #12's check ran from a tick started inside a Divan chat, inherited the chat's
CLAUDE_CODE_DISABLE_AUTO_MEMORY and failed Divan's own tests; #12 and #15 each lost a round
to `python`, which this Mac does not have.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402
from ustabasi import supervisor, wrap  # noqa: E402

CHAT = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s",
        "DIVAN_CHAT_ID": "c1"}


class RunEnvTest(unittest.TestCase):
    def test_a_chat_session_does_not_reach_the_run(self):
        with mock.patch.dict(os.environ, {**CHAT, "PATH": "/bin", "HOME": "/h"}, clear=True):
            env = wrap.run_env({"env": {"USTABASI_ROLE": "check"}})
        self.assertEqual(env, {"PATH": "/bin", "HOME": "/h", "USTABASI_ROLE": "check"})

    def test_only_the_allowlist_comes_through(self):
        """Anything not named is left behind, a chat's TMPDIR and a stray PYTHONPATH too."""
        base = {"HOME": "/h", "PATH": "/bin", "USER": "u", "LOGNAME": "u", "SHELL": "/bin/zsh",
                "LANG": "en_US.UTF-8", "LC_CTYPE": "UTF-8", "USTABASI_STATE_DIR": "/s"}
        noise = {"TMPDIR": "/chat/tmp", "PYTHONPATH": "/p", "CLAUDE_EFFORT": "high",
                 "CLAUDE_CODE_MESSAGING_TOKEN": "tok", "VIRTUAL_ENV": "/v", "FAKE_WORKER_MODE": "hang"}
        with mock.patch.dict(os.environ, {**base, **noise}, clear=True):
            self.assertEqual(wrap.run_env({}), base)

    def test_a_named_pass_through(self):
        """USTABASI_PASS_ENV lets more in, by name or by `PREFIX*`: how the suite's fakes get theirs."""
        with mock.patch.dict(os.environ, {"USTABASI_PASS_ENV": "FAKE_*, DIVAN_DB", "FAKE_A": "1",
                                          "DIVAN_DB": "/d", "DIVAN_CHAT_ID": "c"}, clear=True):
            self.assertEqual(wrap.run_env({}), {"USTABASI_PASS_ENV": "FAKE_*, DIVAN_DB",
                                                "FAKE_A": "1", "DIVAN_DB": "/d"})

    def test_divan_home_is_kept(self):
        """The delivery stage restarts the daemon this names; a test points it at its own."""
        with mock.patch.dict(os.environ, {"DIVAN_HOME": "/d"}, clear=True):
            self.assertEqual(wrap.run_env({}), {"DIVAN_HOME": "/d"})

    def test_a_launchd_run_is_unchanged(self):
        base = {"PATH": "/bin", "HOME": "/h", "USTABASI_CONFIG": "/c", "CLAUDE_CONFIG_DIR": "/x"}
        with mock.patch.dict(os.environ, base, clear=True):
            env = wrap.run_env({"env": {"CLAUDE_CONFIG_DIR": None, "TMPDIR": "/t"}})
        self.assertEqual(env, {"PATH": "/bin", "HOME": "/h", "USTABASI_CONFIG": "/c", "TMPDIR": "/t"})


class AccountSwitchTest(unittest.TestCase):
    """`ustabasi.wrap` as the supervisor runs it: the account parts of cmd.json still work."""

    ROOT = Path(__file__).resolve().parent.parent

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-runenv-"))
        self.out = self.tmp / "env.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, spec_env: dict, env: dict) -> dict:
        spec = {"argv": [sys.executable, "-c", "import json, os, sys; "
                         "json.dump(dict(os.environ), open(sys.argv[1], 'w'))", str(self.out)],
                "cwd": str(self.tmp), "env": spec_env}
        (self.tmp / "cmd.json").write_text(json.dumps(spec))
        subprocess.run([sys.executable, "-m", "ustabasi.wrap", str(self.tmp)], cwd=self.ROOT,
                       env={**os.environ, "PYTHONPATH": str(self.ROOT), **env}, timeout=60)
        return json.loads(self.out.read_text())

    def test_null_still_unsets_a_config_dir_that_was_let_through(self):
        seen = self._run({"CLAUDE_CONFIG_DIR": None, "USTABASI_ROLE": "worker"},
                         {"CLAUDE_CONFIG_DIR": "/elsewhere", "USTABASI_PASS_ENV": "CLAUDE_CONFIG_DIR"})
        self.assertNotIn("CLAUDE_CONFIG_DIR", seen)
        self.assertEqual(seen["USTABASI_ROLE"], "worker")

    def test_another_account_dir_arrives(self):
        seen = self._run({"CLAUDE_CONFIG_DIR": "/accounts/b"}, {"CLAUDE_CONFIG_DIR": "/chat/own"})
        self.assertEqual(seen["CLAUDE_CONFIG_DIR"], "/accounts/b")

    def _keychain_run(self, value: str) -> dict:
        """A run on an account whose keychain item holds `value`, from a tick that has a key of its own."""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        self.log = self.tmp / "security.log"
        fake = bin_dir / "security"
        fake.write_text(f"#!/bin/sh\necho \"$@\" >> {shlex.quote(str(self.log))}\necho {value}\n")
        fake.chmod(0o755)
        return self._run({"USTABASI_KEYCHAIN_KEY": "ustabasi-api-b"},
                         {"PATH": f"{bin_dir}:{os.environ['PATH']}", "ANTHROPIC_API_KEY": "from-the-chat"})

    def test_the_keychain_key_is_read_at_exec_time(self):
        """A paid account names a keychain item; wrap asks `security` for it, as before."""
        seen = self._keychain_run("sk-test-key")
        self.assertEqual(self.log.read_text().split(), ["find-generic-password", "-s", "ustabasi-api-b", "-w"])
        self.assertEqual(seen["ANTHROPIC_API_KEY"], "sk-test-key")
        self.assertEqual(seen["USTABASI_KEYCHAIN_KEY"], "ustabasi-api-b")

    def test_a_setup_token_goes_where_the_cli_reads_it(self):
        """A subscription account signed in with `claude setup-token`: the CLI refuses that token
        as ANTHROPIC_API_KEY, so it arrives as CLAUDE_CODE_OAUTH_TOKEN and no API key is set."""
        seen = self._keychain_run("sk-ant-oat01-test")
        self.assertEqual(seen["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat01-test")
        self.assertNotIn("ANTHROPIC_API_KEY", seen)

    def test_no_key_from_the_tick_without_a_keychain_item(self):
        seen = self._run({}, {"ANTHROPIC_API_KEY": "from-the-chat"})
        self.assertNotIn("ANTHROPIC_API_KEY", seen)


class StageEnvTest(LoopCase):
    """A real tick started from a chat's shell: the worker and the check it starts see the
    queue's environment, not the chat's (#12 failed its check three times on this)."""

    LEAK = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "DIVAN_CHAT_ID": "chat-1",
            "CLAUDE_CODE_MESSAGING_TOKEN": "secret-token", "CLAUDE_EFFORT": "high",
            "CLAUDECODE": "1", "TMPDIR": "/chat/tmp/"}

    def test_worker_and_check_see_none_of_the_chat(self):
        dump = self.tmp / "env.jsonl"
        check_dump = self.tmp / "check-env.json"
        py = shlex.quote(sys.executable)
        verify = (f"test -f feature.txt && {py} -c 'import json, os, sys; "
                  f"open(sys.argv[1], \"w\").write(json.dumps(dict(os.environ)))' "
                  f"{shlex.quote(str(check_dump))}")
        tid = self.ticket(verify_cmd=verify)
        env = {**self.env, **self.LEAK, "FAKE_ENV_DUMP": str(dump), "USTABASI_EXAMPLE": "kept"}
        for _ in range(20):
            self.tick_and_settle(tid, env=env)
            if check_dump.exists():
                break
        runs = [json.loads(l) for l in dump.read_text().splitlines()]
        worker = next(r["env"] for r in runs if r["role"] == "worker")
        self.assertTrue(check_dump.exists(), self.cli("show", str(tid), "--events", "50"))
        check = json.loads(check_dump.read_text())
        for name, seen in (("worker", worker), ("check", check)):
            with self.subTest(stage=name):
                for k in self.LEAK:
                    if k == "TMPDIR":
                        # the run's own scratch folder, from cmd.json, not the chat's
                        self.assertNotEqual(seen.get(k), self.LEAK[k])
                        self.assertIn(k, seen)
                    else:
                        self.assertNotIn(k, seen)
                # USTABASI_* from the tick's environment, and cmd.json's own env, still arrive
                self.assertEqual(seen.get("USTABASI_EXAMPLE"), "kept")
                self.assertEqual(seen.get("USTABASI_STATE_DIR"), str(self.state))
                spec = self.last_run_cmd(tid, name)["env"]
                for k, v in spec.items():
                    if v is not None and k != "PATH":
                        self.assertEqual(seen.get(k), v, k)
        self.assertEqual(worker["USTABASI_ROLE"], "worker")
        self.assertEqual(check["USTABASI_CHECK_TICKET"], str(tid))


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
