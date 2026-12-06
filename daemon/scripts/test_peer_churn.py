#!/usr/bin/env python3
"""The gateway to a peer neither churns sessions nor hammers a dead peer.

    python scripts/test_peer_churn.py

A real `Server` on a real loopback port (uvicorn, one event loop, as the
daemon runs), real browser sockets to its `/peer/<id>/ws`, and a stand-in peer
that writes down every session it is opened and how long each one lived. No
model turns.

What one day of a MacBook Air's log showed (5 Dec 2026), and what is promised
here instead:

  1. A peer that does not answer was dialled for every socket a browser
     opened, and every miss was a line in the log (795 lines for one asleep
     Windows computer). Now it is dialled again after 2 s, then 4, 8, ... up
     to 120 s, every socket in between is declined without a dial, one
     answer starts that from nothing, and the log has one line when it goes
     and one when it comes back.
  2. A browser that comes back (a reload, a retry) made the peer see a device
     connect and leave within a second, never having sent a ping (98 a day).
     Now its socket to the peer is kept for the browser's next one: N reloads
     are one session on the peer, not N. So is a socket the browser gave up
     on while the gateway was still dialling.
"""
from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-churn-")
os.environ["DIVAN_HOME"] = HOME
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn                                                   # noqa: E402
from fastapi import FastAPI, WebSocket                           # noqa: E402
from websockets.exceptions import InvalidStatus, WebSocketException  # noqa: E402
from websockets.sync.client import connect                       # noqa: E402

from divan import fleet                                          # noqa: E402
from divan.config import Config                                  # noqa: E402
from divan.server import Server                                  # noqa: E402

failures: list[str] = []
TOKEN = "peer-credential-" + "z" * 32


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(app, port: int) -> uvicorn.Server:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           ws="websockets"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(200):
        if server.started:
            return server
        time.sleep(0.02)
    raise RuntimeError("server did not start")


def stop(server: uvicorn.Server, port: int) -> None:
    server.should_exit = True
    for _ in range(200):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                break
        time.sleep(0.02)
    time.sleep(0.2)


def until(cond, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class FakePeer:
    """A Divan computer, as far as a session goes: greets with host.status,
    answers every request (after `slow` seconds), and keeps a record of every
    session it was opened: when, with what query, and when it ended."""

    def __init__(self, port: int):
        self.port = port
        self.sessions: list[dict] = []
        self.slow = 0.0
        self.accept_after = 0.0
        app = FastAPI()
        app.websocket("/ws")(self.ws)
        self.app = app
        self.server: uvicorn.Server | None = None

    async def ws(self, ws: WebSocket) -> None:
        if ws.headers.get("authorization") != f"Bearer {TOKEN}":
            await ws.close(code=1008)
            return
        session = {"opened": time.monotonic(), "closed": None, "query": str(ws.url.query), "requests": []}
        self.sessions.append(session)
        if self.accept_after:
            await asyncio.sleep(self.accept_after)
        await ws.accept()
        await ws.send_text(json.dumps({"type": "event", "event": "host.status", "chat_id": None,
                                       "seq": None, "ts": time.time(), "data": {"name": "Salure"}}))
        try:
            while True:
                req = json.loads(await ws.receive_text())
                session["requests"].append(req.get("type"))
                if self.slow:
                    await asyncio.sleep(self.slow)
                await ws.send_text(json.dumps({"id": req.get("id"), "type": "ok",
                                               "data": {"echo": req.get("type")}}))
        except Exception:
            pass
        finally:
            session["closed"] = time.monotonic()

    def open_sessions(self) -> int:
        return sum(1 for s in self.sessions if s["closed"] is None)

    def start(self) -> None:
        self.server = serve(self.app, self.port)

    def stop(self) -> None:
        if self.server is not None:
            stop(self.server, self.port)
            self.server = None


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())

    def about(self, words: str) -> list[str]:
        return [x for x in self.lines if words in x]


