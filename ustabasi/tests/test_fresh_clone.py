"""A fresh clone of Divan in an empty home runs a ticket to done (the move into the repo).

What a person gets who clones Divan and turns ustabasi on: the tracked files of ustabasi/
and nothing else (no config.json, no state, no Claude account, no Divan daemon), HOME,
DIVAN_HOME and USTABASI_STATE_DIR all fresh temporary folders. With the fake `claude` of
tests/fakebin first on PATH as the only stand-in, `bin/ustabasi add` files a ticket on a toy
repo and `bin/ustabasi tick` takes it through worker, check and verifier to a merge, on the
defaults alone. Nothing here may read or write the owner's real state: every path the run
leaves behind is under the case's own folder.

Run: python3 -m unittest discover -s tests -p test_fresh_clone.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import stop_leftovers  # noqa: E402


def tracked_files(root: Path) -> list[str]:
    """The files a clone of this folder holds: git's list when it is a checkout, else every
    file that is not a cache or a local config."""
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "."], capture_output=True)
    if r.returncode == 0 and r.stdout:
        return [p for p in r.stdout.decode().split("\0") if p and (root / p).exists()]
    return [str(p.relative_to(root)) for p in root.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.name != "config.json"]


class FreshCloneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-clone-"))
        self.clone = self.tmp / "divan" / "ustabasi"
        for rel in tracked_files(ROOT):
            dst = self.clone / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, dst)
        self.home = self.tmp / "home"
        self.home.mkdir()
        # a git identity, as any person running the queue has one: in the home, because the
        # queue's own runs keep HOME and not the variables of whoever started them
        (self.home / ".gitconfig").write_text("[user]\n\tname = t\n\temail = t@example.com\n")
        self.state = self.tmp / "state"
        self.repo = self.tmp / "toy"
        self.repo.mkdir()
        env = {
            "HOME": str(self.home), "DIVAN_HOME": str(self.tmp / "divan-home"),
            "USTABASI_STATE_DIR": str(self.state), "TMPDIR": str(self.tmp / "tmp"),
            # the fake claude (and the fake xcrun/osascript) stand in for the real tools
            "PATH": str(self.clone / "tests" / "fakebin") + os.pathsep + os.environ.get("PATH", ""),
            # the machine's own readings, faked as every loop test does: this must not wait on
            # the network, the disk, the load or the battery of whatever computer runs it
            "USTABASI_FAKE_NET": "up", "USTABASI_FAKE_FREE_GB": "100",
            "USTABASI_FAKE_LOAD": "0", "USTABASI_FAKE_BATTERY": "ac",
        }
        (self.tmp / "tmp").mkdir()
        self.env = env
        g = ["git", "-C", str(self.repo)]
        subprocess.run(g + ["init", "-q", "-b", "main"], check=True, env=env)
        (self.repo / "README.md").write_text("toy\n")
        subprocess.run(g + ["add", "-A"], check=True, env=env)
        subprocess.run(g + ["commit", "-qm", "init"], check=True, env=env)

    def tearDown(self):
        leftovers = stop_leftovers(self.tmp)
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertEqual(leftovers, [], "processes of this case outlived it")

    def ustabasi(self, *args) -> subprocess.CompletedProcess:
        # the entry point a person runs, through /bin/sh, from outside the clone
        return subprocess.run(["/bin/sh", str(self.clone / "bin" / "ustabasi"), *args], cwd=self.tmp,
                              env=self.env, capture_output=True, text=True, timeout=300)

    def status(self, tid: int) -> str:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        try:
            return conn.execute("SELECT status FROM tickets WHERE id=?", (tid,)).fetchone()[0]
        finally:
            conn.close()

    def test_a_clean_clone_takes_a_ticket_to_done(self):
        self.assertFalse((self.clone / "config.json").exists(), "a clone carries no config.json")
        spec = self.tmp / "ticket.json"
        spec.write_text(json.dumps({
            "title": "Add a feature file", "repo": str(self.repo), "base_branch": "main",
            "card": {"goal": "add feature.txt and a test for it",
                     "done_criteria": ["feature.txt exists", "has a test"],
                     "verify_cmd": "test -f feature.txt"}}))
        r = self.ustabasi("add", "--json", str(spec))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tid = 1
        deadline = time.time() + 240
        while time.time() < deadline and self.status(tid) not in ("done", "blocked", "failed"):
            r = self.ustabasi("tick")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            time.sleep(1)
        show = self.ustabasi("show", str(tid), "--events", "60").stdout
        self.assertEqual(self.status(tid), "done", show)
        self.assertIn("merged into main", show)
        self.assertTrue((self.repo / "feature.txt").exists(), "the work reached the toy repo's main")
        # every account and run it used lives in the case's own folders
        cmd = json.loads(next((self.state / "runs").glob(f"{tid}-*/r*-worker-*/cmd.json")).read_text())
        # the default account is Claude Code's own: CLAUDE_CONFIG_DIR is left unset (null)
        self.assertIsNone(cmd["env"]["CLAUDE_CONFIG_DIR"])
        self.assertTrue(any((self.state / "runs").iterdir()))
        self.assertFalse((self.home / "projects").exists(), "the default state dir was used, not ours")
        # nothing configured, nothing sent: no notify command and no Divan daemon beside the clone
        conn = sqlite3.connect(self.state / "ustabasi.db")
        paths = [json.loads(p or "{}") for (p,) in conn.execute("SELECT paths FROM notifications")]
        conn.close()
        self.assertTrue(paths, "the done notification is recorded")
        self.assertTrue(all(v.get("ok") is None and v.get("detail") == "not configured"
                            for d in paths for v in d.values()), paths)

if __name__ == "__main__":
    unittest.main()
