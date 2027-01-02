"""PTY master close ordering and bounded reaper wait in divan/term.py.

On macOS, an exiting login shell can sit in `ptsclose` (`?Es`, P_WEXIT) waiting
for the pty master fd to close. `Terms._ended` must therefore close `t.master`
after draining and flushing output and strictly before `await self._wait(t)`,
never double-closing a reused fd in `finally` even when flushing raises, and
`Terms._wait` must bound both its SIGKILL polling loop and `proc.wait`.
"""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from divan import term

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX pty only")


def _fd_identity(fd: int) -> tuple[int, int, int] | None:
    try:
        st = os.fstat(fd)
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_rdev)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def test_ended_closes_master_after_flush_and_before_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    sent: list[dict] = []

    async def send(_ws: object, payload: dict) -> None:
        sent.append(payload)

    async def run() -> None:
        terms = term.Terms(send)
        t = terms.open("ws-1", "alice", "dev-1", {"cols": 80, "rows": 24}, str(tmp_path))
        fd = t.master
        ident = _fd_identity(fd)
        assert ident is not None

        await terms.write(t, "echo before-close\n")
        await asyncio.sleep(0.05)

        real_close = term.os.close
        real_flush = terms._flush
        real_wait = terms._wait
        closes: list[tuple[int, int, int] | None] = []
        reused: int | None = None
        reused_ident: tuple[int, int, int] | None = None
        state: dict[str, bool] = {}

        def spy_close(closed_fd: int) -> None:
            nonlocal reused, reused_ident
            if closed_fd == fd:
                pre = _fd_identity(closed_fd)
                if pre == ident or pre is None or (reused == fd and pre == reused_ident):
                    closes.append(pre)
                real_close(closed_fd)
                if pre == ident and reused is None:
                    reused = os.open(os.devnull, os.O_RDONLY)
                    reused_ident = _fd_identity(reused)
                return
            real_close(closed_fd)

        async def spy_flush(t_arg: term.Term, final: bool = False) -> None:
            if final and t_arg is t:
                state["open_in_flush"] = _fd_identity(fd) == ident
            await real_flush(t_arg, final=final)

        async def spy_wait(t_arg: term.Term) -> int | None:
            if t_arg is t:
                state["closed_in_wait"] = _fd_identity(fd) != ident and len(closes) == 1
            return await real_wait(t_arg)

        monkeypatch.setattr(term.os, "close", spy_close)
        monkeypatch.setattr(terms, "_flush", spy_flush)
        monkeypatch.setattr(terms, "_wait", spy_wait)
        try:
            await terms.close(t, "ws-1")
            assert state.get("open_in_flush") is True
            assert state.get("closed_in_wait") is True
            assert len(closes) == 1
            assert reused is not None and _fd_identity(reused) == reused_ident
            assert not _alive(t.pid)
        finally:
            await terms.close_all()
            if reused is not None:
                try:
                    real_close(reused)
                except OSError:
                    pass

    asyncio.run(run())
    outputs = "".join(p["data"]["data"] for p in sent if p["event"] == "term.output")
    assert "before-close" in outputs
    assert any(p["event"] == "term.exit" for p in sent)


@pytest.mark.parametrize("exc_cls", [RuntimeError, asyncio.CancelledError])
def test_ended_flush_failure_closes_master_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc_cls: type[BaseException]
) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")

    async def send(_ws: object, _payload: dict) -> None:
        return None

    async def run() -> None:
        terms = term.Terms(send)
        t = terms.open("ws-1", "alice", "dev-1", {"cols": 80, "rows": 24}, str(tmp_path))
        fd = t.master
        ident = _fd_identity(fd)
        assert ident is not None

        real_close = term.os.close
        closes: list[tuple[int, int, int] | None] = []
        reused: int | None = None
        reused_ident: tuple[int, int, int] | None = None

        def spy_close(closed_fd: int) -> None:
            nonlocal reused, reused_ident
            if closed_fd == fd:
                pre = _fd_identity(closed_fd)
                if pre == ident or pre is None or (reused == fd and pre == reused_ident):
                    closes.append(pre)
                real_close(closed_fd)
                if pre == ident and reused is None:
                    reused = os.open(os.devnull, os.O_RDONLY)
                    reused_ident = _fd_identity(reused)
                return
            real_close(closed_fd)

        async def failing_flush(_t: term.Term, final: bool = False) -> None:
            if final:
                raise exc_cls("injected flush failure")

        monkeypatch.setattr(term.os, "close", spy_close)
        monkeypatch.setattr(terms, "_flush", failing_flush)
        try:
            if exc_cls is asyncio.CancelledError:
                with pytest.raises(asyncio.CancelledError):
                    await terms.close(t, "ws-1")
            else:
                await terms.close(t, "ws-1")
            assert len(closes) == 1
            assert reused is not None and _fd_identity(reused) == reused_ident
            assert t.id not in terms.terms
        finally:
            term._reap_now(t)
            await terms.close_all()
            if reused is not None:
                try:
                    real_close(reused)
                except OSError:
                    pass
        assert not _alive(t.pid)

    asyncio.run(run())


