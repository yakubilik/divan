"""A refused sign-in whose retry process crashes still moves the turn on.

    uv run python -m pytest -q tests/test_auth_retry_crash.py

30 Nov 2026 15:21: a chat on one sign-in got "Claude Code can't use your
Claude subscription, usually because a payment is past due". The session
retried on a fresh process, as it should, but that process exited 1 at start.
The crash was turned into a plain error, the retry loop ended, and the chat
stopped with turn.error for 70 minutes although another sign-in had room.

Guarded here: a crash while retrying after an authentication failure counts
as the same refusal, so the loop goes on to the next sign-in.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import session as sessmod  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.db import DB  # noqa: E402
from divan.providers.base import TurnResult  # noqa: E402
from divan.session import ChatSession  # noqa: E402

PAST_DUE = ("Claude Code can't use your Claude subscription, usually because a payment is past due")


class Crashing:
    """A provider whose `run` crashes the given number of times, then answers."""

    def __init__(self, crashes: int, log: list):
        self.crashes, self.log = crashes, log

    async def run(self, prompt, attachments=None):
        self.log.append(prompt)
        if self.crashes > 0:
            self.crashes -= 1
            raise RuntimeError("stream closed: Command failed with exit code 1")
        return TurnResult("s-ok", 0.01, {}, 10, 1)

    async def close(self) -> None:
        pass


def _setup(crashes: int, nexts: list):
    db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                          cwd=tempfile.mkdtemp())
    db.update_chat(chat["id"], account_id="claude-a")

    async def emit_hook(*_a, **_k):
        pass

    s = ChatSession(db.get_chat(chat["id"]), db, Config(), emit_hook, emit_hook)
    calls: list = []
    provider = Crashing(crashes, calls)
    s.provider = provider
    s._build_provider = lambda chat: provider
    s._provider_owner = "claude-a"

    async def live_account(_chat, _broken):
        return nexts.pop(0) if nexts else None
    s.live_account = live_account

    async def rebind(chat, account_id, reason):
        db.update_chat(chat["id"], account_id=account_id)
        return db.get_chat(chat["id"])
    s._rebind = rebind
    s._build_recap = lambda *_a, **_k: None
    return db, s, calls


def _refused() -> TurnResult:
    return TurnResult(None, None, None, None, None, True, PAST_DUE, auth_failed=True)


def test_crashing_retries_still_reach_the_next_sign_in(monkeypatch):
    monkeypatch.setattr(sessmod, "AUTH_RETRY_DELAY_S", 0)

    async def go():
        db, s, calls = _setup(crashes=sessmod.AUTH_RETRY_MAX, nexts=["claude-b"])
        res, _owner = await s._past_auth_failure(_refused(), "claude-a", "hello", "hello", None)
        assert not res.is_error
        assert db.get_chat(s.chat_id)["account_id"] == "claude-b"
        assert len(calls) == sessmod.AUTH_RETRY_MAX + 1
    asyncio.run(go())


def test_with_no_other_sign_in_it_ends_in_the_error(monkeypatch):
    monkeypatch.setattr(sessmod, "AUTH_RETRY_DELAY_S", 0)

    async def go():
        db, s, calls = _setup(crashes=99, nexts=[])
        res, _owner = await asyncio.wait_for(
            s._past_auth_failure(_refused(), "claude-a", "hello", "hello", None), 10)
        assert res.is_error
        assert db.get_chat(s.chat_id)["account_id"] == "claude-a"
        assert len(calls) == sessmod.AUTH_RETRY_MAX
    asyncio.run(go())
