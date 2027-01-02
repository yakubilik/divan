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
