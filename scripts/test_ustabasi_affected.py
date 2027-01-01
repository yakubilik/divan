#!/usr/bin/env python3
"""When scripts/check.sh runs the ticket queue's suite: `scripts/ustabasi-affected.sh`.

    python scripts/test_ustabasi_affected.py

Each case is a toy repository with an `origin/main` and one change on top: the
script must say "run" (exit 0) for a change under ustabasi/, for one in a
daemon file the queue loads, committed or not, and for an untracked file
there; "nothing changed" (exit 1) for a change the suite does not read; and
"run" again where there is no origin/main to compare with.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ustabasi-affected.sh"
WHO = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global failures
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}" + (f"\n        {detail}" if not ok and detail else ""))
    if not ok:
        failures += 1


def toy(tmp: Path, *, remote: bool = True) -> Path:
    """A repository with the files the cases touch, its main also `origin/main`."""
    repo = tmp / "repo"
    for rel in ("ustabasi/ustabasi/loop.py", "daemon/divan/push.py", "daemon/divan/server.py",
                "docs/README.md", "scripts/ustabasi-affected.sh"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("v1\n")
    shutil.copy(SCRIPT, repo / "scripts" / "ustabasi-affected.sh")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    if remote:
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "switch", "-qc", "work")
    return repo


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=WHO)


def edit(repo: Path, rel: str) -> None:
    """A line added at the end: a comment in every kind of file here."""
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    with (repo / rel).open("a") as f:
        f.write("# changed\n")


def commit(repo: Path, rel: str) -> None:
    edit(repo, rel)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", f"change {rel}")


def decide(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(repo / "scripts" / "ustabasi-affected.sh"), str(repo)],
                          capture_output=True, text=True, env=WHO)


def case(label: str, change, want: int, words: str, *, remote: bool = True) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        repo = toy(Path(tmp), remote=remote)
        change(repo)
        got = decide(repo)
        check(label, got.returncode == want and words in got.stdout,
              f"exit {got.returncode}: {got.stdout.strip()} {got.stderr.strip()}")


print("the queue's suite runs where a change can reach it, and only there")
case("a commit under ustabasi/ runs it", lambda r: commit(r, "ustabasi/ustabasi/loop.py"),
     0, "ustabasi/ustabasi/loop.py changed")
case("a commit to a daemon file the queue loads runs it", lambda r: commit(r, "daemon/divan/push.py"),
     0, "daemon/divan/push.py changed")
case("an uncommitted edit there runs it too", lambda r: edit(r, "daemon/divan/push.py"),
     0, "daemon/divan/push.py changed")
case("an untracked file under ustabasi/ runs it", lambda r: edit(r, "ustabasi/tests/test_new.py"),
     0, "ustabasi/tests/test_new.py changed")
case("a change to the list itself runs it", lambda r: commit(r, "scripts/ustabasi-affected.sh"),
     0, "scripts/ustabasi-affected.sh changed")
case("a change the suite does not read skips it",
     lambda r: (commit(r, "daemon/divan/server.py"), edit(r, "docs/README.md"), edit(r, "docs/new.md")),
     1, "nothing the suite reads changed")
case("with no origin/main to compare with it runs", lambda r: commit(r, "docs/README.md"),
     0, "no origin/main", remote=False)

if failures:
    print(f"\n{failures} check(s) failed")
    sys.exit(1)
print("\nall good")
