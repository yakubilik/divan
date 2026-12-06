"""Stopped Claude output cannot finish the next durable delivery."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from claude_agent_sdk.types import (
    AssistantMessage, RateLimitEvent, RateLimitInfo, ResultMessage, SystemMessage, TextBlock,
)

from divan.config import Config
from divan.db import DB
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider
from divan.session import ChatSession


class Client:
    def __init__(self, queries):
        self.frames = asyncio.Queue()
        self.queries = queries
        self.disconnected = False
        self.interrupt = AsyncMock()

    async def query(self, prompt):
        messages = [message async for message in prompt]
        self.queries.put_nowait((self, messages[0]["message"]["content"]))

    async def disconnect(self):
        self.disconnected = True

    async def receive_messages(self):
        while True:
            message = await self.frames.get()
            yield message
            self.frames.task_done()

    def say(self, text, duration, *, interrupted=False):
        self.frames.put_nowait(AssistantMessage(content=[TextBlock(text=text)], model="opus"))
        self.frames.put_nowait(ResultMessage(
            subtype="success", duration_ms=duration, duration_api_ms=duration,
            is_error=interrupted, num_turns=1, session_id="saved-session", usage={},
        ))


@pytest.fixture
def rig(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    chat = db.create_chat(cwd=str(tmp_path), account_id="dummy-account")
    session = ChatSession(chat, db, Config(demo=True), AsyncMock(), AsyncMock())
    session._prepare = AsyncMock()
    for name in ("_recap_now", "_rename_if_due", "_review_if_due", "_note_skills"):
        setattr(session, name, Mock())
    provider = ClaudeProvider(ProviderConfig(
        cwd=str(tmp_path), model="opus", effort=None, perm_mode="ask",
        session_id="saved-session", account_id="dummy-account",
    ), session.emit, AsyncMock())
    session.provider = provider
    session._provider_owner = session._session_owner(chat)
    provider.on_idle_output = session._on_idle_output
    queries = asyncio.Queue()
    clients = [Client(queries), Client(queries)]
    provider._connect = AsyncMock(side_effect=clients)
    yield session, provider, clients, queries
    db._c.close()


async def close(session, provider):
    if session.running:
        session.running.cancel()
        await asyncio.gather(session.running, return_exceptions=True)
    await provider.close()
    if provider._pending_notify:
        await provider._pending_notify


@pytest.mark.parametrize("arrival", ["queued", "after_query"])
@pytest.mark.parametrize("active", [False, True])
def test_stopped_output_cannot_complete_next_delivery(rig, arrival, active):
    session, provider, clients, queries = rig

    async def run():
        try:
            old = await provider._ensure_client()
            if active:
                await session.send("Original question", [], client_id="original-delivery")
                assert await queries.get() == (old, "Original question")
            await session.interrupt()
            old.interrupt.assert_awaited_once()
            if active:
                old.say("", 13, interrupted=True)
                await session.running
                done = [e for e in session.db.events(session.chat_id) if e["event"] == "turn.done"]
                assert done[0]["data"]["stop_reason"] == "interrupted"
            stopped_at = session.db.last_seq(session.chat_id)
            if arrival == "queued":
                old.say("Old background reply", 17)
                await old.frames.join()
                await provider._pending_notify
                assert not session.is_busy()
            await session.send("New question", [], client_id="next-delivery")
            current, prompt = await queries.get()
            assert prompt == "New question"
            if arrival == "after_query":
                old.say("Old background reply", 17)
                if not old.disconnected:
                    await old.frames.join()
            assert session.db.delivery(session.chat_id, "next-delivery")["state"] == "running"
            assert not session.running.done()
            current.say("The answer to the new question", 83)
            await session.running
            events = session.db.events(session.chat_id, since_seq=stopped_at)
            assert [e["data"]["text"] for e in events if e["event"] == "message.assistant"] == [
                "The answer to the new question",
            ]
            assert [e["data"]["duration_ms"] for e in events if e["event"] == "turn.done"] == [83]
            assert session.db.delivery(session.chat_id, "next-delivery")["state"] == "done"
            assert provider._session_id == "saved-session"
            assert session.db.get_chat(session.chat_id)["account_id"] == "dummy-account"
            assert old.disconnected and current is clients[1]
        finally:
            await close(session, provider)

    asyncio.run(asyncio.wait_for(run(), 5))


def test_idle_continuation_and_quota_reporting_still_work(rig):
    session, provider, _, queries = rig

    async def run():
        try:
            client = await provider._ensure_client()
            client.frames.put_nowait(SystemMessage(subtype="init", data={"session_id": "saved-session"}))
            client.frames.put_nowait(RateLimitEvent(
                rate_limit_info=RateLimitInfo(status="allowed", utilization=0.25),
                uuid="quota", session_id="saved-session",
            ))
            await client.frames.join()
            assert any(call.args[0]["event"] == "limits" for call in session.broadcast.await_args_list)
            client.say("Background work finished", 17)
            await client.frames.join()
            await provider._pending_notify
            await session.running
            assert queries.empty() and not client.disconnected
            assert [e["data"]["text"] for e in session.db.events(session.chat_id)
                    if e["event"] == "message.assistant"] == ["Background work finished"]
        finally:
            await close(session, provider)

    asyncio.run(asyncio.wait_for(run(), 5))
