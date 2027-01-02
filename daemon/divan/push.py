"""Expo push notifications. A banner is the chat's title over the start of its reply
(server.notify); every known secret value is blanked out of it before it goes."""
from __future__ import annotations

import asyncio
import logging
import re

import httpx

from . import secret_values

log = logging.getLogger("rac.push")
EXPO_URL = "https://exp.host/--/api/v2/push/send"

#: How long the queue's push waits for the daemon to name the notification's
#: chat. The queue gives the whole push thirty seconds; a banner that opens the
#: wall is better than none.
QUEUE_CHAT_TIMEOUT_S = 8.0

#: Push tokens Expo has said belong to no installed app any more
#: (`DeviceNotRegistered`). Not sent to again by this process: the app, once
#: installed again, registers a token of its own.
_gone: set[str] = set()


def _answered(tokens: list[str], body: object) -> int:
    """Read Expo's answer to a send: one ticket per message, in the order sent,
    and a message Expo would not take is a ticket with `status: error` in an
    answer that is otherwise 200. Each of those is a warning here. Returns how
    many messages Expo took."""
    if not isinstance(body, dict):
        log.warning("expo push: an answer that is not JSON")
        return 0
    for err in body.get("errors") or []:
        log.warning("expo push refused: %s", str((err or {}).get("message") or err)[:200])
    tickets = body.get("data")
    if not isinstance(tickets, list):
        if not body.get("errors"):
            log.warning("expo push: no tickets in the answer")
        return 0
    took = 0
    for token, ticket in zip(tokens, tickets):
        if not isinstance(ticket, dict):
            continue
        if ticket.get("status") == "ok":
            took += 1
            continue
        why = str((ticket.get("details") or {}).get("error") or "") if isinstance(ticket.get("details"), dict) else ""
        said = re.sub(r"ExponentPushToken\[[^\]]*\]", "the phone's token", str(ticket.get("message") or ""))
        log.warning("expo push not delivered: %s %s", why or "error", said[:200])
        if why == "DeviceNotRegistered":
            _gone.add(token)
    return took


async def queue_chat(data: dict) -> dict:
    """The chat a ticket queue notification is put in, asked of the daemon.

    The queue (ustabasi) sends its pushes from its own process through this
    module (its own push script), before the daemon has read the notification.
    So the daemon is asked here, the way any local client asks it, to name —
    and if need be open — the chat; the banner then carries that chat's id and
    a tap opens the conversation instead of the wall. `{"chat_id": None}` when
    the daemon is not there, does not answer in time, or the kind opens no
    chat; `hidden` when the chat is out of sight until its agent needs the
    person, who then hears it from the daemon instead.
    """
    async def ask() -> dict:
        from .__main__ import _protocol
        from .config import Config
        # _protocol says no with SystemExit. Turned into an ordinary error here,
        # inside what wait_for runs: on Python 3.11 wait_for runs it as a task,
        # and a SystemExit out of a task leaves the event loop altogether, so
        # the push process died instead of sending the banner without a chat.
        try:
            # `handed`: a question the queue handed to the owner (`ustabasi
            # escalate`), whose banner the daemon must not hold back.
            return await _protocol(Config.load(), "ustabasi.notice_chat", {
                "ticket": data.get("ticket"), "kind": data.get("kind") or "",
                **({"handed": True} if data.get("handed") else {})})
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from None

    try:
        got = await asyncio.wait_for(ask(), QUEUE_CHAT_TIMEOUT_S)
        return {"chat_id": str(got.get("chat_id") or "") or None, "hidden": bool(got.get("hidden"))}
    except Exception as exc:
        log.info("no chat for the queue's push: %s", exc)
        return {"chat_id": None}


async def send_push(tokens: list[str], title: str, body: str, data: dict | None = None) -> int | None:
    """Send one banner to each token. Returns how many phones Expo took it
    for (a warning is logged for each one it did not), or None when nothing
    was sent: no token left to send to, or a queue push held back on purpose."""
    tokens = [t for t in tokens if t and t.startswith("ExponentPushToken") and t not in _gone]
    if not tokens:
        return None
    data = dict(data or {})
    # The values of the keychain items the daemon knows never ride a banner.
    title, body = secret_values.scrub(title), secret_values.scrub(body)
    # Only the id is added: the banner still says nothing but the ticket's
    # number, title and what happened (the queue's own rule, notify._rac_payload).
    if data.get("source") == "ustabasi" and not data.get("chat_id"):
        chat = await queue_chat(data)
        if chat.get("hidden"):
            log.info("queue push for #%s held back: its chat is hidden", data.get("ticket"))
            return None
        if chat["chat_id"]:
            data["chat_id"] = chat["chat_id"]
    msgs = [{"to": t, "title": title, "body": body, "data": data, "sound": "default"}
            for t in tokens]
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(EXPO_URL, json=msgs)
            if r.status_code >= 300:
                log.warning("expo push failed: %s %s", r.status_code, r.text[:200])
                return 0
            try:
                answer = r.json()
            except ValueError:
                answer = None
            return _answered(tokens, answer)
    except Exception as exc:
        log.warning("expo push error: %s", exc)
        return 0
