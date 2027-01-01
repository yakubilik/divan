"""The office: every agent on this computer as a pixel character at a desk.

The drawing is pixtuoid's (github.com/pixtuoid/pixtuoid, MIT): its web build
runs in the page under `office/`, and all it needs from here is the hook lines
its shim sends. Every Claude Code and Codex config dir on this machine has the
pixtuoid plugin, whose hook writes one JSON line per event into a unix socket.

This tap gets those lines one of two ways, both pixtuoid's own protocol
(crates/pixtuoid-core/src/source/hook/relay.rs and unix.rs):

* a pixtuoid window is open and owns the socket: subscribe to it, as a second
  pixtuoid would;
* nothing owns it: own it, as pixtuoid would — the exclusive flock on
  `<sock>.lock`, a fresh bind — and fan the lines out to any pixtuoid that
  starts later and subscribes to us.

Lines are kept for as long as pixtuoid itself would keep an agent that went
quiet (half an hour), so a phone that opens the page sees who is at work now,
replayed at the times the lines arrived.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import stat
import time
from collections import deque
from pathlib import Path

try:
    import fcntl
except ImportError:  # Native Windows still has the daemon's own chat feed.
    fcntl = None

log = logging.getLogger("divan.office")

SUBSCRIBE = b"pixtuoid-subscribe\n"
SUBSCRIBED = b"pixtuoid-subscribed\n"
STATUS = b"pixtuoid-status\n"
# pixtuoid sweeps an idle agent after 30 minutes and a blocked one after an
# hour; a line older than that cannot put anybody on the page.
KEEP_S = 65 * 60
KEEP_LINES = 6000
MAX_LINE = 2 * 1024 * 1024
CONN_TIMEOUT_S = 1.0


def socket_path() -> Path | None:
    """Where the shim sends, by the shim's own rule (pixtuoid-hook paths.rs)."""
    if fcntl is None:
        return None
    env = (os.environ.get("PIXTUOID_SOCKET") or "").strip()
    if env:
        return Path(env)
    xdg = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if xdg and os.path.isabs(xdg):
        return Path(xdg) / "pixtuoid.sock"
    return Path(f"/tmp/pixtuoid-{os.getuid()}") / "pixtuoid.sock"


