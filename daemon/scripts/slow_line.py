#!/usr/bin/env python3
"""A slow line between a client and the daemon, for app/scripts/test-ws-big.cjs (#726).

    python scripts/slow_line.py --to 8791 --rate 40960 [--rcvbuf 65536]

Listens on a free port on 127.0.0.1 and prints it as one JSON line ({port}).
Every connection is passed on to the daemon on `--to`; what the daemon sends
comes back through at `--rate` bytes a second, and no faster is it read. The
socket towards the daemon has a receive buffer of `--rcvbuf` bytes, which a
Node proxy cannot set: on loopback macOS grows it to 4 MB, and a megabyte the
daemon writes would vanish into it at once instead of waiting in the daemon,
which is where it waited in front of the phone on 28 Nov 2026 (130 KB in the
Mac's send queue, the phone's window shut, the rest held by the daemon).

The handshake goes on without its compression offer: Node's WebSocket offers
permessage-deflate and the daemon takes it, which shrinks a 1.3 MB chat list to
tens of KB on the wire; the phone's socket (React Native's SocketRocket) offers
none.

A line `rate N` on stdin changes the rate. Serves until stdin closes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import socket
import sys

ap = argparse.ArgumentParser()
ap.add_argument("--to", type=int, required=True)
ap.add_argument("--rate", type=float, required=True)
ap.add_argument("--rcvbuf", type=int, default=64 * 1024)
args = ap.parse_args()

PIECE = 4096


async def down(daemon: asyncio.StreamReader, client: asyncio.StreamWriter) -> None:
    """Daemon to client, at the rate."""
    try:
        while b := await daemon.read(PIECE):
            client.write(b)
            await client.drain()
            await asyncio.sleep(len(b) / args.rate)
    except (ConnectionError, OSError):
        pass
    finally:
        client.close()


async def up(client: asyncio.StreamReader, daemon: asyncio.StreamWriter) -> None:
    """Client to daemon, as it comes; the first chunk is the handshake."""
    first = True
    try:
        while b := await client.read(65536):
            if first:
                first = False
                b = re.sub(rb"\r\nSec-WebSocket-Extensions:[^\r]*", b"", b, flags=re.I)
            daemon.write(b)
            await daemon.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        daemon.close()


async def handle(cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, args.rcvbuf)
    s.setblocking(False)
    try:
        await asyncio.get_running_loop().sock_connect(s, ("127.0.0.1", args.to))
    except OSError:
        s.close()
        cw.close()
        return
    # A small read limit too, so the stream does not read ahead of the rate.
    dr, dw = await asyncio.open_connection(sock=s, limit=PIECE)
    await asyncio.gather(down(dr, cw), up(cr, dw))


async def main() -> None:
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    print(json.dumps({"port": server.sockets[0].getsockname()[1]}), flush=True)
    loop = asyncio.get_running_loop()
    while line := await loop.run_in_executor(None, sys.stdin.readline):
        bits = line.split()
        if len(bits) == 2 and bits[0] == "rate":
            args.rate = float(bits[1])
    server.close()


if __name__ == "__main__":
    asyncio.run(main())
