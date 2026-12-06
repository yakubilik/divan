"""The company board's door: how people on a shared Mac reach the admin's board.

Each person has a macOS user and a daemon of their own, and the board lives on
the admin's. A person may not reach the admin's daemon over TCP at all (the
firewall, docs/MULTIUSER.md), so the board comes to them as a Unix socket each,
made by the admin's daemon:

    <board_door>/<name>.sock      mode 0600, one ACL entry: <name> may use it

The operating system says who is calling: whoever is on mira's socket is mira
(or the admin, whose socket it is), and nothing a request says about its sender
is read. Behind each socket is one small app that answers `POST /rpc` with a
body `{type, data}` and only the types in `TYPES`. What it lets through goes to
the very handlers the admin's devices use, with that person as the actor, and
those ask the rights function (`divan.may`) again. Either refuses an admin's
action on its own.

`forward` is the other end: a daemon with `board_home` set sends every
`board.*` request it gets through that person's socket.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import logging
import os
import re
import socket
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import uvicorn

from . import lang, secret_values
from .errors import Err
from .security import safe_socket

log = logging.getLogger("divan.boarddoor")

READS = frozenset({"board.snapshot", "board.item.get"})
WRITES = frozenset({"board.item.create", "board.item.update", "board.item.move", "board.comment"})
#: All a person's socket answers. The admin's own (`board.answer`,
#: `board.request.decide`) are not here, and neither is anything that is not
#: the board's.
TYPES = READS | WRITES
MAX_BODY = 64 * 1024
WRITES_PER_MIN = 30
#: How often the group is read again: a little under a minute, so that somebody
#: taken out of it has lost their socket within one.
EVERY_S = 50.0
#: How long a person's daemon waits for the admin's, everything included.
TIMEOUT_S = 8.0

# A user name that is safe as a file name, in an ACL entry and as a person's key
# on the board (`divan.person_key`). Lowercase only: the disk does not tell
# `Mira.sock` from `mira.sock`.
_USER = re.compile(r"[a-z][a-z0-9._-]{0,30}")
_ACE = re.compile(r"^\s*\d+: (.*)$", re.M)


@dataclass(frozen=True)
class Caller:
    """Who a request through the door is from, handed to the board's handlers
    where a paired `Device` would be. Made from the socket's own name only."""
    key: str

    @property
    def actor(self) -> dict:
        return {"key": self.key, "name": self.key.capitalize(), "admin": False}


# ── the folder and the sockets in it ────────────────────────────────────────

def members(group: str) -> list[str]:
    """The group's members who are users of this computer, by a usable name."""
    import grp
    import pwd
    try:
        names = grp.getgrnam(group).gr_mem
    except KeyError:
        return []
    out = set()
    for name in names:
        try:
            if _USER.fullmatch(name) and pwd.getpwnam(name):
                out.add(name)
        except KeyError:
            continue
    return sorted(out)


def prepare(folder: Path) -> str | None:
    """Make the door's folder, or say why sockets are not put in the one there.

    It has to be this user's own, a real folder, and one nobody else can put
    anything in or take anything out of: not by its mode, not by an ACL, and
    not by replacing it in the folder above."""
    if not folder.is_absolute():
        return "it is not an absolute path"
    try:
        folder.mkdir(mode=0o755, parents=True, exist_ok=True)
        above, st = folder.parent.lstat(), folder.lstat()
    except OSError as exc:
        return str(exc)
    if not stat.S_ISDIR(st.st_mode) or not stat.S_ISDIR(above.st_mode):
        return "it, or the folder above it, is a link"
    if st.st_uid != os.getuid():
        return "it belongs to another user"
    if not lang._trusted(above.st_uid):
        return "the folder above it belongs to somebody this computer does not trust"
    # A sticky folder (/tmp) is open to everybody, and still nobody can move
    # or remove what is somebody else's in it.
    if st.st_mode & 0o022 or (above.st_mode & 0o022 and not above.st_mode & stat.S_ISVTX):
        return "others can write to it, or to the folder above it"
    if lang._acl_writable(folder, deep=False):
        return "an ACL lets somebody change it, or the folder above it"
    if stat.S_IMODE(st.st_mode) != 0o755:
        os.chmod(folder, 0o755)
    return None


