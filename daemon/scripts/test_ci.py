"""Discovery includes new offline scripts, excludes paid turns and propagates failures."""
import os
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


if __name__ == "__main__":
    unittest.main()
