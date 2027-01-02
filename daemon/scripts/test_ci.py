"""Discovery includes new offline scripts, excludes paid turns and propagates failures; each
half runs alone when asked, and scripts/check.sh runs the two halves side by side."""
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class DiscoveryTests(unittest.TestCase):
    def test_discovery_and_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            shutil.copyfile(Path(__file__).with_name("ci.sh"), scripts / "ci.sh")
            for name in ("test_a", "test_usage", "test_account_switch", "test_default_cwd",
                         "test_secret_share", "test_ask_for_live", "test_z"):
                (scripts / f"{name}.py").write_text(f"print('{name} executed')\n")
            (scripts / "test_live.py").write_text("raise RuntimeError('paid test was run')\n")
            (scripts / "test_screen.py").write_text("raise RuntimeError('desktop test was run')\n")
            # Stand in for pytest itself so this only checks orchestration.
            (root / "pytest.py").write_text("print('pytest executed')\n")
            env = {**os.environ, "PYTHON": sys.executable}

            def run(*args):
                return subprocess.run(["sh", str(scripts / "ci.sh"), *args], env=env,
                                      text=True, capture_output=True)

            listed = run("--list")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertNotIn("scripts/test_live.py", listed.stdout)
            self.assertNotIn("scripts/test_screen.py", listed.stdout)
            self.assertIn("scripts/test_ask_for_live.py", listed.stdout)
            self.assertIn("pytest: tests/", listed.stdout)
            passed = run()
            self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
            self.assertIn("test_usage executed", passed.stdout)
            self.assertIn("pytest executed", passed.stdout)
            (scripts / "test_a.py").write_text("raise SystemExit(3)\n")
            failed = run()
            self.assertEqual(failed.returncode, 1)
            self.assertIn("test_z executed", failed.stdout)
            self.assertIn("failed: scripts/test_a.py", failed.stdout)
            (scripts / "test_a.py").write_text("")
            (root / "pytest.py").write_text("raise SystemExit(4)\n")
            failed = run()
            self.assertEqual(failed.returncode, 1)
            self.assertIn("failed: pytest", failed.stdout)
            (root / "pytest.py").write_text("print('pytest executed')\n")

            scripts_only = run("--scripts")
            self.assertEqual(scripts_only.returncode, 0, scripts_only.stdout + scripts_only.stderr)
            self.assertIn("test_usage executed", scripts_only.stdout)
            self.assertNotIn("pytest executed", scripts_only.stdout)
            pytest_only = run("--pytest")
            self.assertEqual(pytest_only.returncode, 0, pytest_only.stdout + pytest_only.stderr)
            self.assertIn("pytest executed", pytest_only.stdout)
            self.assertNotIn("test_usage executed", pytest_only.stdout)


REPO = Path(__file__).resolve().parents[2]

#: Stands in for daemon/scripts/ci.sh: says when its half starts and ends, and fails the
#: half named in FAKE_FAIL.
FAKE_CI = """#!/bin/sh
echo "start $1" >> "$FAKE_TRACE"
echo "output of $1"
sleep 2
echo "end $1" >> "$FAKE_TRACE"
[ "$1" = "$FAKE_FAIL" ] && { echo "the $1 half failed"; exit 1; }
exit 0
"""


class CheckDaemonPartTests(unittest.TestCase):
    """scripts/check.sh's daemon part: ci.sh's two halves at once, and red when either is."""

    def check(self, tmp: Path, fail: str):
        (tmp / "scripts").mkdir()
        shutil.copyfile(REPO / "scripts" / "check.sh", tmp / "scripts" / "check.sh")
        (tmp / "daemon" / "scripts").mkdir(parents=True)
        (tmp / "daemon" / "scripts" / "ci.sh").write_text(FAKE_CI)
        (tmp / "daemon" / "divan").mkdir()
        for name in ("__init__.py", "server.py"):
            (tmp / "daemon" / "divan" / name).write_text("")
        trace = tmp / "trace"
        env = {**os.environ, "PYTHON": sys.executable, "FAKE_TRACE": str(trace), "FAKE_FAIL": fail}
        r = subprocess.run(["sh", str(tmp / "scripts" / "check.sh"), "daemon"], env=env,
                           text=True, capture_output=True, timeout=120)
        kept = re.search(r"logs kept in (\S+)\)", r.stdout)
        if kept:
            shutil.rmtree(kept.group(1), ignore_errors=True)
        return r, trace.read_text().split("\n")[:-1]

    def test_the_halves_run_side_by_side_and_all_green_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, trace = self.check(Path(tmp), fail="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok      daemon", r.stdout)
        self.assertEqual(sorted(trace[:2]), ["start --pytest", "start --scripts"], trace)
        self.assertEqual(sorted(trace[2:]), ["end --pytest", "end --scripts"], trace)

    def test_either_half_failing_fails_the_part_and_its_output_is_shown(self):
        for half in ("--scripts", "--pytest"):
            with self.subTest(half=half), tempfile.TemporaryDirectory() as tmp:
                r, _ = self.check(Path(tmp), fail=half)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("FAILED  daemon", r.stdout)
                shown = r.stdout.split("FAILED  daemon", 1)[1].split("daemon tests ran on")[0]
                self.assertEqual(shown.strip().splitlines()[-1].strip(), f"the {half} half failed", shown)


if __name__ == "__main__":
    unittest.main()
