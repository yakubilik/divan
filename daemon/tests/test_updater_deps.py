"""The updater installs dependencies with whatever this venv has, and does not
retry a commit that could not be installed.

Everything here runs against fake executables and local git repositories: no
network, no real pip or uv, and never the checkout the tests run from.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from divan import updater as upd

DAEMON = Path(upd.__file__).resolve().parents[1]

GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None or sys.platform == "win32",
                                reason="needs git and a POSIX shell")


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _fake_python(bin_dir: Path, log: Path, pip: bool, install_rc: int = 0) -> Path:
    """A stand-in for the venv's interpreter that writes down every call.

    `-m pip --version` answers like a venv with or without pip; `-m pip install`
    exits with `install_rc`; anything else (the import smoke test) succeeds.
    """
    venv = bin_dir / ".venv"
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "pyvenv.cfg").write_text("home = dummy\n")
    return _script(venv / "bin" / "python", f"""echo "python $*" >> "{log}"
if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
  {"" if pip else 'echo "No module named pip" >&2; exit 1'}
  if [ "$3" = "install" ]; then exit {install_rc}; fi
  exit 0
fi
exit 0
""")


def _fake_uv(bin_dir: Path, log: Path, rc: int = 0) -> Path:
    return _script(bin_dir / "uv", f'echo "uv $*" >> "{log}"\nexit {rc}\n')


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A PATH with git and a shell but no real uv, plus a log of fake calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    log.touch()
    path = os.pathsep.join([str(bin_dir), os.path.dirname(GIT), "/usr/bin", "/bin"])
    monkeypatch.setenv("PATH", path)
    if shutil.which("uv") is not None:
        pytest.skip("a real uv sits in a system directory; cannot test without it")
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}.items():
        monkeypatch.setenv(k, v)
    # The panel is somebody else's test; no npm build may start from here.
    monkeypatch.setattr(upd, "panel_needs_build", lambda panel: False)
    # Nor may any test ask PyPI anything.
    async def no_pypi(self, name):
        return None
    monkeypatch.setattr(upd.Updater, "_newest", no_pypi)
    return SimpleNamespace(tmp=tmp_path, bin=bin_dir, log=log)


def _calls(log: Path, word: str) -> list[str]:
    return [l for l in log.read_text().splitlines() if word in l]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run([GIT, *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def _commit_dep(repo: Path, dep: str) -> str:
    (repo / "daemon" / "pyproject.toml").write_text(
        f'[project]\nname = "x"\ndependencies = ["{dep}"]\n', encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-qm", f"deps: {dep}")
    _git(repo, "push", "-q", "origin", "HEAD:main")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repos(env):
    """An origin, the checkout the updater runs in, and a second clone that
    pushes the commits it is to follow."""
    origin = env.tmp / "origin.git"
    _git(env.tmp, "init", "-q", "--bare", "-b", "main", str(origin))
    other = env.tmp / "other"
    _git(env.tmp, "clone", "-q", str(origin), str(other))
    _git(other, "checkout", "-q", "-b", "main")
    (other / "daemon").mkdir()
    start = _commit_dep(other, "a")
    work = env.tmp / "work"
    _git(env.tmp, "clone", "-q", "-b", "main", str(origin), str(work))
    return SimpleNamespace(origin=origin, other=other, work=work, start=start)


def _updater(work: Path, python: Path, announced: list) -> upd.Updater:
    async def announce(ev):
        announced.append(ev)
    u = upd.Updater(SimpleNamespace(auto_update=True), is_idle=lambda: True,
                    announce=announce, request_restart=lambda: None)
    u.root = work
    u.python = str(python)
    return u


# ── 1. which tool installs ───────────────────────────────────────────────────

def test_uv_installs_into_a_venv_without_pip(env, tmp_path):
    py = _fake_python(env.bin, env.log, pip=False)
    _fake_uv(env.bin, env.log)
    u = _updater(tmp_path, py, [])
    ok, _ = asyncio.run(u._install_deps())
    assert ok
    uv = _calls(env.log, "uv ")
    assert uv == [f"uv pip install --quiet --python {py} -e {tmp_path / 'daemon'}"]
    assert not _calls(env.log, "python -m pip install")


def test_pip_installs_when_present_and_uv_is_not(env, tmp_path):
    py = _fake_python(env.bin, env.log, pip=True)
    u = _updater(tmp_path, py, [])
    ok, _ = asyncio.run(u._install_deps())
    assert ok
    assert _calls(env.log, "pip install") == [
        f"python -m pip install --quiet -e {tmp_path / 'daemon'}"]
    assert not _calls(env.log, "uv ")


# ── 2. neither tool ─────────────────────────────────────────────────────────

def test_neither_tool_fails_the_update_and_rolls_back(env, repos):
    py = _fake_python(env.bin, env.log, pip=False)
    _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    res = asyncio.run(u.apply())
    assert res["ok"] is False
    assert "pip" in res["error"] and "uv" in res["error"]
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    assert _git(repos.work, "status", "--porcelain") == ""


# ── 3. a commit that would not install is not retried ────────────────────────

def test_automatic_update_retries_the_same_commit_after_git_unlocks(env, repos):
    u = _updater(repos.work, _fake_python(env.bin, env.log, pip=True), [])
    (repos.other / "note.txt").write_text("New revision")
    _git(repos.other, "add", "note.txt")
    _git(repos.other, "-c", "commit.gpgsign=false", "commit", "-qm", "Update the note")
    _git(repos.other, "push", "-q", "origin", "HEAD:main")
    target = _git(repos.other, "rev-parse", "HEAD")
    lock = repos.work / ".git" / "index.lock"
    lock.touch()
    asyncio.run(u.tick())
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    lock.unlink()
    asyncio.run(u.tick())
    assert _git(repos.work, "rev-parse", "HEAD") == target
    assert u.failed is None


def test_a_failed_commit_is_held_until_origin_moves_or_someone_asks(env, repos):
    py = _fake_python(env.bin, env.log, pip=True, install_rc=1)
    bad = _commit_dep(repos.other, "b")
    announced: list = []
    u = _updater(repos.work, py, announced)

    async def go():
        await u.tick()
        await u.tick()
    asyncio.run(go())
    # Two passes over the same origin/main, one attempt.
    assert len(_calls(env.log, "pip install")) == 1
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    assert "held on" in u.state["error"] and "dependency install failed" in u.state["error"]
    assert u.failed["sha"] == bad
    last = [e for e in announced if e["event"] == "update.available"][-1]
    assert last["error"] == u.state["error"]
    # Held for the loop, not for a person: nothing stands in the way of asking.
    assert not any("failed" in b for b in u.blockers())

    # A person asking is an attempt, held or not.
    async def by_hand():
        await u.check()
        return await u.apply()
    res = asyncio.run(by_hand())
    assert res["ok"] is False
    assert len(_calls(env.log, "pip install")) == 2

    # origin/main moves: the new commit gets its own attempt.
    _commit_dep(repos.other, "c")
    asyncio.run(u.tick())
    assert len(_calls(env.log, "pip install")) == 3


def test_the_loop_says_what_holds_an_update_and_when_nothing_does(env, repos):
    u = _updater(repos.work, _fake_python(env.bin, env.log, pip=True), [])
    held: list = []
    u.held = held.append
    _commit_dep(repos.other, "b")
    _git(repos.work, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "Never pushed")
    asyncio.run(u.tick())
    assert held == [["unpushed commits"]]
    _git(repos.work, "reset", "-q", "--hard", "HEAD~1")
    asyncio.run(u.tick())
    assert held[1:] == [[]]


def test_a_good_commit_clears_the_hold(env, repos):
    py = _fake_python(env.bin, env.log, pip=True, install_rc=1)
    _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    asyncio.run(u.tick())
    assert u.failed is not None
    # The machine gets fixed; the next commit installs and the hold is gone.
    _fake_python(env.bin, env.log, pip=True, install_rc=0)
    good = _commit_dep(repos.other, "c")
    asyncio.run(u.tick())
    assert u.failed is None
    assert u.state["error"] is None
    assert _git(repos.work, "rev-parse", "HEAD") == good


@pytest.mark.parametrize("change", ["dirty", "branch", "commit"])
def test_apply_rechecks_checkout_inside_lock(env, repos, change):
    py = _fake_python(env.bin, env.log, pip=True)
    _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    async def run():
        await u.check()
        if change == "dirty":
            (repos.work / "daemon" / "pyproject.toml").write_text("local edit\n")
        elif change == "branch":
            _git(repos.work, "checkout", "-qb", "local-work")
        else:
            _git(repos.work, "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "local work")
        head = _git(repos.work, "rev-parse", "HEAD")
        result = await u.apply(force=True)
        assert not result["ok"]
        assert _git(repos.work, "rev-parse", "HEAD") == head
        assert not _calls(env.log, "pip install")
    asyncio.run(run())


@pytest.mark.parametrize("failure", ["install", "import"])
def test_preparation_failure_preserves_edits_and_environment(env, repos, monkeypatch, failure):
    py = _fake_python(env.bin, env.log, pip=True)
    original_env = py.parent.parent
    package = original_env / "dummy-package"
    package.write_bytes(b"working package")
    _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    edited = repos.work / "daemon" / "pyproject.toml"
    async def install(root=None, python=None, no_deps=False, pins=()):
        assert root != repos.work
        assert Path(python).parent.parent != original_env
        (Path(python).parent.parent / package.name).write_bytes(b"candidate package")
        edited.write_bytes(b"concurrent local edit\n")
        return failure != "install", "dummy install failure"
    async def smoke(root=None, python=None):
        return False, "dummy import failure"
    monkeypatch.setattr(u, "_install_deps", install)
    monkeypatch.setattr(u, "_smoke", smoke)
    result = asyncio.run(u.apply())
    assert not result["ok"]
    assert edited.read_bytes() == b"concurrent local edit\n"
    assert package.read_bytes() == b"working package"
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    assert subprocess.run([str(py), "-c", "pass"]).returncode == 0
    assert not list(original_env.parent.glob(".venv-update-*"))


def test_edits_during_successful_preparation_prevent_activation(env, repos, monkeypatch):
    py = _fake_python(env.bin, env.log, pip=True)
    _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    async def smoke(root=None, python=None):
        (repos.work / "daemon" / "pyproject.toml").write_bytes(b"keep these bytes\n")
        return True, ""
    monkeypatch.setattr(u, "_smoke", smoke)
    result = asyncio.run(u.apply())
    assert not result["ok"] and "checkout changed" in result["error"]
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    assert (repos.work / "daemon" / "pyproject.toml").read_bytes() == b"keep these bytes\n"
    assert not py.parent.parent.is_symlink()


@pytest.mark.parametrize("conflict", [False, True])
def test_activation_failure_rolls_back_without_overwriting_edits(env, repos, monkeypatch, conflict):
    note = repos.other / "note.txt"
    note.write_text("original\n")
    start = _commit_dep(repos.other, "a")
    _git(repos.work, "pull", "--ff-only")
    py = _fake_python(env.bin, env.log, pip=True)
    target = _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    edit = repos.work / ("daemon/pyproject.toml" if conflict else "note.txt")
    async def install(root=None, python=None, no_deps=False, pins=()):
        if no_deps:
            edit.write_bytes(b"concurrent edit\n")
            return False, "dummy activation failure"
        return True, ""
    monkeypatch.setattr(u, "_install_deps", install)
    result = asyncio.run(u.apply())
    assert not result["ok"]
    assert edit.read_bytes() == b"concurrent edit\n"
    assert _git(repos.work, "rev-parse", "HEAD") == (target if conflict else start)
    assert ("rollback refused" in result["error"]) is conflict
    assert not py.parent.parent.is_symlink()


def test_code_only_update_does_not_replace_environment(env, repos):
    py = _fake_python(env.bin, env.log, pip=True)
    (repos.other / "dummy.py").write_text("VALUE = 1\n")
    target = _commit_dep(repos.other, "a")
    u = _updater(repos.work, py, [])
    result = asyncio.run(u.apply())
    assert result["ok"] and result["pulled"] and result["restarting"]
    assert _git(repos.work, "rev-parse", "HEAD") == target
    assert not _calls(env.log, "pip install")
    assert not py.parent.parent.is_symlink()


def test_environment_activation_keeps_old_runtime_and_stable_entrypoint(tmp_path, monkeypatch):
    env = tmp_path / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    python = env / "bin" / "python"
    site = Path(subprocess.check_output(
        [str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True).strip())
    (site / "dummy_package.py").write_text("VALUE = 'old'\n")
    u = _updater(tmp_path, python, [])
    staged = tmp_path / ".venv-update-dummy"
    shutil.copytree(env, staged, symlinks=True)
    (staged / site.relative_to(env) / "dummy_package.py").write_text("VALUE = 'new'\n")
    def value(executable):
        return subprocess.check_output(
            [str(executable), "-c", "import dummy_package; print(dummy_package.VALUE)"],
            text=True).strip()
    with monkeypatch.context() as patch:
        def fail_link(*args, **kwargs):
            raise OSError("dummy activation failure")
        patch.setattr(Path, "symlink_to", fail_link)
        with pytest.raises(OSError, match="dummy activation failure"):
            u._activate_environment(staged)
        assert value(python) == "old"
    u._activate_environment(staged)
    assert value(python) == "new"
    backups = list(tmp_path.glob(".venv-previous-*"))
    assert len(backups) == 1 and value(backups[0] / "bin" / "python") == "old"
    # Console entrypoints may launch the interpreter at its versioned path.
    # The next update must still replace the installer's stable entrypoint.
    u.python = str(staged / "bin" / "python")
    next_env = tmp_path / ".venv-update-next"
    shutil.copytree(staged, next_env, symlinks=True)
    (next_env / site.relative_to(env) / "dummy_package.py").write_text("VALUE = 'next'\n")
    u._activate_environment(next_env)
    assert env.resolve() == next_env
    assert value(python) == "next"


@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("linked_parent", [False, True])
def test_dependency_generations_are_bounded_across_process_restarts(env, repos, linked, linked_parent):
    original = env.tmp / "runtime"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(original)], check=True)
    python = original / "bin" / "python"
    site = Path(subprocess.check_output(
        [str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        text=True).strip()).relative_to(original)
    (original / site / "dummy_package.py").write_text("VALUE = 'initial'\n")
    selected = env.tmp / "user-selected"
    if linked:
        original.rename(selected)
        original.symlink_to(selected, target_is_directory=True)
    parent = env.tmp
    if linked_parent:
        parent = env.tmp / "alias"
        parent.symlink_to(env.tmp, target_is_directory=True)
        python = parent / original.name / "bin" / "python"
    # Prefix matches and linked contents do not grant the updater ownership.
    unrelated = [env.tmp / "unrelated.txt",
                 env.tmp / ".venv-update-user" / "keep.txt",
                 env.tmp / ".venv-previous-user" / "keep.txt"]
    for path in unrelated:
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"user data")
    (original / "linked-data").symlink_to(unrelated[0])
    worker = env.tmp / "upgrade.py"
    worker.write_text('''import asyncio, json, pathlib, sys
from types import SimpleNamespace
from divan import updater
root, python, site, version, failure = sys.argv[1:]
async def announce(event): pass
u = updater.Updater(SimpleNamespace(auto_update=True), lambda: True, announce, lambda: None)
u.root, u.python = pathlib.Path(root), python
assert u._runtime_environment == pathlib.Path(python).parent.parent.resolve()
updater.panel_needs_build = lambda panel: False
async def install(root=None, python=None, no_deps=False, pins=()):
    staged = pathlib.Path(python).parent.parent
    if no_deps:
        return failure != "fail", "dummy editable install failure"
    (staged / site / "dummy_package.py").write_text("VALUE = " + repr(version) + "\\n")
    # This dependency entrypoint is installed only once, then copied forward.
    entry = staged / "bin" / "dummy-command"
    if not entry.exists():
        entry.write_text("#!" + python + "\\nimport dummy_package; print(dummy_package.VALUE)\\n")
        entry.chmod(0o755)
    return True, ""
async def smoke(root=None, python=None):
    rc, out = await updater._run_child(python, "-B", "-c",
        "import dummy_package; print(dummy_package.VALUE)", timeout=10)
    return rc == 0 and out == version, out
u._install_deps, u._smoke = install, smoke
async def apply():
    await u.check()
    print(json.dumps(await u.apply()), flush=True)
asyncio.run(apply())
for line in sys.stdin:
    if line.strip() == "exit": break
    asyncio.run(apply())
''')
    children = []

    def start(version, failure="ok", executable=python):
        child = subprocess.Popen(
            [str(executable), str(worker), str(repos.work), str(executable),
             str(site), version, failure], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
            # The worker imports divan from a bare venv: point it at this checkout,
            # whatever PYTHONPATH the run was started with.
            "PYTHONPATH": os.pathsep.join(filter(None, [str(DAEMON), os.environ.get("PYTHONPATH")]))})
        children.append(child)
        return child, json.loads(child.stdout.readline())

    def stop(child):
        _, error = child.communicate("exit\n", timeout=10)
        assert child.returncode == 0, error

    def value(executable):
        return subprocess.check_output(
            [str(executable), "-B", "-c", "import dummy_package; print(dummy_package.VALUE)"],
            text=True).strip()

    def owned():
        return {p for p in env.tmp.glob(".venv-update-*")
                if (p / ".divan-update-retention").is_file()}

    try:
        last, last_value = None, "initial"
        for version in ("one", "two-two", "three-three", "four-four-four"):
            target = _commit_dep(repos.other, version)
            # Also exercise a console launcher using a versioned interpreter.
            executable = python if last is None else parent / last.name / "bin" / "python"
            if version == "three-three":
                before, generations = _git(repos.work, "rev-parse", "HEAD"), owned()
                failed, result = start(version, "fail", executable)
                assert not result["ok"] and "dummy editable" in result["error"]
                assert _git(repos.work, "rev-parse", "HEAD") == before
                assert owned() == generations and value(python) == last_value
                stop(failed)
            child, result = start(version, executable=executable)
            assert result["ok"] and result["restarting"], result
            current = original.resolve()
            assert value(python) == version
            assert subprocess.check_output([str(original / "bin" / "dummy-command")],
                                           text=True).strip() == version
            assert owned() == ({current, last} if last else {current})
            if last:
                assert value(last / "bin" / "python") == last_value
            # A second process cannot retire environments while the old updater
            # is still alive, even if its requested restart has not completed.
            next_target = _commit_dep(repos.other, version + "-pending")
            contender, blocked = start(version + "-pending")
            assert not blocked["ok"] and "environment update unavailable" in blocked["error"]
            stop(contender)
            for _ in range(2):
                child.stdin.write("update\n")
                child.stdin.flush()
                blocked = json.loads(child.stdout.readline())
                assert not blocked["ok"] and "restart" in blocked["error"]
            assert _git(repos.work, "rev-parse", "HEAD") == target != next_target
            assert len(owned()) <= 2
            stop(child)
            last, last_value = current, version
            for path in unrelated:
                assert path.read_bytes() == b"user data"
        backups = [p for p in env.tmp.glob(".venv-previous-*")
                   if p.name != ".venv-previous-user"]
        assert len(backups) == 1 and value(backups[0] / "bin" / "python") == "initial"
        assert len([p for p in env.tmp.glob(".venv-update-*") if p.is_dir()]) == 3
        if linked:
            assert value(selected / "bin" / "python") == "initial"
        if linked_parent:
            assert parent.is_symlink() and parent.resolve() == env.tmp
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=10)


def test_pruning_preserves_replaced_paths_and_selected_environments(tmp_path, monkeypatch):
    py = _fake_python(tmp_path, tmp_path / "calls", pip=True)
    u = _updater(tmp_path, py, [])
    active = u._active_environment()
    old = tmp_path / ".venv-update-owned"
    shutil.copytree(active, old, symlinks=True)
    (old / ".divan-update-retention").write_text(json.dumps({
        "origin": str(active), "environment": old.name}))
    monkeypatch.setenv("VIRTUAL_ENV", str(old))
    u._prune_environment(old.name, active)
    assert old.exists()
    monkeypatch.delenv("VIRTUAL_ENV")
    with monkeypatch.context() as patch:
        patch.setattr(sys, "prefix", str(old))
        running = _updater(tmp_path, py, [])
    assert not running._prune_environment(old.name, active)
    assert old.exists()
    selected = tmp_path / "user-selected"
    old.rename(selected)
    old.symlink_to(selected, target_is_directory=True)
    u._prune_environment(old.name, active)
    assert old.is_symlink() and (selected / "pyvenv.cfg").is_file()
    # A user selecting a previous generation must not redirect the active one.
    (selected / ".divan-update-origin").write_text(str(active))
    u.python = str(selected / "bin" / "python")
    with pytest.raises(RuntimeError, match="no longer active"):
        u._lock_environment()
    assert active.is_dir() and not active.is_symlink()


def test_entrypoints_use_the_stable_path_without_touching_link_targets(tmp_path):
    active, current, staged = (tmp_path / name for name in ("runtime", "old", "new"))
    scripts = staged / "bin"
    scripts.mkdir(parents=True)
    activate = scripts / "activate"
    activate.write_text(f'VIRTUAL_ENV="{current}"\n')
    outside = tmp_path / "user-script"
    outside.write_text(f"#!{current}/bin/python\n")
    (scripts / "linked-command").symlink_to(outside)
    # A dummy Windows launcher: only its embedded shebang may change.
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as payload:
        payload.writestr("__main__.py", "print('dummy')\n")
    launcher = scripts / "dummy.exe"
    launcher.write_bytes(b"MZ\0dummy" + f"#!{staged}/Scripts/python.exe\n".encode() + archive.getvalue())
    upd.Updater._stable_entrypoints(staged, current, active)
    assert activate.read_text() == f'VIRTUAL_ENV="{active}"\n'
    assert outside.read_text() == f"#!{current}/bin/python\n"
    assert launcher.read_bytes() == (
        b"MZ\0dummy" + f"#!{active}/Scripts/python.exe\n".encode() + archive.getvalue())
    with zipfile.ZipFile(launcher) as payload:
        assert payload.read("__main__.py") == b"print('dummy')\n"


def test_cleanup_failure_keeps_activation_and_blocks_more_copies(tmp_path, monkeypatch):
    py = _fake_python(tmp_path, tmp_path / "calls", pip=True)
    u = _updater(tmp_path, py, [])
    active = u._active_environment()
    generations = []
    for version in range(3):
        staged = tmp_path / f".venv-update-{version}"
        shutil.copytree(active, staged, symlinks=True)
        generations.append(staged)
        if version == 2:
            def fail_cleanup(path, *args, **kwargs):
                assert path == generations[0]
                raise OSError("dummy cleanup failure")
            with monkeypatch.context() as patch:
                patch.setattr(shutil, "rmtree", fail_cleanup)
                u._activate_environment(staged)
                assert active.resolve() == staged
                with pytest.raises(OSError, match="dummy cleanup failure"):
                    u._lock_environment()
                assert u._environment_lock is None
                assert all(p.exists() for p in generations)
        else:
            u._activate_environment(staged)
    # Recovery removes only the retired generation, retaining current/rollback.
    u._lock_environment()
    try:
        assert not generations[0].exists()
        assert generations[1].exists() and generations[2].exists()
    finally:
        os.close(u._environment_lock)
        u._environment_lock = None


@pytest.mark.parametrize("cancel", [False, True])
def test_interrupted_merge_restores_revision_before_returning(env, repos, monkeypatch, cancel):
    py = _fake_python(env.bin, env.log, pip=True)
    (repos.other / "dummy.py").write_text("VALUE = 1\n")
    _commit_dep(repos.other, "a")
    u = _updater(repos.work, py, [])
    real_git = upd._git
    async def interrupted(root, *args, **kwargs):
        result = await real_git(root, *args, **kwargs)
        if root == repos.work and args[0] == "merge":
            assert result[0] == 0
            if cancel:
                raise asyncio.CancelledError()
            return 124, "dummy hook timeout"
        return result
    monkeypatch.setattr(upd, "_git", interrupted)
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(u.apply())
    else:
        assert not asyncio.run(u.apply())["ok"]
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    assert not u.state["busy"]


@pytest.mark.parametrize("cancels", [1, 2])
def test_cancel_during_environment_switch_keeps_code_and_environment_together(
        env, repos, monkeypatch, cancels):
    py = _fake_python(env.bin, env.log, pip=True)
    target = _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    switching = threading.Event()
    real_activate = u._activate_environment
    def slow_activate(staged):
        switching.set()
        time.sleep(.3)
        real_activate(staged)
    monkeypatch.setattr(u, "_activate_environment", slow_activate)
    async def run():
        task = asyncio.create_task(u.apply())
        while not switching.is_set():
            await asyncio.sleep(.01)
        # A shutdown can cancel the updater, then cancel it again.
        for _ in range(cancels):
            task.cancel()
            await asyncio.sleep(.05)
        with pytest.raises(asyncio.CancelledError):
            await task
    try:
        asyncio.run(run())
        # The switch completed, so the checkout keeps the code it was made for.
        assert _git(repos.work, "rev-parse", "HEAD") == target
        assert py.parent.parent.is_symlink()
        assert not u.state["busy"]
    finally:
        if u._environment_lock is not None:
            os.close(u._environment_lock)
            u._environment_lock = None


def _fake_sdk_python(bin_dir: Path, log: Path, installs: bool = True, cli_ok: bool = True,
                     pip_rc: int = 0) -> Path:
    """A venv interpreter that reports its SDK version from a file in its own
    venv and writes the pinned one there on `pip install ...
    claude-agent-sdk==X` (when `installs`): a copy of the venv answers for
    itself. The bundled-CLI check passes when `cli_ok`; pip exits `pip_rc`."""
    venv = bin_dir / ".venv"
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "pyvenv.cfg").write_text("home = dummy\n")
    (venv / "sdk-version").write_text("1.0\n")
    pinned = 'echo "${a#claude-agent-sdk==}" > "$here/sdk-version"' if installs else ":"
    return _script(venv / "bin" / "python", f"""here=$(cd "$(dirname "$0")/.." && pwd)