def clear(path: Path) -> None:
    """Remove the socket or the link at `path`, never what a link leads to.
    Anything else is not this daemon's to delete."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not (stat.S_ISSOCK(mode) or stat.S_ISLNK(mode)):
        raise OSError(errno.EEXIST, "something that is not a socket is in its place", str(path))
    path.unlink()


def sweep(folder: Path) -> None:
    """Remove the sockets an earlier run left behind. One that is answered is
    somebody's, and a link leads somewhere else: both stay."""
    for path in folder.glob("*.sock"):
        try:
            if not stat.S_ISSOCK(path.lstat().st_mode):
                continue
            with socket.socket(socket.AF_UNIX) as c:
                c.settimeout(1)
                if c.connect_ex(str(path)) == errno.ECONNREFUSED:
                    path.unlink()
        except OSError as exc:
            log.warning("board door: %s: %s", path, exc)


def bind(path: Path) -> socket.socket:
    """A socket at `path` that only this user can connect to, from its first
    instant. It is not listening yet: nobody is answered before `grant`."""
    clear(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        # The umask is the only say macOS gives over a socket's mode as it is
        # made. It is the whole process's, so it is held for this one call.
        old = os.umask(0o177)
        try:
            sock.bind(str(path))
        finally:
            os.umask(old)
        os.chmod(path, 0o600)
    except BaseException:
        sock.close()
        path.unlink(missing_ok=True)        # `clear` left nothing there that is not this one
        raise
    return sock


def grant(path: Path, name: str) -> None:
    """Let `name`, and nobody else but the owner, use the socket at `path`."""
    entry = f"user:{name} allow read,write"
    for args in (["-N"], ["+a", entry]):
        r = subprocess.run(["/bin/chmod", *args, str(path)], capture_output=True, text=True, timeout=10)
        if r.returncode:
            raise OSError(f"chmod {args[0]}: {r.stderr.strip() or r.returncode}")
    if acl(path) != [entry]:
        raise OSError("the ACL did not come out as it was set")


def acl(path: Path) -> list[str]:
    out = subprocess.run(["/bin/ls", "-led", str(path)], capture_output=True, text=True, timeout=10).stdout
    return _ACE.findall(out)


# ── the admin's side ────────────────────────────────────────────────────────

class Listener(uvicorn.Server):
    """One person's socket. Signals are the daemon's own servers' business
    (`__main__.cmd_serve`): these come and go while it runs, and uvicorn would
    put back the wrong handler when one that is not the newest stops."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


class Rpc:
    """What is behind one person's socket (ASGI)."""

    def __init__(self, door: "BoardDoor", name: str):
        self.door, self.caller = door, Caller(name)
        self.shut = False       # no longer theirs, whatever is still connected

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return
        try:
            answer = {"type": "ok", "data": await self._answer(scope, receive)}
        except Err as exc:
            log.info("%s: %s (%s)", self.caller.key, exc, exc.code)
            answer = {"type": "error", "data": {"message": str(exc), "code": exc.code}}
        except Exception as exc:
            log.warning("%s: a board request failed: %s", self.caller.key, exc)
            answer = {"type": "error", "data": {"message": "the board could not do that", "code": None}}
        # Known keychain values are blanked, as in everything the daemon sends.
        body = json.dumps(secret_values.scrub_obj(answer), default=str).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def _answer(self, scope, receive) -> dict:
        if scope["method"] != "POST" or scope["path"] != "/rpc":
            raise Err("not_allowed", "only POST /rpc is answered here")
        body = await self._body(receive)
        # Asked once the request is here: it may have been on its way since
        # before its sender was taken out of the group.
        if self.shut:
            raise Err("not_allowed", "this socket is closed")
        try:
            req = json.loads(body)
        except (ValueError, RecursionError):
            raise Err("bad_request", "the body is not JSON") from None
        typ = req.get("type") if isinstance(req, dict) else None
        if not isinstance(typ, str):
            raise Err("bad_request", "a request is an object with a string type")
        if typ not in TYPES:
            raise Err("not_allowed", f"{typ[:60]!r} is not answered through this socket")
        data = req.get("data") or {}
        if not isinstance(data, dict):
            raise Err("bad_request", "a request's data is an object")
        if typ in WRITES:
            self.door.count_write(self.caller.key)
        return await getattr(self.door.srv, "h_" + typ.replace(".", "_"))(self.caller, data)

    @staticmethod
    async def _body(receive) -> bytes:
        body, more = b"", True
        try:
            async with asyncio.timeout(TIMEOUT_S):
                while more:
                    part = await receive()
                    if part["type"] != "http.request":
                        raise Err("bad_request", "the request was cut short")
                    body += part.get("body", b"")
                    more = part.get("more_body", False)
                    if len(body) > MAX_BODY:
                        raise Err("too_large", f"a request is at most {MAX_BODY} bytes")
        except TimeoutError:
            raise Err("bad_request", "the request did not arrive in time") from None
        return body


@dataclass
class Opened:
    path: Path
    ident: tuple[int, int]
    app: Rpc
    server: Listener
    task: asyncio.Task

    def in_place(self) -> bool:
        """Whether the file at the path is still the socket made here."""
        try:
            st = self.path.lstat()
        except OSError:
            return False
        return (st.st_dev, st.st_ino) == self.ident


class BoardDoor:
    """The sockets, kept in step with `board_door`, `board_group` and who is in
    that group, for as long as the daemon runs."""

    def __init__(self, srv):
        self.srv = srv
        self.folder: Path | None = None
        self.opened: dict[str, Opened] = {}
        self._swept = False
        self._writes: dict[str, list[float]] = {}
        self._said: dict[str, str] = {}

    async def run(self) -> None:
        try:
            while True:
                try:
                    await self.sync()
                except Exception:
                    log.exception("the board door could not be brought up to date")
                await asyncio.sleep(EVERY_S)
        finally:
            await self.close(list(self.opened))

    async def sync(self) -> None:
        cfg = self.srv.cfg
        cfg.refresh_tunnel()                # board_door and board_group are set by hand
        folder = Path(cfg.board_door).expanduser() if cfg.board_door else None
        if folder != self.folder:
            await self.close(list(self.opened))
            self.folder, self._swept = folder, False
        if folder is None:
            return
        if not hasattr(socket, "AF_UNIX") or not hasattr(os, "getuid"):
            self._say("", "the board door needs unix sockets, which this system does not have")
            return
        why = await asyncio.to_thread(prepare, folder)
        if why:
            self._say("", f"the board door {folder} is not used: {why}")
            await self.close(list(self.opened))
            return
        self._said.pop("", None)
        if not self._swept:
            await asyncio.to_thread(sweep, folder)
            self._swept = True
        # The admin's key on the board is nobody else's: whoever had it would be
        # the one the admin's own items are written by and assigned to.
        admin = self.srv._board_admin()["key"]
        names = []
        for name in await asyncio.to_thread(members, cfg.board_group):
            if name == admin.lower():
                self._say(name, f"no board socket for {name}: that is the admin's own key on the board")
            else:
                names.append(name)
        await self.close([n for n, o in self.opened.items()
                          if n not in names or o.task.done() or not o.in_place()])
        for name in names:
            if name not in self.opened:
                await self._open(folder, name)

    def count_write(self, key: str) -> None:
        """One more write by `key`, or the refusal of one too many. Kept here,
        not behind the socket, so a socket made again starts no new count."""
        now = time.monotonic()
        recent = [t for t in self._writes.get(key, []) if now - t < 60]
        self._writes[key] = recent
        if len(recent) >= WRITES_PER_MIN:
            raise Err("rate_limited", f"at most {WRITES_PER_MIN} changes a minute; try again shortly")
        recent.append(now)

    async def close(self, names: list[str]) -> None:
        going = [self.opened.pop(n) for n in names]
        for o in going:
            o.app.shut = True
            if o.in_place():
                o.path.unlink(missing_ok=True)
            o.server.should_exit = True
        await asyncio.gather(*(o.task for o in going), return_exceptions=True)
        for o in going:
            log.info("board door: %s closed", o.path.name)

    async def _open(self, folder: Path, name: str) -> None:
        path, sock = folder / f"{name}.sock", None
        try:
            sock = bind(path)
            st = path.lstat()
            await asyncio.to_thread(grant, path, name)
            # Listening from here on, not from when uvicorn gets round to it: a
            # socket in `opened` is one whose person is answered, if only after
            # a moment in the queue, and never refused.
            sock.listen()
            app = Rpc(self, name)
            # Never `uds=`: uvicorn makes that socket itself and opens it to
            # everybody (0666). A few connections at a time is all one
            # person's daemon needs.
            server = Listener(uvicorn.Config(
                app, interface="asgi3", lifespan="off", ws="none", proxy_headers=False, server_header=False,
                log_config=None, log_level="warning", access_log=False,
                limit_concurrency=32, timeout_graceful_shutdown=2))
            task = asyncio.create_task(server.serve(sockets=[sock]))
        except BaseException as exc:
            if sock is not None:
                sock.close()
                path.unlink(missing_ok=True)
            if not isinstance(exc, (OSError, subprocess.SubprocessError)):
                raise
            self._say(name, f"no board socket for {name}: {exc}")
            return
        self.opened[name] = Opened(path, (st.st_dev, st.st_ino), app, server, task)
        while not server.started and not task.done():
            await asyncio.sleep(0.01)
        self._said.pop(name, None)
        log.info("board door: %s open", path.name)

    def _say(self, about: str, text: str) -> None:
        """Into the log once, not at every look."""
        if self._said.get(about) != text:
            self._said[about] = text
            log.error("%s", text)


# ── a person's side ─────────────────────────────────────────────────────────

async def forward(path: str, typ: str, data: dict) -> dict:
    """A `board.*` request answered by the board behind the socket at `path`."""
    body = json.dumps({"type": typ, "data": data}).encode()
    if len(body) > MAX_BODY:
        raise Err("too_large", f"a request is at most {MAX_BODY} bytes")
    try:
        async with asyncio.timeout(TIMEOUT_S):
            why = await asyncio.to_thread(safe_socket, path)
            if why and os.path.exists(path):
                raise Err("board_untrusted", f"the company board's socket is not used: {why}")
            if why:
                raise Err("board_unreachable", "the company board is not there: its daemon may be stopped")
            # A connection of its own each time: one kept from before the
            # admin's daemon restarted would fail the first request after it.
            # (`verify` is about TLS, of which a Unix socket has none; on, it
            # would load the certificate store for every request.)
            wire = httpx.AsyncHTTPTransport(uds=path, verify=False)
            async with httpx.AsyncClient(transport=wire, timeout=TIMEOUT_S, trust_env=False) as client:
                r = await client.post("http://board/rpc", content=body,
                                      headers={"content-type": "application/json"})
            answer = r.json()
            if answer["type"] == "ok":
                return answer["data"]
            code, message = answer["data"]["code"], str(answer["data"]["message"])
    except Err:
        raise
    except TimeoutError:
        raise Err("board_unreachable", f"the company board did not answer within {TIMEOUT_S:g} seconds") from None
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        log.info("%s: %s: %s", typ, type(exc).__name__, exc)
        raise Err("board_unreachable", "the company board cannot be reached") from None
    raise Err(code, message)                # the board's own refusal, as it was said
