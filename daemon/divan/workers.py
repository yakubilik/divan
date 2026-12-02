"""Bound blocking file and audio work before submitting it to the executor."""
from __future__ import annotations

import asyncio
from weakref import WeakKeyDictionary

LIMIT = 4
_slots: WeakKeyDictionary = WeakKeyDictionary()


async def thread(fn, *args):
    """Retain ownership until completion; the caller owns admission."""
    task = asyncio.create_task(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # A thread cannot be cancelled. Keep its slot and its files owned
        # until it really exits, even when the requesting socket goes away.
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


async def run(fn, *args):
    loop = asyncio.get_running_loop()
    slots = _slots.setdefault(loop, asyncio.Semaphore(LIMIT))
    async with slots:
        return await thread(fn, *args)
