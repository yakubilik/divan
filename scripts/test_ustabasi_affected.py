#!/usr/bin/env python3
"""When scripts/check.sh runs the ticket queue's suite: `scripts/ustabasi-affected.sh`.

    python scripts/test_ustabasi_affected.py

Each case is a toy repository with an `origin/main` and one change on top: the
script must say "run" (exit 0) for a change under ustabasi/, for one in a
daemon file the queue loads, committed or not, for an untracked file there and
for every file outside ustabasi/ that the queue's code and tests read (found
in their source here, so the list cannot fall behind them); "nothing changed"
(exit 1) for a change the suite does not read; and "run" again where there is
no origin/main or no merge base to compare with.

Then scripts/check.sh itself, over a stand-in suite: a run with no parts named
leaves the part out and says so when nothing it reads changed, and runs it when
something did or when the run stands in for CI; naming the part always runs it.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ustabasi-affected.sh"
WHO = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
WHO.pop("USTABASI_LOCAL_CI", None)

failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global failures
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}" + (f"\n        {detail}" if not ok and detail else ""))
    if not ok:
        failures += 1


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=WHO,
                   stdin=subprocess.DEVNULL)


def edit(repo: Path, rel: str) -> None:
    """A line added at the end: a comment in every kind of file here."""
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    with (repo / rel).open("a") as f:
        f.write("# changed\n")


def commit(repo: Path, rel: str) -> None:
    edit(repo, rel)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", f"change {rel}")


def toy(tmp: Path, *, remote: bool = True, setup=None) -> Path:
    """A repository with the files the cases touch, its main also `origin/main`."""
    repo = tmp / "repo"
    for rel in ("ustabasi/ustabasi/loop.py", "daemon/divan/push.py", "daemon/divan/server.py",
                "docs/README.md"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("v1\n")
    (repo / "scripts").mkdir()
    shutil.copy(SCRIPT, repo / "scripts" / "ustabasi-affected.sh")
    if setup:
        setup(repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    if remote:
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "switch", "-qc", "work")
    return repo


def decide(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(repo / "scripts" / "ustabasi-affected.sh"), str(repo)],
                          capture_output=True, text=True, env=WHO, stdin=subprocess.DEVNULL, timeout=60)


def case(label: str, change, want: int, words: str, *, remote: bool = True) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        repo = toy(Path(tmp), remote=remote)
        change(repo)
        got = decide(repo)
        check(label, got.returncode == want and words in got.stdout,
              f"exit {got.returncode}: {got.stdout.strip()} {got.stderr.strip()}")


def unrelated_main(repo: Path) -> None:
    """An origin/main with a history of its own, which shares no commit with this one."""
    def out(*args: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                              text=True, env=WHO, input="").stdout.strip()
    empty = out("hash-object", "-t", "tree", "-w", "--stdin")
    git(repo, "update-ref", "refs/remotes/origin/main", out("commit-tree", empty, "-m", "another history"))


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
case("with no merge base to compare with it runs",
     lambda r: (commit(r, "docs/README.md"), unrelated_main(r)), 0, "no merge base")
case("when git cannot list the change it runs",
     lambda r: (commit(r, "docs/README.md"), (r / ".git" / "index").write_bytes(b"not an index")),
     0, "git could not list what changed")

print("\nevery file outside ustabasi/ that the queue's code and tests read is on the list")
# `(ROOT.parent / "docs" / "x.md").read_text()` in a test, where ROOT is
# ustabasi/, and `(REPO / "daemon" / ...).read_text()` in ustabasi/bin, where
# REPO is the checkout: a file read out of this repository, not out of a toy.
READ = re.compile(r'\(\s*(?<![\w.])(?:ROOT\.parent|REPO_DIR\.parent|DIVAN_CHECKOUT|REPO)'
                  r'((?:\s*/\s*"[^"]+")+)\s*\)\s*\.(?:read_text|read_bytes|open)\(')
read = sorted({"/".join(re.findall(r'"([^"]+)"', m.group(1)))
               for f in (ROOT / "ustabasi").rglob("*.py")
               for m in READ.finditer(f.read_text(encoding="utf-8", errors="replace"))})
read = [rel for rel in read if (ROOT / rel).is_file() and not rel.startswith("ustabasi/")]
check(f"the source names files it reads ({len(read)})", bool(read))
for rel in read:
    case(f"{rel} runs it", lambda r, rel=rel: commit(r, rel), 0, f"{rel} changed")

print("\nscripts/check.sh leaves the part out, and says so, only in a run with no parts named")
SKIP_LINE = "skipped ustabasi (nothing it tests changed; CI runs it)"


def stand_in(repo: Path) -> None:
    """check.sh and this list, with a suite that only notes that it ran."""
    shutil.copy(ROOT / "scripts" / "check.sh", repo / "scripts" / "check.sh")
    suite = repo / "ustabasi" / "scripts" / "test.sh"
    suite.parent.mkdir(parents=True)
    suite.write_text('#!/bin/sh\necho ran >> "$SUITE_RAN"\n')
    for d in ("app", "web"):          # installed, so nothing is installed for the other parts
        (repo / d / "node_modules").mkdir(parents=True)


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    repo = toy(tmp, setup=stand_in)
    stubs = tmp / "bin"                # the other parts fail at once, and reach no network
    stubs.mkdir()
    for tool in ("npm", "npx"):
        (stubs / tool).write_text("#!/bin/sh\nexit 1\n")
        (stubs / tool).chmod(0o755)
    ran = tmp / "ran"

    def run_check(*parts: str, **extra: str) -> tuple[str, bool]:
        ran.unlink(missing_ok=True)
        env = {**WHO, "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}", "PYTHON": sys.executable,
               "SUITE_RAN": str(ran), **extra}
        out = subprocess.run(["sh", "scripts/check.sh", *parts], cwd=repo, env=env, stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=300).stdout
        kept = re.search(r"logs kept in (/tmp/divan-check\.\w+)", out)
        if kept:
            shutil.rmtree(kept.group(1), ignore_errors=True)
        return out, ran.exists()

    out, started = run_check()
    check("nothing it reads changed: the part is not started, and its line says so",
          not started and SKIP_LINE in out and "ok      ustabasi" not in out, out[-600:])
    out, started = run_check("ustabasi")
    check("named, it runs whatever changed", started and "ok      ustabasi" in out, out[-600:])
    out, started = run_check(USTABASI_LOCAL_CI="1")
    check("a run in place of CI runs it", started and "ok      ustabasi" in out, out[-600:])
    commit(repo, "ustabasi/ustabasi/loop.py")
    out, started = run_check()
    check("a change under ustabasi/ runs it", started and "ok      ustabasi" in out, out[-600:])

if failures:
    print(f"\n{failures} check(s) failed")
    sys.exit(1)
print("\nall good")
