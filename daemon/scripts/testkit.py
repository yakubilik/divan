"""Shared helpers for standalone offline checks under `daemon/scripts/`."""
from __future__ import annotations

import asyncio
import socket
from typing import Callable


def make_checks() -> tuple[list[str], Callable[[bool, str, object], None]]:
    failures: list[str] = []

    def check(ok: bool, label: str, detail: object = "") -> None:
        clean = label.replace("\n", " ⏎ ")
        extra = f"  — {detail}" if not ok and detail != "" else ""
        print(f"  {'ok  ' if ok else 'FAIL'}  {clean}{extra}")
        if not ok:
            failures.append(clean)

    return failures, check


def make_equal_checks() -> tuple[list[str], Callable[[str, object, object], None]]:
    fails: list[str] = []

    def check(what: str, got: object, want: object) -> None:
        if got != want:
            fails.append(f"{what}\n    got:  {got!r}\n    want: {want!r}")

    return fails, check


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeKeychain:
    """In-memory keychain double recording service -> value and write count."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.writes = 0

    def store(self, service: str, value: str) -> None:
        self.writes += 1
        self.items[service] = value


class RefusingKeychain:
    def store(self, service: str, value: str) -> None:
        from divan import secrets
        raise secrets.KeychainError("security exited 45")


class FakeProvider:
    """In-memory provider stand-in that answers every turn immediately."""

    def __init__(self, cfg=None) -> None:
        self.cfg = cfg
        self.closed = False
        self.gate: asyncio.Event | None = None
        self.prompts: list[str] = []

    async def steer(self, prompt, attachments=None):
        return False

    async def run(self, prompt, attachments=None):
        if self.gate is not None:
            await self.gate.wait()
        self.prompts.append(prompt)
        from divan.providers.base import TurnResult
        return TurnResult(session_id="sess-1", cost_usd=None, usage=None,
                          duration_ms=1, num_turns=1)

    def has_pending(self) -> bool:
        return False

    async def interrupt(self) -> None:
        pass

    async def close(self) -> None:
        self.closed = True