echo "python $*" >> "{log}"
if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
  for a in "$@"; do case "$a" in claude-agent-sdk==*) {pinned} ;; esac; done
  case " $* " in *" install "*) exit {pip_rc} ;; esac
  exit 0
fi
case "$*" in
  *claude_models*) exit {0 if cli_ok else 1} ;;
  *importlib.metadata*) cat "$here/sdk-version" ;;
esac
exit 0
""")


def _refreshing(repos, py: Path, monkeypatch, newest):
    restarts: list = []
    asked: list = []
    u = _updater(repos.work, py, [])
    u.request_restart = lambda: restarts.append(1)

    async def pypi(name):
        asked.append(name)
        return newest() if callable(newest) else newest
    monkeypatch.setattr(u, "_newest", pypi)
    return u, restarts, asked


def _release_lock(u: upd.Updater) -> None:
    if u._environment_lock is not None:
        os.close(u._environment_lock)
        u._environment_lock = None


def _age(stamp: Path) -> None:
    """A day goes by."""
    then = time.time() - upd.REFRESH_EVERY_S - 60
    os.utime(stamp, (then, then))


def test_uv_pins_the_release_it_was_given(env, tmp_path):
    py = _fake_python(env.bin, env.log, pip=False)
    _fake_uv(env.bin, env.log)
    u = _updater(tmp_path, py, [])
    asyncio.run(u._install_deps(pins=("claude-agent-sdk==2.0",)))
    assert _calls(env.log, "uv ") == [
        f"uv pip install --quiet --python {py} -e {tmp_path / 'daemon'} claude-agent-sdk==2.0"]


def test_the_newest_day_old_plain_release_is_the_one_chosen():
    day = 24 * 3600
    now = 1_800_000_000

    def files(age, yanked=False):
        when = time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime(now - age))
        return [{"upload_time_iso_8601": when, "yanked": yanked}]
    releases = {"0.2.9": files(9 * day), "0.2.10": files(2 * day), "0.2.11": files(3600),
                "0.2.12rc1": files(5 * day), "0.2.13": files(5 * day, yanked=True), "0.3.0": []}
    assert upd.newest_release(releases, now - day) == "0.2.10"
    assert upd.newest_release({"0.2.11": files(3600)}, now - day) == ""
    assert upd.release_key("0.2.10") > upd.release_key("0.2.9") == upd.release_key("0.2.9rc1")


def test_a_newer_sdk_is_installed_in_a_copy_switched_to_and_restarted(env, repos, monkeypatch):
    py = _fake_sdk_python(env.bin, env.log)
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")
    try:
        asyncio.run(u.tick())
        venv = py.parent.parent
        assert venv.is_symlink() and (venv / "sdk-version").read_text().strip() == "2.0"
        assert _calls(env.log, "claude-agent-sdk==2.0") and _calls(env.log, "claude_models")
        assert restarts == [1] and asked == ["claude-agent-sdk"]
        assert _git(repos.work, "rev-parse", "HEAD") == repos.start
        assert u.failed is None and u.state["last_update"]["upgraded"] == ["claude-agent-sdk==2.0"]
        # Once a day: the next interval, or the restarted process, only reads the stamp.
        _release_lock(u)
        restarted, _, asked_after = _refreshing(repos, py, monkeypatch, "2.0")
        asyncio.run(restarted.tick())
        assert asked_after == []
        # A day later the copy that runs now is the newest: nothing to do.
        _age(env.bin / ".venv-refreshed")
        asyncio.run(restarted.tick())
        assert asked_after == ["claude-agent-sdk"] and len(_calls(env.log, "claude-agent-sdk==")) == 1
    finally:
        _release_lock(u)


def test_an_sdk_already_newest_costs_no_copy_and_no_restart(env, repos, monkeypatch):
    py = _fake_sdk_python(env.bin, env.log)
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "1.0")
    asyncio.run(u.tick())
    assert asked == ["claude-agent-sdk"] and restarts == []
    assert not _calls(env.log, "pip install")
    assert not list(env.bin.glob(".venv-update-*"))
    assert (env.bin / ".venv-refreshed").exists()


@pytest.mark.parametrize("failure", ["pip", "install", "cli"])
def test_a_release_that_fails_two_days_running_is_written_down(env, repos, monkeypatch, failure):
    py = _fake_sdk_python(env.bin, env.log, installs=failure != "install", cli_ok=failure != "cli",
                          pip_rc=int(failure == "pip"))
    newest = ["2.0"]
    u, restarts, asked = _refreshing(repos, py, monkeypatch, lambda: newest[0])
    stamp = env.bin / ".venv-refreshed"
    venv = py.parent.parent
    for day, marks in ((1, ["claude-agent-sdk==2.0?"]),
                       (2, ["claude-agent-sdk==2.0", "claude-agent-sdk==2.0?"])):
        asyncio.run(u.tick())
        assert restarts == [] and not venv.is_symlink()
        assert (venv / "sdk-version").read_text().strip() == "1.0"
        assert not list(env.bin.glob(".venv-update-*")) and u._environment_lock is None
        assert u.failed is None and not any("failed" in b for b in u.blockers())
        assert sorted(stamp.read_text().split()) == marks
        assert len(_calls(env.log, "claude-agent-sdk==2.0")) == day
        _age(stamp)
    asyncio.run(u.tick())
    assert len(_calls(env.log, "claude-agent-sdk==2.0")) == 2
    # A newer release gets its own try.
    newest[0] = "3.0"
    _age(stamp)
    asyncio.run(u.tick())
    assert _calls(env.log, "claude-agent-sdk==3.0")


def test_a_failure_that_may_pass_spends_the_day_and_one_strike(env, repos, monkeypatch):
    py = _fake_sdk_python(env.bin, env.log, pip_rc=1)
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")
    asyncio.run(u.tick())
    stamp = env.bin / ".venv-refreshed"
    assert restarts == [] and stamp.read_text().split() == ["claude-agent-sdk==2.0?"]
    assert u.failed is None and not list(env.bin.glob(".venv-update-*"))
    asyncio.run(u.tick())
    assert len(_calls(env.log, "claude-agent-sdk==2.0")) == 1
    # Tomorrow the same release is tried again; this time the download holds.
    _fake_sdk_python(env.bin, env.log)
    _age(stamp)
    try:
        asyncio.run(u.tick())
        assert restarts == [1] and len(_calls(env.log, "claude-agent-sdk==2.0")) == 2
        assert stamp.read_text().split() == []
    finally:
        _release_lock(u)


def test_a_failure_outside_the_install_spends_the_day_too(env, repos, monkeypatch):
    py = _fake_sdk_python(env.bin, env.log)
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(upd.shutil, "copytree", full)
    asyncio.run(u.tick())
    asyncio.run(u.tick())
    assert asked == ["claude-agent-sdk"] and restarts == [] and u._environment_lock is None
    assert (env.bin / ".venv-refreshed").read_text().split() == []


def test_a_commit_that_arrives_meanwhile_goes_first_and_alone(env, repos):
    py = _fake_sdk_python(env.bin, env.log)
    u = _updater(repos.work, py, [])
    _commit_dep(repos.other, "b")
    asyncio.run(u.check())
    res = asyncio.run(u.apply(pins=("claude-agent-sdk==2.0",)))
    assert not res["ok"] and res["passing"]
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    assert u.failed is None and not _calls(env.log, "pip install")


def test_a_pypi_answer_without_releases_is_said_and_counts_as_nothing_newer(monkeypatch, caplog):
    class Answer:
        def raise_for_status(self): pass
        def json(self): return {"info": {"version": "9.9"}}

    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url): return Answer()
    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    u = upd.Updater(SimpleNamespace(auto_update=True), lambda: True, None, lambda: None)
    with caplog.at_level("WARNING", logger="rac.updater"):
        assert asyncio.run(u._newest("claude-agent-sdk")) == ""
    assert "no longer lists the releases" in caplog.text


def test_the_sdk_check_starts_the_bundled_cli_for_real(tmp_path):
    """The command `_sdk_works` runs, in a real interpreter, against an SDK
    whose bundled CLI answers the way Claude Code does, and one whose does not."""
    root = tmp_path / "root"
    (root / "daemon").mkdir(parents=True)
    (root / "daemon" / "divan").symlink_to(DAEMON / "divan", target_is_directory=True)
    bundled = root / "daemon" / "claude_agent_sdk" / "_bundled"
    bundled.mkdir(parents=True)
    (bundled.parent / "__init__.py").write_text("")
    answer = json.dumps({"type": "control_response", "response": {"request_id": "models", "response": {
        "models": [{"value": "opus", "resolvedModel": "claude-opus-9", "displayName": "Opus 9",
                    "description": "Opus 9 · the newest"}]}}})
    cli = _script(bundled / "claude", f"read line\nprintf '%s\\n' '{answer}'\n")
    u = upd.Updater(SimpleNamespace(auto_update=True), lambda: True, None, lambda: None)
    assert asyncio.run(u._sdk_works(root, sys.executable)) == (True, "")
    _script(cli, "exit 1\n")
    ok, _ = asyncio.run(u._sdk_works(root, sys.executable))
    assert not ok


def test_what_only_stands_in_the_way_leaves_the_day_unspent(env, repos, monkeypatch):
    py = _fake_sdk_python(env.bin, env.log)
    stamp = env.bin / ".venv-refreshed"
    # PyPI cannot be reached.
    u, restarts, asked = _refreshing(repos, py, monkeypatch, None)
    asyncio.run(u.tick())
    asyncio.run(u.tick())
    assert asked == ["claude-agent-sdk"] * 2 and not stamp.exists()
    # A turn began between the look and the install.
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")
    idle = iter([True, False])
    u.is_idle = lambda: next(idle, False)
    asyncio.run(u.tick())
    assert asked == ["claude-agent-sdk"] and restarts == [] and not _calls(env.log, "pip install")
    assert not stamp.exists()
    # Somebody's uncommitted work: not even looked.
    (repos.work / "daemon" / "pyproject.toml").write_text("edited\n")
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")
    asyncio.run(u.tick())
    assert asked == [] and not stamp.exists() and not _calls(env.log, "pip install")


def test_failed_switch_with_cancel_pending_rolls_back(env, repos, monkeypatch):
    py = _fake_python(env.bin, env.log, pip=True)
    _commit_dep(repos.other, "b")
    u = _updater(repos.work, py, [])
    switching = threading.Event()
    staged = []
    def failing_activate(path):
        staged.append(path)
        switching.set()
        time.sleep(.3)
        raise OSError("dummy switch failure")
    monkeypatch.setattr(u, "_activate_environment", failing_activate)
    async def run():
        task = asyncio.create_task(u.apply())
        while not switching.is_set():
            await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())
    assert _git(repos.work, "rev-parse", "HEAD") == repos.start
    assert not py.parent.parent.is_symlink()
    assert staged and not staged[0].exists()
    assert u._environment_lock is None
    assert not u.state["busy"]


def test_non_main_branch_and_detached_head_are_not_fast_forwarded(env, repos, monkeypatch):
    py = _fake_sdk_python(env.bin, env.log)
    _commit_dep(repos.other, "a2")
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")

    for checkout, expected_blocker in (
        (["checkout", "-q", "--detach", repos.start], "detached HEAD"),
        (["checkout", "-q", "-b", "my-fix", repos.start], "on branch my-fix, not main"),
    ):
        _git(repos.work, *checkout)
        asyncio.run(u.tick())
        assert expected_blocker in u.blockers()
        assert _git(repos.work, "rev-parse", "HEAD") == repos.start
        assert asked == [] and restarts == []
        res = asyncio.run(u.apply(force=True))
        assert not res["ok"]
        assert _git(repos.work, "rev-parse", "HEAD") == repos.start


def test_background_apply_survives_caller_disconnect_and_check_answers_while_busy(
    env, repos, monkeypatch
):
    py = _fake_python(env.bin, env.log, pip=True)
    (repos.other / "note.txt").write_text("v2\n")
    target = _commit_dep(repos.other, "a")
    restarts: list[int] = []
    u = _updater(repos.work, py, [])
    u.request_restart = lambda: restarts.append(1)

    in_build = asyncio.Event()
    finish_build = asyncio.Event()
    monkeypatch.setattr(upd, "panel_needs_build", lambda _panel: True)

    async def fake_build_panel(_root):
        in_build.set()
        await finish_build.wait()
        return True, target[:7]

    monkeypatch.setattr(upd, "build_panel", fake_build_panel)

    async def go():
        caller = asyncio.create_task(u.apply_in_background())
        await in_build.wait()
        # A status refresh while the update runs returns busy at once.
        status = await asyncio.wait_for(u.check(), timeout=0.2)
        assert status["busy"] is True
        # Disconnecting the client cancels only the caller, not the daemon's update task.
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert u._apply_task is not None and not u._apply_task.done()
        finish_build.set()
        res = await u._apply_task
        assert res["ok"] and res["restarting"]

    asyncio.run(go())
    assert _git(repos.work, "rev-parse", "HEAD") == target
    assert restarts == [1]


def test_abandoned_restart_knows_it_runs_old_code_and_restarts_when_free(env, repos):
    py = _fake_python(env.bin, env.log, pip=True)
    (repos.other / "note.txt").write_text("v2\n")
    target = _commit_dep(repos.other, "a")
    idle = [True]
    restarts: list[int] = []
    u = _updater(repos.work, py, [])
    u.is_idle = lambda: idle[0]
    u.request_restart = lambda: restarts.append(1)

    res = asyncio.run(u.apply())
    assert res["ok"] and restarts == [1]
    assert u.state["running"]["sha"] == repos.start
    assert u.state["local"]["sha"] == target
    assert u.state["restart_pending"] is True

    # Simulate a turn that outlasted the drain: the daemon is still running old code.
    idle[0] = False
    asyncio.run(u.tick())
    assert restarts == [1]
    assert u.state["restart_pending"] is True
    assert "restart pending" in u.blockers()
    assert "already up to date" not in u.blockers()

    # Once the turn finishes, the next pass restarts onto the new commit.
    idle[0] = True
    asyncio.run(u.tick())
    assert restarts == [1, 1]


def test_failed_panel_build_is_held_per_commit_and_does_not_block_sdk_refresh(
    env, repos, monkeypatch
):
    py = _fake_sdk_python(env.bin, env.log)
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")
    prior_update = {"at": 123.0, "from": "0000000", "to": repos.start[:7], "pulled": True,
                    "web": True, "error": None, "upgraded": []}
    u.state["last_update"] = prior_update
    builds: list[int] = []
    monkeypatch.setattr(upd, "panel_needs_build", lambda _panel: True)

    async def broken_panel(_root):
        builds.append(1)
        return False, "Node is too old for vite"

    monkeypatch.setattr(upd, "build_panel", broken_panel)
    try:
        asyncio.run(u.tick())
        assert len(builds) == 1
        assert u.state["last_update"] == prior_update
        assert u.web_failed and u.web_failed["sha"] == repos.start
        # Next pass holds the broken panel build and proceeds to the daily SDK refresh.
        asyncio.run(u.tick())
        assert len(builds) == 1
        assert asked == ["claude-agent-sdk"]
        assert restarts == [1]
    finally:
        _release_lock(u)


def test_windows_busy_venv_defers_junction_switch_until_process_exit(tmp_path, monkeypatch):
    active = tmp_path / ".venv"
    (active / "Scripts").mkdir(parents=True)
    (active / "pyvenv.cfg").write_text("home = dummy\n")
    py = active / "Scripts" / "python.exe"
    py.write_bytes(b"MZ")
    staged = tmp_path / ".venv-update-win"
    shutil.copytree(active, staged)

    u = _updater(tmp_path, py, [])
    spawned: list[list[str]] = []

    def locked_rename(self, dst):
        if self == active:
            raise PermissionError(13, "Access is denied")
        return os.replace(self, dst)

    monkeypatch.setattr(upd.Updater, "_is_windows", staticmethod(lambda: True))
    monkeypatch.setattr(Path, "rename", locked_rename)
    monkeypatch.setattr(upd.subprocess, "Popen", lambda cmd, **kw: spawned.append(list(cmd)))

    u._activate_environment(staged)
    marker = tmp_path / ".venv-switch.json"
    assert marker.is_file()
    data = json.loads(marker.read_text())
    assert (data["pid"], data["active"], data["staged"]) == (os.getpid(), str(active), str(staged))
    assert len(spawned) == 1 and spawned[0][0] == "powershell.exe"


def test_tick_with_restart_owed_requests_restart_without_running_refresh(
    env, repos, monkeypatch
):
    py = _fake_sdk_python(env.bin, env.log)
    u, restarts, asked = _refreshing(repos, py, monkeypatch, "2.0")
    stamp = env.bin / ".venv-refreshed"
    stamp.write_text("", encoding="utf-8")
    _age(stamp)
    old_mtime = stamp.stat().st_mtime
    refresh_calls: list[int] = []
    real_refresh = u.refresh

    async def spy_refresh():
        refresh_calls.append(1)
        return await real_refresh()

    monkeypatch.setattr(u, "refresh", spy_refresh)
    u._lock_environment()
    try:
        asyncio.run(u.tick())
        assert restarts == [1]
        assert refresh_calls == []
        assert asked == []
        assert stamp.stat().st_mtime == old_mtime
    finally:
        _release_lock(u)