def browse(gw: int, pid: str, token: str, requests: tuple = ("hello",), query: str = "",
           leave_early: bool = False, open_timeout: float = 5.0):
    """One browser socket through the gateway: the greeting, each request
    answered, and away. The greeting's name, or the close code it was refused
    with."""
    with connect(f"ws://127.0.0.1:{gw}/peer/{pid}/ws?token={token}{query}",
                 open_timeout=open_timeout) as ws:
        first = json.loads(ws.recv(timeout=5))
        for n, typ in enumerate(requests, 1):
            ws.send(json.dumps({"id": n, "type": typ, "data": {}}))
            if leave_early:
                return first["data"]["name"]
            while json.loads(ws.recv(timeout=5)).get("id") != n:
                pass
        return first["data"]["name"]


def refused(gw: int, pid: str, token: str) -> bool:
    try:
        with connect(f"ws://127.0.0.1:{gw}/peer/{pid}/ws?token={token}", open_timeout=5):
            return False
    except InvalidStatus:
        return True


def main() -> None:
    cfg = Config.load()
    _, tok = cfg.add_device("Mac reels")
    _, tok2 = cfg.add_device("second browser")
    srv = Server(Config.load())
    lines = Lines()
    logging.getLogger("rac.server").addHandler(lines)
    logging.getLogger("rac.server").setLevel(logging.INFO)
    srv.peer_spares.KEEP_S = 1.5

    # Every dial the gateway makes, counted where it is made.
    dials: list[str] = []
    real_dial = fleet.dial

    async def counted(host, port, token, once=False):
        dials.append(f"{host}:{port}")
        return await real_dial(host, port, token, once=once)
    fleet.dial = counted

    peer = FakePeer(free_port())
    peer.start()
    live, _ = srv.peers.put({"host": "127.0.0.1", "port": peer.port, "token": TOKEN}, "Salure", None)
    dead_port = free_port()
    dead, _ = srv.peers.put({"host": "127.0.0.1", "port": dead_port, "token": TOKEN}, "Asleep", None)
    gw_port = free_port()
    gw = serve(srv.app, gw_port)
    try:
        churn(gw_port, live.id, tok, tok2, peer, srv, dials)
        backoff(gw_port, dead.id, dead_port, tok, srv, lines, dials)
    finally:
        fleet.dial = real_dial
        peer.stop()
        stop(gw, gw_port)
    print()
    if failures:
        print(f"{len(failures)} failed")
        sys.exit(1)
    print("all ok")


def churn(gw: int, pid: str, tok: str, tok2: str, peer: FakePeer, srv: Server, dials: list) -> None:
    print("── N reloads of the panel are one session on the peer, not N")
    for _ in range(6):
        check(browse(gw, pid, tok) == "Salure", "a reload reaches the peer and is answered")
    check(len(peer.sessions) == 1, "six browser sockets, one session on the peer",
          f"{len(peer.sessions)} sessions")
    check(peer.sessions[0]["requests"] == ["hello"] * 6, "every request reached it on that one session",
          str(peer.sessions[0]["requests"]))
    check(until(lambda: len(srv.peer_spares) == 1) and peer.open_sessions() == 1,
          "it is kept open for the browser's next socket", f"{peer.open_sessions()} {len(srv.peer_spares)}")

    print("── and the kept session ends when nobody came back for it")
    check(until(lambda: peer.open_sessions() == 0, 5), "closed once KEEP_S has passed")
    s = peer.sessions[0]
    check(s["closed"] is not None and s["closed"] - s["opened"] > srv.peer_spares.KEEP_S,
          "it lived the browsers' time and then KEEP_S, not half a second")
    check(len(srv.peer_spares) == 0, "and nothing is left held")

    print("── a socket is kept only for the same browser device")
    before = len(peer.sessions)
    browse(gw, pid, tok)
    browse(gw, pid, tok2)
    check(len(peer.sessions) == before + 2, "another device's socket dials a session of its own",
          f"{len(peer.sessions) - before}")
    browse(gw, pid, tok)
    browse(gw, pid, tok2)
    check(len(peer.sessions) == before + 2, "and each device then reuses its own")

    print("── a socket with an answer still on its way is not handed on")
    peer.slow = 0.6
    before = len(peer.sessions)
    browse(gw, pid, tok, requests=("chat.list",), leave_early=True)
    peer.slow = 0.0
    check(until(lambda: peer.sessions[-1]["closed"] is not None, 3),
          "the gateway closes it rather than keep it", str(peer.sessions[-1]))
    browse(gw, pid, tok)
    check(len(peer.sessions) == before + 1, "the next socket dials anew, so no answer reaches the wrong ask",
          f"{len(peer.sessions) - before}")

    print("── nor is one a terminal was opened on")
    before = len(peer.sessions)
    browse(gw, pid, tok, requests=("term.open",))
    check(until(lambda: peer.open_sessions() <= 1, 3), "that one is closed when its browser leaves")
    browse(gw, pid, tok)
    check(len(peer.sessions) == before + 1, "and the next socket does not get it", f"{len(peer.sessions) - before}")

    print("── a one-shot socket is passed on as one")
    before = len(peer.sessions)
    browse(gw, pid, tok, query="&once=1")
    check(len(peer.sessions) == before + 1 and peer.sessions[-1]["query"] == "once=1",
          "the peer is told it is a one-shot, and so does not log it as a device leaving",
          str(peer.sessions[-1]["query"]))
    check(until(lambda: peer.sessions[-1]["closed"] is not None, 3), "and it is closed, not kept")

    print("── a browser that gave up during the dial does not cost a second one")
    until(lambda: peer.open_sessions() == 0, 5)
    before, dialled = len(peer.sessions), len(dials)
    peer.accept_after = 1.0
    try:
        browse(gw, pid, tok, open_timeout=0.3)
        check(False, "the slow peer outlasts the browser's handshake")
    except (TimeoutError, WebSocketException, OSError):
        pass
    peer.accept_after = 0.0
    check(until(lambda: len(srv.peer_spares) == 1, 3), "the session the gateway opened anyway is kept")
    check(browse(gw, pid, tok) == "Salure", "the browser's next try is let in at once")
    check(len(peer.sessions) == before + 1 and len(dials) == dialled + 1,
          "one session and one dial for both tries", f"{len(peer.sessions) - before} {len(dials) - dialled}")


