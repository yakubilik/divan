#!/usr/bin/env python3
"""Push one alert into the Divan app, through the daemon's own sender.

This is the path that matters: Telegram reaches the owner but is one stream for every
ticket at once, while a push is per ticket and lands on the panel he can answer from.

Reads {"title": ..., "body": ..., "data": {...}} as JSON on stdin and hands it to
`divan.push.send_push` with the push tokens of every paired device — the same
call and the same token registry the daemon uses for its own banners. Nothing new is
invented here; this file only lets a process outside the daemon reach that path. It
therefore has to run with the daemon's interpreter (httpx and the package live in its
venv); `divan_push_cmd` in ustabasi's config points at it.

The exit code is the delivery verdict, and it distinguishes "did not work" from "is not
here", because ustabasi treats the two differently — a failed send is a WARN in
supervisor.log, an absent daemon is simply a Mac without this path and Telegram carries
the message alone:

    0  delivered to at least one device (a device Expo refused beside it is
       said on stderr)
    2  the payload on stdin was not JSON (our bug)
    3  divan is not importable here — no daemon, or the wrong interpreter
    4  no paired device has a push token
    5  the send itself failed (Expo refused it, the network was down)
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys


#: The longest body, as notify.PUSH_BODY_MAX (this script runs on the daemon's
#: python, without ustabasi importable).
_MAX = 140


def _worded(body: str, line: str, kind, lang) -> str:
    """`body` with its last words, `line` (English), in `lang` when its pack has them."""
    if not lang or lang == "en" or not line or not kind or not body.endswith(line):
        return body
    try:
        from divan import lang as langpacks
        got = (langpacks.load(str(lang), "daemon/server").get("ustabasi_push") or {}).get(str(kind))
    except Exception:  # noqa: BLE001  (no pack module, a broken pack: English)
        return body
    if not isinstance(got, str) or not got:
        return body
    subject = body[:len(body) - len(line)]
    subject = subject[:-len(" — ")] if subject.endswith(" — ") else subject.rstrip()
    out = f"{subject} — {got}" if subject else got
    if len(out) <= _MAX:
        return out
    # Longer words than the English: shorten the subject again so they fit.
    subject = subject[:-1].rstrip() if subject.endswith("…") else subject
    room = _MAX - len(got) - len(" — ") - 1
    return f"{subject[:room].rstrip()}… — {got}" if room > 0 else got[:_MAX]


def main() -> int:
    try:
        spec = json.loads(sys.stdin.read() or "{}")
    except ValueError as e:
        print(f"bad payload: {e}", file=sys.stderr)
        return 2
    try:
        from divan.config import Config
        from divan.push import send_push
    except Exception as e:  # noqa: BLE001
        print(f"divan is not importable ({e!r}); run me with the daemon's venv python",
              file=sys.stderr)
        return 3

    cfg = Config.load()
    phones = [d for d in cfg.devices.values()
              if d.push_token and d.push_token.startswith("ExponentPushToken")]
    tokens = [d.push_token for d in phones]
    if not tokens:
        print("no paired device has a push token", file=sys.stderr)
        return 4

    problems: list[str] = []

    class Catch(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            problems.append(record.getMessage())

    log = logging.getLogger("rac.push")
    log.addHandler(Catch(level=logging.WARNING))
    log.setLevel(logging.WARNING)
    title = str(spec.get("title") or "ustabasi")
    body = str(spec.get("body") or "")
    data = spec.get("data") or {}
    # Each phone in the language it is shown in: the words for what happened
    # (`line`, the end of the body) from that language's pack, `ustabasi_push`
    # in `<lang>/daemon/server.json`; English where there is none.
    by_body: dict[str, list[str]] = {}
    for d in phones:
        by_body.setdefault(_worded(body, str(spec.get("line") or ""), data.get("kind"),
                                   getattr(d, "lang", "en")), []).append(d.push_token)

    took: list[int] = []

    async def send_all() -> None:
        for text, to in by_body.items():
            got = await send_push(to, title, text, data)
            # How many phones Expo took it for; a sender that does not say
            # (None) leaves the verdict to its warnings alone.
            if isinstance(got, int):
                took.append(got)
    asyncio.run(send_all())
    reached = sum(took)
    if not reached and (problems or took):
        print("; ".join(problems or ["no device took it"])[:300], file=sys.stderr)
        return 5
    if problems:
        # Delivered, so not a failure: a phone whose app was removed is
        # refused beside the ones that took it.
        print(f"not every device took it: {'; '.join(problems)}"[:300], file=sys.stderr)
    print(f"pushed to {reached if took else len(tokens)} device(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
