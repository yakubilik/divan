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