def backoff(gw: int, pid: str, port: int, tok: str, srv: Server, lines: Lines, dials: list) -> None:
    print("── a peer that does not answer is dialled less and less often")
    now = [0.0]
    srv.peer_backoff.clock = lambda: now[0]
    lines.lines.clear()
    at = f"127.0.0.1:{port}"

    def dialled() -> int:
        return sum(1 for d in dials if d == at)

    waits, each_a_dial, quiet = [], True, True
    for _ in range(9):
        before = dialled()
        each_a_dial &= refused(gw, pid, tok) and dialled() == before + 1
        start, wait = now[0], srv.peer_backoff.wait(pid)
        waits.append(wait)
        # The browser's own ladder keeps asking meanwhile: those are not dials.
        for frac in (0.1, 0.5, 0.9):
            now[0] = start + wait * frac
            before = dialled()
            quiet &= refused(gw, pid, tok) and dialled() == before
        now[0] = start + wait
    check(each_a_dial, "a socket once the wait is out is a dial, and is declined")
    check(quiet, "every socket before the wait is out is declined without a dial")
    check(waits == [2, 4, 8, 16, 32, 64, 120, 120, 120], "the waits double up to the cap", str(waits))
    check(len(lines.about("not reached")) == 1, "nine misses, one line in the log",
          str(lines.about("not reached")))

    print("── one answer starts it from nothing")
    peer = FakePeer(port)
    peer.start()
    try:
        check(browse(gw, pid, tok) == "Salure", "the peer back up is reached when it is due")
        check(srv.peer_backoff.wait(pid) == 0 and srv.peer_backoff.misses(pid) == 0, "and its misses are forgotten")
        check(len(lines.about("answers again")) == 1 and "after 9 dial" in lines.about("answers again")[0],
              "one line says it is back", str(lines.about("answers again")))
        browse(gw, pid, tok)
        check(len(lines.about("answers again")) == 1, "and not again for the next socket")
    finally:
        peer.stop()
    until(lambda: len(srv.peer_spares) == 0, 5)
    check(refused(gw, pid, tok), "gone again, it is declined")
    check(srv.peer_backoff.wait(pid) == 2, "and waited for from the start", str(srv.peer_backoff.wait(pid)))
    check(len(lines.about("not reached")) == 2, "with one line for going away again",
          str(lines.about("not reached")))


if __name__ == "__main__":
    main()
