"""A ticket filed without --base lands where the checkout's main is updated from:
a merge into the local main of a checkout that follows origin sits there unpushed
and holds every later update of that checkout."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ustabasi.cli import default_base  # noqa: E402


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(path):
    _git("init", "-q", "-b", "main", str(path), cwd=Path(path).parent)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x", cwd=path)


class DefaultBaseTest(unittest.TestCase):
    def test_a_repo_without_a_remote_lands_on_main(self):
        with tempfile.TemporaryDirectory() as d:
            _repo(Path(d) / "r")
            self.assertEqual(default_base(str(Path(d) / "r")), "main")

    def test_a_checkout_following_a_remote_lands_on_it(self):
        with tempfile.TemporaryDirectory() as d:
            up, clone = Path(d) / "up", Path(d) / "clone"
            _repo(up)
            _git("clone", "-q", str(up), str(clone), cwd=d)
            self.assertEqual(default_base(str(clone)), "origin/main")

    def test_a_missing_repo_falls_back_to_main(self):
        self.assertEqual(default_base("/nonexistent/repo"), "main")


if __name__ == "__main__":
    unittest.main()
