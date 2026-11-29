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

    0  delivered to at least one device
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
    tokens = [d.push_token for d in cfg.devices.values()
              if d.push_token and d.push_token.startswith("ExponentPushToken")]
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
    asyncio.run(send_push(tokens, str(spec.get("title") or "ustabasi"),
                          str(spec.get("body") or ""), spec.get("data") or {}))
    if problems:
        print("; ".join(problems)[:300], file=sys.stderr)
        return 5
    print(f"pushed to {len(tokens)} device(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
