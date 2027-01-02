"""Shared in-memory chat delivery test rig for `test_delivery_review.py` and
`test_agent_notes.py`."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, Mock

from divan import held
from divan.config import Config
from divan.db import DB
from divan.providers.base import TurnResult
from divan.server import Server
from divan.session import ChatSession, SessionManager


async def nothing(*args, **kwargs):
    pass


class Provider:
    prompt_only = False

    def __init__(self):
        self.calls = []
        self.gates = []
        self.results = []
        self.steered = []
        self.can_steer = False

    async def run(self, prompt, attachments=None):
        self.calls.append(prompt if self.prompt_only else (prompt, attachments))
        if self.gates:
            await self.gates.pop(0).wait()
        return self.results.pop(0) if self.results else TurnResult(None, None, {}, 1, 1)

    async def run_continuation(self):
        return await self.run(None)

    async def steer(self, prompt, attachments=None):
        if self.can_steer:
            self.steered.append(prompt)
        return self.can_steer

    def has_pending(self):
        return False

    interrupt = nothing
    close = nothing
    attach = nothing

    def restore_tasks(self, tasks):
        pass


def patch_session_side_effects(tmp_path: Path, monkeypatch, provider_cls=Provider) -> dict[str, Provider]:
    monkeypatch.setenv(held.ENV_DIR, str(tmp_path / "held"))
    monkeypatch.setattr(held, "enabled", lambda: False)
    monkeypatch.setattr(ChatSession, "_recap_now", Mock())
    monkeypatch.setattr(ChatSession, "_rename_if_due", Mock())
    monkeypatch.setattr(ChatSession, "_review_if_due", Mock())
    monkeypatch.setattr(ChatSession, "_build_recap", lambda *args, **kwargs: None)
    providers: dict[str, Provider] = {}
    monkeypatch.setattr(
        ChatSession, "_build_provider",
        lambda self, chat: providers.setdefault(chat["id"], provider_cls()),
    )
    return providers


def build_host(tmp_path: Path, db: DB | None = None, notify=None) -> Server:
    host = object.__new__(Server)
    host.db = db or DB(tmp_path / "db.sqlite")
    host.cfg = Config()
    host.cfg.demo = True
    host.broadcast = AsyncMock()
    host.notify = notify or AsyncMock()
    host.sessions = SessionManager(host.db, host.cfg, host.broadcast, host.notify)
    host._sent = {}
    host._send_dispatches = {}
    host._dispatches = set()
    host._voicing = {}
    host._send_locks = {}
    host._recovery = None
    host.draining = None
    host.attach_held = AsyncMock(return_value=[])
    return host
