"""A push Expo takes over HTTP but refuses message by message is not a push delivered."""
from __future__ import annotations

import asyncio
import json
import logging

import httpx

from divan import push

DEAD, LIVE = "ExponentPushToken[removed-app]", "ExponentPushToken[live]"


def _expo(sent: list):
    """Expo as it answers: 200, and a ticket per message; an app that was removed
    is an error ticket."""
    real = httpx.AsyncClient

    def handle(request: httpx.Request) -> httpx.Response:
        msgs = json.loads(request.content)
        sent.append([m["to"] for m in msgs])
        return httpx.Response(200, json={"data": [
            {"status": "error", "message": f"{m['to']} is not a registered push notification recipient",
             "details": {"error": "DeviceNotRegistered"}} if m["to"] == DEAD else {"status": "ok", "id": "1"}
            for m in msgs]})
    return lambda **kw: real(transport=httpx.MockTransport(handle), **kw)


def test_a_token_expo_no_longer_knows_is_a_warning_and_is_not_sent_to_again(monkeypatch, caplog):
    sent: list = []
    monkeypatch.setattr(push.httpx, "AsyncClient", _expo(sent))
    with caplog.at_level(logging.WARNING, logger="rac.push"):
        took = asyncio.run(push.send_push([DEAD, LIVE], "Divan", "A question is waiting"))
    assert took == 1                            # the live phone has it
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warned) == 1 and "DeviceNotRegistered" in warned[0]
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="rac.push"):
        asyncio.run(push.send_push([DEAD, LIVE], "Divan", "Another"))
    assert sent == [[DEAD, LIVE], [LIVE]]
    assert not caplog.records