class OfficeTap:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or socket_path()
        self.lines: deque[tuple[float, str]] = deque(maxlen=KEEP_LINES)
        self.watchers: set[asyncio.Queue] = set()
        # pixtuoid instances subscribed to us while we own the socket
        self.relays: set[asyncio.StreamWriter] = set()
        self.mode = "starting"
        self._lock_fd: int | None = None
        self._server: asyncio.base_events.Server | None = None
        self._since = time.time()
        self._last_hook: float | None = None
        # Called with (epoch_s, line) for each line, by DivanOffice.
        self.on_line = None

    # ── what the page reads ────────────────────────────────────────────────
    def backlog(self) -> list[tuple[float, str]]:
        self._prune()
        return list(self.lines)

    def forget_sessions(self, sessions: set[str]) -> None:
        # Once chat aliases are removed, their old hooks must not reappear
        # in a reset snapshot as unrelated terminal sessions.
        kept = deque(maxlen=KEEP_LINES)
        for ts, line in self.lines:
            try:
                if json.loads(line).get("session_id") in sessions:
                    continue
            except (ValueError, AttributeError):
                pass
            kept.append((ts, line))
        self.lines = kept

    def watch(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self.watchers.add(q)
        return q

    def unwatch(self, q: asyncio.Queue) -> None:
        self.watchers.discard(q)

    def _prune(self) -> None:
        cut = time.time() - KEEP_S
        while self.lines and self.lines[0][0] < cut:
            self.lines.popleft()

    def _land(self, line: str) -> None:
        line = line.strip()
        if not line or not line.startswith("{"):
            return
        now = time.time()
        self._last_hook = now
        self.lines.append((now, line))
        self._prune()
        if self.on_line is not None:
            try:
                self.on_line(now, line)
            except Exception as exc:  # noqa: BLE001
                log.debug("office on_line: %s", exc)
        for q in list(self.watchers):
            try:
                q.put_nowait((now, line))
            except asyncio.QueueFull:
                # A page that stopped reading is dropped, not waited for.
                self.watchers.discard(q)
        if self.relays:
            data = (line + "\n").encode()
            for w in list(self.relays):
                try:
                    w.write(data)
                except Exception:
                    self.relays.discard(w)

    # ── the loop ───────────────────────────────────────────────────────────
    async def run(self) -> None:
        if fcntl is None:
            self.mode = "unsupported"
            return
        while True:
            try:
                if await self._subscribe():
                    continue  # the owner went away: try again at once
                if await self._own():
                    return  # owning until the daemon stops
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("office tap: %s", exc)
            self.mode = "waiting"
            await asyncio.sleep(3)

    async def _subscribe(self) -> bool:
        """Read an owner's lines until it closes. False when there is none."""
        try:
            reader, writer = await asyncio.open_unix_connection(str(self.path), limit=MAX_LINE)
        except (FileNotFoundError, ConnectionRefusedError, OSError):
            return False
        try:
            writer.write(SUBSCRIBE)
            await writer.drain()
            first = await asyncio.wait_for(reader.readline(), 5)
            if first != SUBSCRIBED:
                return False
            self._became("subscribed")
            while True:
                raw = await reader.readline()
                if not raw:
                    return True
                self._land(raw.decode("utf-8", "replace"))
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _own(self) -> bool:
        """Take the socket the way pixtuoid does. False when somebody beat us to it."""
        d = self.path.parent
        if not self.path.name or not d:
            return False
        if not d.exists():
            d.mkdir(mode=0o700, parents=True)
        st = d.stat()
        if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
            log.warning("office tap: %s is not ours alone; not binding", d)
            return False
        lock_path = str(self.path) + ".lock"
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        # The lock is ours: whatever socket file is there belongs to a dead owner
        # (or one from before the lock), so probe it once and clear it.
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.settimeout(0.5)
            probe.connect(str(self.path))
            live = True
        except OSError:
            live = False
        finally:
            probe.close()
        if live:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
            return False
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()
        self._server = await asyncio.start_unix_server(self._conn, path=str(self.path), limit=MAX_LINE)
        os.chmod(self.path, 0o600)
        self._lock_fd = fd
        self._since = time.time()
        self._became("owner")
        async with self._server:
            await self._server.serve_forever()
        return True

    async def _conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                head = await asyncio.wait_for(reader.readline(), CONN_TIMEOUT_S)
            except (asyncio.TimeoutError, ValueError):
                return
            if head == SUBSCRIBE:
                writer.write(SUBSCRIBED)
                await writer.drain()
                self.relays.add(writer)
                with contextlib.suppress(Exception):
                    await reader.read()  # until the subscriber leaves
                self.relays.discard(writer)
                return
            if head == STATUS:
                ago = {} if self._last_hook is None else {"claude-code": int((time.time() - self._last_hook) * 1000)}
                writer.write((json.dumps({"held_for_ms": int((time.time() - self._since) * 1000),
                                          "connected": ["claude-code", "codex"],
                                          "last_hook_ago_ms": ago}) + "\n").encode())
                await writer.drain()
                return
            self._land(head.decode("utf-8", "replace"))
            deadline = time.monotonic() + CONN_TIMEOUT_S
            while (left := deadline - time.monotonic()) > 0:
                try:
                    raw = await asyncio.wait_for(reader.readline(), left)
                except (asyncio.TimeoutError, ValueError):
                    break
                if not raw:
                    break
                self._land(raw.decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001
            log.debug("office conn: %s", exc)
        finally:
            if writer not in self.relays:
                writer.close()

    def _became(self, mode: str) -> None:
        # Said once per change: which way the lines come in is the first thing
        # to know when the office stays empty.
        if mode != self.mode:
            log.warning("office: %s on %s", mode, self.path)
        self.mode = mode

    def status(self) -> dict:
        self._prune()
        return {"mode": self.mode, "lines": len(self.lines), "socket": str(self.path),
                "watchers": len(self.watchers)}


# ── Divan's own chats ──────────────────────────────────────────────────────
#
# The plugin's hooks only reach a CLI started after the plugin was installed,
# and a chat that Divan keeps alive for days never restarts. So every chat is
# put in the office from what the daemon itself knows: the chat list, and the
# events it already broadcasts (server.broadcast). Each becomes the hook line
# Claude Code would have sent, keyed on the chat id, so pixtuoid's reducer does
# the rest. Each product gets a room of its own; a session the plugin reports
# that no Divan chat owns (a terminal, a script) goes to the "Terminal" room.

SRC = "claude-code"
OTHER_ROOM = "Other"
TERMINAL_ROOM = "Terminal"


def _short(chat_id: str) -> str:
    # pixtuoid labels an agent `cc·<cwd basename>` and cuts it at about ten
    # characters; eight of the chat id survive that and say which chat it is.
    return chat_id[:8]


def hook_line(chat_id: str, event: str, ts: float, **extra) -> str:
    short = _short(chat_id)
    body = {"_pixtuoid_source": SRC, "_shim_ts_ms": int(ts * 1000), "hook_event_name": event,
            "session_id": chat_id, "cwd": f"/divan/{short}",
            "transcript_path": f"/divan/{short}/{chat_id}.jsonl", **extra}
    return json.dumps(body, ensure_ascii=False)


class DivanOffice:
    def __init__(self, tap: OfficeTap, list_chats, marks=None) -> None:
        self.tap = tap
        self.list_chats = list_chats  # () -> list[dict], the db's chat rows
        # () -> {product name: logo data URI}, the sign over each product's room
        self.marks = marks
        self.chats: dict[str, dict] = {}
        # every non-deleted Divan chat id (active or archived), and provider
        # session id -> chat id, so plugin lines of a Divan chat are not routed
        # to the Terminal room
        self.known: set[str] = set()
        self.sessions: dict[str, str] = {}
        self._terminal_sessions: dict[str, dict] = {}
        self.watchers: set[asyncio.Queue] = set()
        # What a polling page has not seen yet: (seq, item). Polling rather than
        # only a stream, because a stream through the Cloudflare tunnel can sit
        # buffered and leave the page empty.
        self.seq = 1  # 0 is a page that has seen nothing
        self.log: deque[tuple[int, tuple]] = deque(maxlen=3000)
        tap.on_line = self._tap_line
        self._loaded = False

    # ── the chat list ──────────────────────────────────────────────────────
    def _room(self, chat: dict) -> str:
        return (chat.get("project") or "").strip() or OTHER_ROOM

    def _wanted(self, chat: dict) -> bool:
        # The office shows the chat list as the person sees it: an archived
        # chat leaves its desk at once.
        return not chat.get("archived")

    def load(self) -> None:
        try:
            rows = self.list_chats()
        except Exception as exc:  # noqa: BLE001
            log.warning("office: chat list: %s", exc)
            return
        self._loaded = True
        for c in rows:
            self._remember_sessions(c)
            if self._wanted(c):
                self._adopt(c, quiet=True)

    def _remember_sessions(self, chat: dict) -> None:
        cid = str(chat.get("id") or "")
        if not cid:
            return
        new_chat = cid not in self.known
        self.known.add(cid)
        aliases: set[str] = set()
        if chat.get("provider_session_id"):
            aliases.add(str(chat["provider_session_id"]))
        try:
            for sid in (json.loads(chat.get("session_ids") or "{}") or {}).values():
                if sid:
                    aliases.add(str(sid))
        except Exception:  # noqa: BLE001
            pass
        forget = {cid} if new_chat else set()
        for sid in aliases:
            if self.sessions.get(sid) != cid:
                forget.add(sid)
            self.sessions[sid] = cid
        if forget and hasattr(self.tap, "forget_sessions"):
            self.tap.forget_sessions(forget)
        now = time.time()
        for sid in aliases | {cid}:
            meta = self._terminal_sessions.pop(sid, None)
            if meta is not None:
                body = {"_pixtuoid_source": meta["source"], "_shim_ts_ms": int(now * 1000),
                        "hook_event_name": "SessionEnd", "session_id": sid,
                        "cwd": meta["cwd"], "transcript_path": meta["transcript_path"],
                        "reason": "other"}
                self._send(json.dumps(body, ensure_ascii=False), TERMINAL_ROOM, now)

    def _adopt(self, chat: dict, quiet: bool = False) -> dict:
        cid = chat["id"]
        cur = self.chats.get(cid)
        info = {
            "id": cid, "short": _short(cid), "room": self._room(chat),
            "title": (chat.get("title") or "").strip() or "New chat",
            "busy": (chat.get("status") or "idle") != "idle",
            "since": float(chat.get("created_at") or time.time()),
            "last": cur["last"] if cur else None,  # the last state line
            "tool": cur["tool"] if cur else None,
        }
        self._remember_sessions(chat)
        self.chats[cid] = info
        changed = cur is None or any(cur.get(k) != info[k] for k in ("room", "title"))
        if cur is None and not quiet:
            self._send(hook_line(cid, "SessionStart", time.time(), source="startup"), info["room"])
        if changed and not quiet:
            self._rooms_changed()
        return info

    # ── what the daemon broadcasts ─────────────────────────────────────────
    def _remove(self, cid: str, *, drop_sessions: bool = True) -> None:
        info = self.chats.pop(cid, None)
        aliases = {sid for sid, owner in self.sessions.items() if owner == cid}
        if hasattr(self.tap, "forget_sessions"):
            self.tap.forget_sessions(aliases | {cid})
        if drop_sessions:
            self.known.discard(cid)
            self.sessions = {sid: owner for sid, owner in self.sessions.items() if owner != cid}
        if info is not None:
            self._send(hook_line(cid, "SessionEnd", time.time(), reason="other"), info["room"])
            self._rooms_changed()

    def observe(self, event: dict) -> None:
        kind = event.get("event")
        cid = event.get("chat_id")
        if not cid:
            return
        if not self._loaded:
            self.load()
        data = event.get("data") or {}
        if kind == "chat.deleted":
            self._remove(cid, drop_sessions=True)
            return
        if kind == "chat.updated" and isinstance(data, dict):
            if data.get("archived"):
                self._remember_sessions({"id": cid, **data})
                self._remove(cid, drop_sessions=False)
                return
            self._adopt(data)
            return
        info = self.chats.get(cid)
        if info is None:
            return
        now = time.time()
        line = None
        if kind in ("turn.started", "message.user"):
            info["busy"], info["tool"] = True, None
            line = hook_line(cid, "UserPromptSubmit", now, prompt="")
        elif kind == "tool.use" and isinstance(data, dict):
            info["busy"] = True
            name = str(data.get("name") or data.get("tool") or "Tool")
            tid = str(data.get("id") or "")
            info["tool"] = (name, tid)
            line = hook_line(cid, "PreToolUse", now, tool_name=name, tool_use_id=tid,
                             tool_input=data.get("input") if isinstance(data.get("input"), dict) else {})
        elif kind == "tool.result" and isinstance(data, dict):
            name, tid = info["tool"] or ("Tool", str(data.get("id") or ""))
            info["tool"] = None
            line = hook_line(cid, "PostToolUse", now, tool_name=name, tool_use_id=tid, tool_input={},
                             tool_response={})
        elif kind == "approval.request":
            line = hook_line(cid, "PermissionRequest", now, tool_name=str((data or {}).get("tool") or "Bash"),
                             tool_input={})
        elif kind == "approval.resolved":
            line = hook_line(cid, "UserPromptSubmit", now, prompt="")
        elif kind in ("turn.done", "turn.error"):
            info["busy"], info["tool"] = False, None
            line = hook_line(cid, "Stop", now)
        if line:
            info["last"] = (now, line)
            self._send(line, info["room"], now)

    # ── lines the plugin reports ───────────────────────────────────────────
    def _tap_line(self, ts: float, line: str) -> None:
        if not self._loaded:
            self.load()
        try:
            parsed = json.loads(line)
            sid = str(parsed.get("session_id") or "")
        except Exception:  # noqa: BLE001
            return
        if sid and (sid in self.sessions or sid in self.chats or sid in self.known):
            return
        if sid:
            if parsed.get("hook_event_name") == "SessionEnd":
                self._terminal_sessions.pop(sid, None)
            else:
                self._terminal_sessions.setdefault(sid, {
                    "source": str(parsed.get("_pixtuoid_source") or SRC),
                    "cwd": str(parsed.get("cwd") or ""),
                    "transcript_path": str(parsed.get("transcript_path") or ""),
                })
        self._send(line, TERMINAL_ROOM, ts)

    # ── the page ───────────────────────────────────────────────────────────
    def rooms(self) -> dict:
        if not self._loaded:
            self.load()
        logos: dict[str, str] = {}
        if self.marks is not None:
            try:
                logos = self.marks() or {}
            except Exception as exc:  # noqa: BLE001 - a room without its sign is still a room
                log.debug("office marks: %s", exc)
        names = {c["room"] for c in self.chats.values()} | {TERMINAL_ROOM}
        return {"chats": {c["short"]: {"id": c["id"], "title": c["title"], "room": c["room"], "since": c["since"]}
                          for c in self.chats.values()},
                "count": len(self.chats),
                "rooms": sorted(names),
                "logos": {r: logos[r] for r in names if r in logos}}

    def backlog(self) -> list[tuple[float, str, str]]:
        """Every chat as it is now: its start, then where it is.

        The starts come first and a product's chats one after another, biggest
        product first: pixtuoid seats agents in the order they arrive, so each
        product's chats sit together, a corner of the office each.
        """
        if not self._loaded:
            self.load()
        now = time.time()
        by_room: dict[str, list[dict]] = {}
        for c in self.chats.values():
            by_room.setdefault(c["room"], []).append(c)
        order = sorted(by_room, key=lambda r: (r == OTHER_ROOM, -len(by_room[r]), r.lower()))
        seated = [c for r in order for c in sorted(by_room[r], key=lambda c: c["since"])]
        out: list[tuple[float, str, str]] = []
        t0 = now - 60 - len(seated)
        for i, c in enumerate(seated):
            out.append((t0 + i, hook_line(c["id"], "SessionStart", t0 + i, source="startup"), c["room"]))
        t1 = now - 30
        for i, c in enumerate(seated):
            if c["last"] is not None:
                ts = max(c["last"][0], t1 + i * 0.01)
                out.append((ts, c["last"][1], c["room"]))
            elif c["busy"]:
                out.append((t1 + i * 0.01, hook_line(c["id"], "UserPromptSubmit", t1, prompt=""), c["room"]))
            else:
                out.append((t1 + i * 0.01, hook_line(c["id"], "Stop", t1), c["room"]))
        for ts, line in self.tap.backlog():
            try:
                sid = str(json.loads(line).get("session_id") or "")
            except Exception:  # noqa: BLE001
                continue
            if not (sid in self.sessions or sid in self.chats or sid in self.known):
                out.append((ts, line, TERMINAL_ROOM))
        out.sort(key=lambda x: x[0])
        return out

    def watch(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self.watchers.add(q)
        return q

    def unwatch(self, q: asyncio.Queue) -> None:
        self.watchers.discard(q)

    def poll(self, after: int) -> dict:
        """Everything after `after`, or the whole office when the page is new
        or has fallen further behind than the log keeps."""
        oldest = self.log[0][0] if self.log else self.seq + 1
        if after <= 0 or after < oldest - 1 or after > self.seq:
            return {"seq": self.seq, "reset": True, "rooms": self.rooms(),
                    "backlog": [[int(t * 1000), l, r] for t, l, r in self.backlog()]}
        items = []
        for n, item in self.log:
            if n <= after:
                continue
            if item[0] == "rooms":
                items.append(["rooms", item[1]])
            else:
                items.append(["line", int(item[1] * 1000), item[2], item[3]])
        return {"seq": self.seq, "items": items}

    def _put(self, item) -> None:
        self.seq += 1
        self.log.append((self.seq, item))
        for q in list(self.watchers):
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                self.watchers.discard(q)

    def _send(self, line: str, room: str, ts: float | None = None) -> None:
        self._put(("line", ts or time.time(), line, room))

    def _rooms_changed(self) -> None:
        self._put(("rooms", self.rooms()))
