"""An update leaves the panel's old files for the tabs that are still on them.

A tab fetches parts of the panel (a dictation's glow, a diagram, the terminal)
long after it was opened, under the names of the build it loaded. Runs against
a fake npm: no network, no real build.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from divan import updater as upd

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")

DAY = 86400


@pytest.fixture
def build(tmp_path, monkeypatch):
    """Runs `build_panel` for a build made of the files named."""
    root, bin_dir = tmp_path / "repo", tmp_path / "bin"
    (root / "web").mkdir(parents=True)
    (root / "web" / "package.json").write_text("{}")
    bin_dir.mkdir()
    npm = bin_dir / "npm"
    # `npm run build -- --outDir <dir> --emptyOutDir`: <dir> is the fifth word.
    npm.write_text('#!/bin/sh\n[ "$1" = run ] || exit 0\nmkdir -p "$5/assets"\necho page > "$5/index.html"\n'
                   f'for f in $(cat "{tmp_path}/files"); do echo "$f new" > "$5/assets/$f"; done\n')
    npm.chmod(0o755)
    monkeypatch.setattr(upd.shutil, "which", lambda name: str(npm) if name == "npm" else None)
    monkeypatch.setattr(upd, "PANEL_DIR", tmp_path / "webui")

    async def revision(_root):
        return {"sha": "abc1234567"}
    monkeypatch.setattr(upd, "revision", revision)

    def run(*files: str) -> set[str]:
        (tmp_path / "files").write_text(" ".join(files))
        ok, detail = asyncio.run(upd.build_panel(root))
        assert ok, detail
        return {p.name for p in (upd.PANEL_DIR / "assets").iterdir()}
    return run


def _stamp() -> dict:
    return json.loads((upd.PANEL_DIR / upd.STAMP).read_text())


def _age(name: str, days: float) -> None:
    stamp = _stamp()
    stamp["kept"][name] = time.time() - days * DAY
    (upd.PANEL_DIR / upd.STAMP).write_text(json.dumps(stamp))


def test_the_last_builds_files_are_still_there(build):
    assert build("glow-1.js", "same.js") == {"glow-1.js", "same.js"}
    assert _stamp()["kept"] == {}
    assert build("glow-2.js", "same.js") == {"glow-1.js", "glow-2.js", "same.js"}
    assert (upd.PANEL_DIR / "assets" / "same.js").read_text() == "same.js new\n"
    assert set(_stamp()["kept"]) == {"glow-1.js"}


def test_they_go_a_week_after_they_were_replaced(build):
    build("glow-1.js")
    build("glow-2.js")
    _age("glow-1.js", 6)
    before = _stamp()["kept"]["glow-1.js"]
    # Kept through another update, still counted from when it was replaced.
    assert build("glow-3.js") == {"glow-1.js", "glow-2.js", "glow-3.js"}
    assert _stamp()["kept"]["glow-1.js"] == before
    _age("glow-1.js", 8)
    assert build("glow-4.js") == {"glow-2.js", "glow-3.js", "glow-4.js"}


def test_a_file_that_comes_back_is_the_builds_own_again(build):
    build("glow-1.js")
    build("glow-2.js")
    _age("glow-1.js", 6)
    build("glow-1.js")
    assert set(_stamp()["kept"]) == {"glow-2.js"}


@pytest.mark.parametrize("stamp", ["", "[]", '{"sha": "x"}', '{"kept": {"glow-1.js": "soon"}}'])
def test_a_stamp_that_cannot_be_read_keeps_the_files(build, stamp):
    build("glow-1.js")
    (upd.PANEL_DIR / upd.STAMP).write_text(stamp)
    assert build("glow-2.js") == {"glow-1.js", "glow-2.js"}


def test_a_file_that_cannot_be_copied_does_not_hold_the_update(build, monkeypatch):
    build("glow-1.js")

    def full(_src, dst):
        Path(dst).write_text("half")
        raise OSError("no space left on device")
    monkeypatch.setattr(upd.shutil, "copy2", full)
    assert build("glow-2.js") == {"glow-2.js"}


def test_interrupted_panel_build_cleans_staging_and_is_gitignored(tmp_path, monkeypatch):
    import subprocess
    repo_root = Path(upd.__file__).resolve().parents[2]
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "daemon/divan/webui.build-12345/index.html"],
        cwd=repo_root,
    )
    assert ignored.returncode == 0

    root, bin_dir = tmp_path / "repo", tmp_path / "bin"
    (root / "web").mkdir(parents=True)
    (root / "web" / "package.json").write_text("{}")
    bin_dir.mkdir()
    panel_parent = tmp_path / "divan_pkg"
    panel_parent.mkdir()
    monkeypatch.setattr(upd, "PANEL_DIR", panel_parent / "webui")
    stale = panel_parent / "webui.build-old"
    stale.mkdir()
    (stale / "leftover.txt").write_text("stale")

    started = tmp_path / "started"
    npm = bin_dir / "npm"
    npm.write_text(
        "#!/bin/sh\n"
        '[ "$1" = run ] || exit 0\n'
        'mkdir -p "$5"\n'
        'echo partial > "$5/partial.txt"\n'
        f'touch "{started}"\n'
        "sleep 10\n"
    )
    npm.chmod(0o755)
    monkeypatch.setattr(upd.shutil, "which", lambda name: str(npm) if name == "npm" else None)

    async def go():
        task = asyncio.create_task(upd.build_panel(root))
        while not started.exists():
            await asyncio.sleep(0.02)
        assert not stale.exists()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert not list(panel_parent.glob("webui.build-*"))


def test_concurrent_panel_build_skips_freshened_panel_and_closes_lock_on_cancel(tmp_path, monkeypatch):
    import builtins
    import fcntl

    root, bin_dir = tmp_path / "repo", tmp_path / "bin"
    (root / "web").mkdir(parents=True)
    (root / "web" / "package.json").write_text("{}")
    bin_dir.mkdir()
    panel_parent = tmp_path / "divan_pkg"
    panel_parent.mkdir()
    monkeypatch.setattr(upd, "PANEL_DIR", panel_parent / "webui")

    async def revision(_root):
        return {"sha": "abc1234567"}
    monkeypatch.setattr(upd, "revision", revision)

    entered = tmp_path / "entered"
    release_gate = tmp_path / "release"
    runs_log = tmp_path / "runs.log"
    npm = bin_dir / "npm"
    npm.write_text(
        "#!/bin/sh\n"
        '[ "$1" = run ] || exit 0\n'
        f'echo build >> "{runs_log}"\n'
        f'touch "{entered}"\n'
        f'while [ ! -e "{release_gate}" ]; do sleep 0.02; done\n'
        'mkdir -p "$5/assets"\n'
        'echo page > "$5/index.html"\n'
    )
    npm.chmod(0o755)
    monkeypatch.setattr(upd.shutil, "which", lambda name: str(npm) if name == "npm" else None)

    opened_locks = []
    real_open = builtins.open

    def tracking_open(file, *args, **kwargs):
        fh = real_open(file, *args, **kwargs)
        if Path(file).name == ".panel-build.lock":
            opened_locks.append(fh)
        return fh

    monkeypatch.setattr(builtins, "open", tracking_open)

    async def concurrent():
        t1 = asyncio.create_task(upd.build_panel(root))
        while not entered.exists():
            await asyncio.sleep(0.02)
        t2 = asyncio.create_task(upd.build_panel(root))
        await asyncio.sleep(0.1)
        release_gate.write_text("go")
        r1, r2 = await asyncio.gather(t1, t2)
        assert r1 == (True, "abc1234") and r2 == (True, "abc1234")
        r3 = await upd.build_panel(root, if_stale=True)
        assert r3 == (True, "abc1234")

    asyncio.run(concurrent())
    assert runs_log.read_text().splitlines() == ["build"]
    assert all(fh.closed for fh in opened_locks)

    # Cancelling while waiting on an externally held lock closes .panel-build.lock cleanly.
    opened_locks.clear()
    lock_path = panel_parent / ".panel-build.lock"
    holder = real_open(lock_path, "a+")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        async def cancelled():
            task = asyncio.create_task(upd.build_panel(root))
            await asyncio.sleep(0.12)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(cancelled())
    finally:
        holder.close()
    assert len(opened_locks) == 1 and opened_locks[0].closed