def test_wait_terminates_and_warns_when_exited_stays_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setattr(term, "KILL_GRACE_S", 0.04)
    monkeypatch.setattr(term, "KILL_WAIT_S", 0.06)
    monkeypatch.setattr(term, "_exited", lambda _pid: False)

    async def send(_ws: object, _payload: dict) -> None:
        return None

    async def run() -> None:
        terms = term.Terms(send)
        t = terms.open("ws-1", "alice", "dev-1", {"cols": 80, "rows": 24}, str(tmp_path))
        real_proc_wait = t.proc.wait

        def stuck_wait(timeout: float | None = None) -> int:
            assert timeout is not None and timeout <= 0.5
            time.sleep(timeout)
            raise subprocess.TimeoutExpired(t.proc.args, timeout)

        monkeypatch.setattr(t.proc, "wait", stuck_wait)
        began = time.monotonic()
        try:
            with caplog.at_level(logging.WARNING, logger="rac.term"):
                await terms.close(t, "ws-1")
            took = time.monotonic() - began
            assert took < 1.5
            assert any("could not be reaped" in r.getMessage() for r in caplog.records)
        finally:
            monkeypatch.setattr(t.proc, "wait", real_proc_wait)
            try:
                real_proc_wait(timeout=2.0)
            except subprocess.SubprocessError:
                pass
            await terms.close_all()
        assert not _alive(t.pid)

    asyncio.run(run())


def test_writes_keep_order_and_steady_progress_renews_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setattr(term, "WRITE_WAIT_S", 0.04)

    async def send(_ws: object, _payload: dict) -> None:
        return None

    async def run() -> None:
        terms = term.Terms(send)
        t = terms.open("ws-1", "alice", "dev-1", {"cols": 80, "rows": 24}, str(tmp_path))
        delivered = bytearray()
        real_write = term.os.write
        step = 0
        stalled = False

        def controlled_write(fd: int, data: bytes | memoryview) -> int:
            nonlocal step
            if fd != t.master:
                return real_write(fd, data)
            if stalled:
                raise BlockingIOError
            step += 1
            if step % 2 == 1:
                raise BlockingIOError
            chunk = bytes(data[:4])
            delivered.extend(chunk)
            return len(chunk)

        monkeypatch.setattr(term.os, "write", controlled_write)
        try:
            paste = "ABCDEFGHIJKLMNOPQRSTUVWX"  # 6 chunks * ~10ms > WRITE_WAIT_S (40ms)
            first = asyncio.create_task(terms.write(t, paste))
            await asyncio.sleep(0.015)
            second = asyncio.create_task(terms.write(t, "!"))
            assert await first == len(paste)
            assert await second == 1
            assert delivered.decode() == paste + "!"

            stalled = True
            delivered.clear()
            with pytest.raises(term.Err) as exc:
                await terms.write(t, "blocked")
            assert exc.value.code == "term_busy"
        finally:
            monkeypatch.setattr(term.os, "write", real_write)
            await terms.close_all()

    asyncio.run(run())


def test_shell_exit_ends_terminal_while_background_job_holds_pty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setattr(term, "WATCH_EXIT_S", 0.03)
    sent: list[dict] = []

    async def send(_ws: object, payload: dict) -> None:
        sent.append(payload)

    async def run() -> None:
        terms = term.Terms(send)
        t = terms.open("ws-1", "alice", "dev-1", {"cols": 80, "rows": 24}, str(tmp_path))
        shell_pid = t.pid
        try:
            await terms.write(t, "tty > tty_path\n")
            deadline = time.monotonic() + 3.0
            tty_file = tmp_path / "tty_path"
            while time.monotonic() < deadline and (not tty_file.exists() or not tty_file.read_text().strip()):
                await asyncio.sleep(0.02)
            slave_path = tty_file.read_text().strip()
            # Keep an open slave descriptor, as Linux does when a background child
            # inherits the pty and the login shell exits without hanging up the master.
            held_slave = os.open(slave_path, os.O_RDWR | os.O_NOCTTY)
            try:
                await terms.write(t, "sleep 30 &\nexit 7\n")
                end_by = time.monotonic() + 3.0
                while time.monotonic() < end_by and not any(p["event"] == "term.exit" for p in sent):
                    await asyncio.sleep(0.03)
                exits = [p["data"] for p in sent if p["event"] == "term.exit"]
                assert exits == [{"term_id": t.id, "code": 7}]
                assert t.id not in terms.terms
                assert not _alive(shell_pid)
            finally:
                os.close(held_slave)
        finally:
            await terms.close_all()

    asyncio.run(run())


def test_flush_waits_for_backed_up_client_outbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setattr(term, "CHUNK_MAX", 64)
    monkeypatch.setattr(term, "OUTBOX_HIGH", 2)
    outbox: list[str] = []
    peak = 0

    async def send(_ws: object, payload: dict) -> None:
        nonlocal peak
        if payload["event"] == "term.output":
            outbox.append(payload["data"]["data"])
            peak = max(peak, len(outbox))

    async def run() -> None:
        terms = term.Terms(send, queued=lambda _ws: len(outbox))
        t = terms.open("ws-1", "alice", "dev-1", {"cols": 80, "rows": 24}, str(tmp_path))
        try:
            terms._stop_reading(t)
            t.buf.clear()
            payload = "0123456789abcdef" * 20  # 320 bytes -> 5 chunks of 64 bytes
            t.buf.extend(payload.encode())
            flushing = asyncio.create_task(terms._flush(t))
            await asyncio.sleep(0.05)
            assert len(outbox) == 2 and not flushing.done()
            assert not t.reading
            received: list[str] = []
            while not flushing.done() or outbox:
                if outbox:
                    received.append(outbox.pop(0))
                await asyncio.sleep(0.015)
            await flushing
            assert peak <= 2
            assert t.reading
            assert "".join(received).startswith(payload)
        finally:
            await terms.close_all()

    asyncio.run(run())
