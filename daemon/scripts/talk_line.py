#!/usr/bin/env python3
"""A phone network between a caller and the daemon, for testing a call.

    python scripts/talk_line.py --to 8791 --rtt 240 --jitter 60 --loss 0.05

Listens on a free port on 127.0.0.1 and prints it as one JSON line ({port}).
Each connection is passed on to `--to`, both ways, as TCP over a lossy mobile
path behaves for a thin stream: every write is a packet that arrives half a
round trip later, give or take the jitter; a packet lost (probability
`--loss`) is retransmitted after a round trip and three packets' worth of
duplicate acknowledgements, or after a retransmission timeout when nothing
follows it, and everything behind it waits, because TCP delivers in order.
`--kbps` caps the rate.

This is a model, not a network: it has no congestion window and loses nothing
for good. It reproduces the stalls a call has to survive, in order, at their
length. `--drop-after S` cuts every connection S seconds in, once, to test a
reconnect. Serves until stdin closes or it is terminated.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time

ap = argparse.ArgumentParser()
ap.add_argument("--to", type=int, required=True)
ap.add_argument("--rtt", type=float, default=200.0, help="round trip, ms")
ap.add_argument("--jitter", type=float, default=40.0, help="one-way jitter, ms (uniform, +/-)")
ap.add_argument("--loss", type=float, default=0.04)
ap.add_argument("--kbps", type=float, default=0.0)
ap.add_argument("--drop-after", type=float, default=0.0)
ap.add_argument("--seed", type=int, default=1)
args = ap.parse_args()
rng = random.Random(args.seed)
dropped = False


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, born: float) -> None:
    """One direction. Packets leave in order, never before the one ahead."""
    global dropped
    loop = asyncio.get_running_loop()
    ready_at = 0.0           # when the previous packet was delivered
    queue: asyncio.Queue = asyncio.Queue()

    async def deliver() -> None:
        while True:
            due, data = await queue.get()
            wait = due - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            if data is None:
                break
            writer.write(data)
            if args.kbps:
                await asyncio.sleep(len(data) * 8 / (args.kbps * 1000))
    task = asyncio.ensure_future(deliver())
    try:
        while data := await reader.read(1400):
            if args.drop_after and not dropped and time.monotonic() - born > args.drop_after:
                dropped = True
                break
            one_way = (args.rtt / 2 + rng.uniform(-args.jitter, args.jitter)) / 1000
            due = loop.time() + max(0.001, one_way)
            if rng.random() < args.loss:
                # fast retransmit needs three packets behind this one (60 ms of a
                # 20 ms stream) and a round trip; one in five is a timeout instead
                due += (max(0.3, 2 * args.rtt / 1000) if rng.random() < 0.2 else args.rtt / 1000 + 0.06)
            ready_at = max(ready_at, due)        # in order: never ahead of the packet before
            queue.put_nowait((ready_at, data))
    except (ConnectionError, OSError):
        pass
    queue.put_nowait((ready_at, None))
    try:
        await task
        writer.close()
    except Exception:
        pass


async def handle(cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
    try:
        dr, dw = await asyncio.open_connection("127.0.0.1", args.to)
    except OSError:
        cw.close()
        return
    born = time.monotonic()
    a = asyncio.ensure_future(pipe(cr, dw, born))
    b = asyncio.ensure_future(pipe(dr, cw, born))
    await asyncio.wait({a, b}, return_when=asyncio.FIRST_COMPLETED)
    for w in (cw, dw):
        try:
            w.close()
        except Exception:
            pass
    for t in (a, b):
        t.cancel()


async def main() -> None:
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    print(json.dumps({"port": server.sockets[0].getsockname()[1]}), flush=True)
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, sys.stdin.read)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
