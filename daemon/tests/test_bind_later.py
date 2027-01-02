"""A daemon that starts before Tailscale (or the network) has its address
listens there as soon as the address comes, without a restart."""
from __future__ import annotations

import asyncio
import time

from divan import __main__ as cli
from divan import config as cfgmod
from divan.config import Config


def test_an_address_that_comes_after_the_start_is_listened_on_once():
    tailnet: list[str] = []
    started: list[str] = []
    polls = [0]

    def look() -> tuple[list[str], list[str]]:
        polls[0] += 1
        if polls[0] == 3:
            tailnet.append("100.64.0.7")        # Tailscale comes up
        return [*tailnet, "127.0.0.1"], ([] if tailnet else ["auto"])

    def start(host: str) -> bool:
        started.append(host)
        return len(started) > 1                 # the first try finds the address not ready yet

    asyncio.run(asyncio.wait_for(cli._bind_later(look, {"127.0.0.1"}, start, every=0.01), 5))
    assert started == ["100.64.0.7", "100.64.0.7"]


def test_looking_for_the_address_leaves_the_event_loop_free():
    looked: list[tuple[float, float]] = []

    def look() -> tuple[list[str], list[str]]:
        began = time.monotonic()
        if not looked:
            time.sleep(0.5)                     # `tailscale ip -4` taking its time
        looked.append((began, time.monotonic()))
        return (["127.0.0.1"], ["auto"]) if len(looked) == 1 else (["100.64.0.7", "127.0.0.1"], [])

    async def main() -> list[float]:
        ticks: list[float] = []

        async def others() -> None:             # every socket and chat of the daemon
            while True:
                ticks.append(time.monotonic())
                await asyncio.sleep(0.01)
        them = asyncio.create_task(others())
        await asyncio.wait_for(cli._bind_later(look, {"127.0.0.1"}, lambda host: True, every=0.01), 5)
        them.cancel()
        return ticks

    ticks = asyncio.run(main())
    began, ended = looked[0]
    assert sum(began < t < ended for t in ticks) >= 5


def test_a_computer_without_tailscale_does_not_wait_for_its_address(monkeypatch):
    monkeypatch.setattr(cfgmod, "tailscale_ip", lambda: None)
    monkeypatch.setattr(cfgmod, "tailscale_installed", lambda: False)
    cfg = Config()
    assert cfg.bind == ["auto", "127.0.0.1"]
    assert cfg.binds_now() == (["127.0.0.1"], [])
    monkeypatch.setattr(cfgmod, "tailscale_installed", lambda: True)    # installed, not up yet
    assert cfg.binds_now() == (["127.0.0.1"], ["auto"])
