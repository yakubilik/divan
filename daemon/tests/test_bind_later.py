"""A daemon that starts before Tailscale (or the network) has its address
listens there as soon as the address comes, without a restart."""
from __future__ import annotations

import asyncio

from divan import __main__ as cli


def test_an_address_that_comes_after_the_start_is_listened_on_once():
    tailnet: list[str] = []
    started: list[str] = []
    polls = [0]

    def resolve() -> list[str]:
        polls[0] += 1
        if polls[0] == 3:
            tailnet.append("100.64.0.7")        # Tailscale comes up
        return [*tailnet, "127.0.0.1"]

    def start(host: str) -> bool:
        started.append(host)
        return len(started) > 1                 # the first try finds the address not ready yet

    asyncio.run(asyncio.wait_for(
        cli._bind_later(resolve, {"127.0.0.1"}, start, lambda: not tailnet, every=0.01), 5))
    assert started == ["100.64.0.7", "100.64.0.7"]
