"""Is this Mac on the network right now? One cheap look per tick, shared by everyone asking.

A run that dies with ENOTFOUND is only the network's fault if the network is actually gone
at that moment: a worker whose own tests hit a dead localhost port prints ECONNREFUSED too.
So the output is never trusted alone — it is checked against this probe, which is a DNS
lookup plus a TCP connect to the API host: no request is sent, nothing is spent.

The answer is kept for the rest of the process (one `ustabasi tick` is one process; `tick`
calls `reset()` anyway), so ten runs dying in the same outage cost one probe, not ten.

USTABASI_FAKE_NET=up|down stands in for the real probe in tests, and USTABASI_FAKE_NET_LOG
names a file that gets one line per probe taken, so a test can count them.
"""
from __future__ import annotations

import os
import socket

from . import config

_cached: bool | None = None


def reset() -> None:
    """Forget the last answer: the start of a tick is a new moment to ask about."""
    global _cached
    _cached = None


def _probe(host: str, port: int, timeout: float) -> bool:
    fake = os.environ.get("USTABASI_FAKE_NET")
    log = os.environ.get("USTABASI_FAKE_NET_LOG")
    if log:
        with open(log, "a") as f:
            f.write(f"{fake or 'real'}\n")
    if fake:
        return fake.strip().lower() not in ("down", "0", "off", "no")
    try:
        # create_connection does the DNS lookup and the TCP handshake, then we hang up:
        # that is the whole path a `claude -p` call needs, without the call
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def up() -> bool:
    """Whether the API host is reachable, probed at most once until the next `reset()`."""
    global _cached
    if _cached is None:
        cfg = config.load()
        _cached = _probe(cfg.get("net_probe_host") or "api.anthropic.com",
                         int(cfg.get("net_probe_port") or 443), 5.0)
    return _cached
