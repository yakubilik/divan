"""A held CLI's reader survives its own bookkeeping failing.

4 Dec 2026: the disk was full, the holder's state write raised inside the CLI's
reader, and the reader died. The CLI's result never reached the daemon, its exit
was never recorded, and the holder waited on it for a day. Now a failed state
write is logged and the reader goes on, and whatever else breaks, the reader
records the exit and lets the holder stop.
"""
from __future__ import annotations

import asyncio
import errno
import json
import sys
from pathlib import Path

import pytest

from divan import held

pytestmark = pytest.mark.skipif(not held.enabled(), reason="held CLIs are unix-only")

# A CLI that answers one turn, then exits when its stdin closes.
CLI = """
import json, sys
print(json.dumps({"type": "stream_event", "event": {"type": "content_block_start"}}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "result": "hi"}), flush=True)
sys.stdin.read()
"""


class Writer:
    def __init__(self):
        self.frames: list[dict] = []

    def write(self, b: bytes):
        for ln in b.decode().splitlines():
            self.frames.append(json.loads(ln))

    async def drain(self):
        pass

    def close(self):
        pass


@pytest.fixture()
def hdir(tmp_path, monkeypatch):
    monkeypatch.setenv(held.ENV_DIR, str(tmp_path))
    return tmp_path


async def holder() -> tuple[held.Holder, Writer]:
    h = held.Holder("bk-1", "claude", "fp", [])
    h.proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", CLI, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    w = Writer()
    h.writer = w
    return h, w


def lines_of(w: Writer) -> list[dict]:
    return [json.loads(f["l"]) for f in w.frames if "l" in f]


def test_a_full_disk_does_not_stop_the_result_or_the_exit(hdir, monkeypatch):
    def full(self, *a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(Path, "write_text", full)

    async def go():
        h, w = await holder()
        h.in_turn = True
        reader = asyncio.create_task(h.read_cli())
        for _ in range(100):
            if any(o.get("type") == "result" for o in lines_of(w)):
                break
            await asyncio.sleep(0.05)
        assert [o["type"] for o in lines_of(w)] == ["stream_event", "result"]
        assert not h.in_turn and not h.done.is_set()
        await asyncio.wait_for(h.stop("test"), 10)
        await asyncio.wait_for(reader, 5)
        assert h.done.is_set() and h.exit_code == 0
        assert w.frames[-1] == {"x": 0}
    asyncio.run(go())
    log = (hdir / "events.log").read_text().splitlines()
    failed = [ln for ln in log if "state not saved" in ln]
    assert failed and all("No space left on device" in ln for ln in failed)
    assert len(failed) == 2                               # the result and the exit, a line each


def test_a_bookkeeping_error_still_lets_the_holder_stop(hdir, monkeypatch):
    def broken(self, off, o):
        raise RuntimeError("bookkeeping blew up")
    monkeypatch.setattr(held.Holder, "_classify_out", broken)

    async def go():
        h, w = await holder()
        reader = asyncio.create_task(h.read_cli())
        for _ in range(100):
            if len(lines_of(w)) == 2:
                break
            await asyncio.sleep(0.05)
        assert len(lines_of(w)) == 2                      # the lines still go through
        await asyncio.wait_for(h.stop("test"), 10)        # returns, does not hang
        await asyncio.wait_for(reader, 5)
        assert h.done.is_set() and h.exit_code == 0
    asyncio.run(go())
    assert "bookkeeping blew up" in (hdir / "events.log").read_text()
