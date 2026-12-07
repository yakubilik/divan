"""The CLI's "You've hit your weekly limit" arrives as an assistant reply
flagged `rate_limit`. It stays off the timeline: the pool hands the turn to
another sign-in, and a person who has none sees the turn's error instead."""
import asyncio
from unittest.mock import AsyncMock

from claude_agent_sdk.types import AssistantMessage, ResultMessage, TextBlock

from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider

LIMIT = "You've hit your weekly limit · resets 2am (Europe/Istanbul)"


class Client:
    def __init__(self, frames):
        self.frames = frames
        self.interrupt = AsyncMock()

    async def query(self, prompt, *a, **k):
        if hasattr(prompt, "__aiter__"):
            async for _ in prompt:
                pass

    async def disconnect(self):
        pass

    async def receive_messages(self):
        for frame in self.frames:
            yield frame
        await asyncio.Event().wait()


def turn(tmp_path, error):
    emitted = []

    async def emit(kind, data, persist):
        emitted.append((kind, data))
    provider = ClaudeProvider(ProviderConfig(cwd=str(tmp_path), model="opus", effort=None, perm_mode="ask",
                                             session_id=None, account_id="a"), emit, AsyncMock())
    reply = AssistantMessage(content=[TextBlock(text=LIMIT)], model="opus", error=error)
    result = ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=error is not None,
                           num_turns=1, session_id="s", usage={}, result=LIMIT)
    provider._connect = AsyncMock(return_value=Client([reply, result]))

    async def go():
        try:
            return await provider.run("hi")
        finally:
            await provider.close()
    return asyncio.run(go()), emitted


def test_a_limit_reply_is_not_written_and_the_turn_fails_with_it(tmp_path):
    res, emitted = turn(tmp_path, "rate_limit")
    assert not [d for k, d in emitted if k in ("message.assistant", "text.delta")]
    assert res.is_error and res.error == LIMIT


def test_the_same_words_as_an_ordinary_reply_are_written(tmp_path):
    res, emitted = turn(tmp_path, None)
    assert [d["text"] for k, d in emitted if k == "message.assistant"] == [LIMIT]
