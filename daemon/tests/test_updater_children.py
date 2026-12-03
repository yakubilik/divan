"""Updater commands own and reap disposable local helper processes."""
import asyncio
import os
import sys

import pytest

from divan import updater

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX process group fixture")


@pytest.mark.parametrize("cancel", [False, True])
def test_command_stops_its_child_before_returning(tmp_path, cancel):
    child = tmp_path / "child.py"
    child.write_text('''import pathlib, signal, sys, time
root = pathlib.Path(sys.argv[1])
def stop(*args):
    (root / "child-stopped").touch()
    raise SystemExit(0)
signal.signal(signal.SIGTERM, stop)
(root / "child-ready").touch()
while True: time.sleep(.01)
''')
    parent = tmp_path / "parent.py"
    parent.write_text('''import pathlib, signal, subprocess, sys, time
root = pathlib.Path(sys.argv[1])
child = subprocess.Popen([sys.executable, str(root / "child.py"), str(root)])
def stop(*args):
    child.wait()
    (root / "parent-stopped").touch()
    raise SystemExit(0)
signal.signal(signal.SIGTERM, stop)
while True: time.sleep(.01)
''')
    async def run():
        task = asyncio.create_task(updater._run_child(
            sys.executable, str(parent), str(tmp_path), timeout=5 if cancel else .5))
        try:
            if cancel:
                async with asyncio.timeout(3):
                    while not (tmp_path / "child-ready").exists():
                        await asyncio.sleep(.01)
                task.cancel()
            with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
                await task
            assert (tmp_path / "child-stopped").exists()
            assert (tmp_path / "parent-stopped").exists()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_command_escalates_when_helper_ignores_termination(monkeypatch):
    monkeypatch.setattr(updater, "CHILD_GRACE_S", .02)
    async def run():
        started = asyncio.get_running_loop().time()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(updater._run_child(
                sys.executable, "-c",
                "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(20)",
                timeout=.2), 2)
        assert asyncio.get_running_loop().time() - started < 1
    asyncio.run(run())
