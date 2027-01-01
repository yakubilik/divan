"""The company board's door: how people on a shared Mac reach the admin's board.

Each person has a macOS user and a daemon of their own, and the board lives on
the admin's. A person may not reach the admin's daemon over TCP at all (the
firewall, docs/MULTIUSER.md), so the board comes to them as a Unix socket each,
made by the admin's daemon:

    <board_door>/<name>.sock      mode 0600, one ACL entry: <name> may use it

The operating system says who is calling: a connection to mira's socket is
answered when the process at its other end is mira's, and nothing a request says
about its sender is read. Behind each socket is one small app that answers `POST
/rpc` with a body `{type, data}` and only the types in `TYPES`. What it lets
through goes to the very handlers the admin's devices use, with that person as
the actor, and those ask the rights function (`divan.may`) again. Either refuses
an admin's action on its own.

All of it happens in the admin's daemon, beside their phones and agents, so
nothing a person sends may cost it more than a fixed amount: `Wire` holds every
connection to the limits below, and each person's are counted on their own.

`forward` is the other end: a daemon with `board_home` set sends every
`board.*` request it gets through that person's socket. It also keeps the
company's products as its own read-only copies (`products`, `clones`,
`Board.adopt_company`), so its home page and its chats know them too.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import functools
import json
import logging
import math
import os
import re
import socket
import stat
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from . import divan as divanmod
from . import lang, secret_values, utf8
from .errors import Err
from .security import safe_socket

log = logging.getLogger("divan.boarddoor")

READS = frozenset({"board.snapshot", "board.item.get", "board.people", "board.minutes.inbox"})
WRITES = frozenset({"board.item.create", "board.item.update", "board.item.move", "board.comment",
                    "board.item.plan", "board.sprint.create", "board.sprint.update",
                    "board.sprint.start", "board.sprint.complete", "board.sprint.delete",
                    "board.meeting.create", "board.meeting.update", "board.meeting.entry",
                    "board.meeting.card", "board.meeting.delete", "board.minutes.share"})
#: Extra board requests answered only for people listed in `board_admins`.
ADMIN_WRITES = frozenset({"board.answer", "board.request.decide"})
#: All a non-admin person's socket answers. The admin's own (`board.answer`,
#: `board.request.decide`) are answered only for `board_admins`, and nothing
#: outside the board is ever answered here.
TYPES = READS | WRITES
MAX_BODY = 64 * 1024
#: The request line and the headers together.
MAX_HEAD = 16 * 1024
WRITES_PER_MIN = 30
#: A client with the board open asks every four seconds, and as often again for
#: the item it has open: four of those at once.
READS_PER_MIN = 120
#: Connections one person's socket holds. Their daemon makes one per request.
MAX_OPEN = 32
#: How long a connection has to say what it wants, and how long it lasts in all,
#: reading the answer included. A person's daemon has given up long before.
HEAD_S = 5.0
WHOLE_S = 30.0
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
    admin: bool = False

    @property
    def actor(self) -> dict:
        return {"key": self.key, "name": self.key.capitalize(), "admin": self.admin}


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


def uid_of(name: str) -> int:
    import pwd
    try:
        return pwd.getpwnam(name).pw_uid
    except KeyError:
        raise OSError(f"{name} is not a user of this computer") from None


def peer_uid(sock) -> int | None:
    """The user whose process made this connection, as the system has it, or
    None where it does not say."""
    try:
        if hasattr(socket, "SO_PEERCRED"):              # Linux: pid, uid, gid
            return struct.unpack("iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        # macOS: LOCAL_PEERCRED of SOL_LOCAL, which Python has no names for. A
        # `struct xucred` of 76 bytes: its version, the uid, the groups.
        version, uid = struct.unpack_from("II", sock.getsockopt(0, 1, 76))
        return uid if version == 0 else None
    except (OSError, struct.error):
        return None


# ── the admin's side ────────────────────────────────────────────────────────

class Listener(uvicorn.Server):
    """One person's socket. Signals are the daemon's own servers' business
    (`__main__.cmd_serve`): these come and go while it runs, and uvicorn would
    put back the wrong handler when one that is not the newest stops."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


class Wire(H11Protocol):
    """One connection to a person's socket: theirs, for one request, and held to
    the limits. uvicorn has none for a connection that says nothing, and its
    other parser (httptools) none for the size of the headers."""

    def __init__(self, rpc: "Rpc", **kw):
        super().__init__(**kw)
        self.rpc = rpc

    @property
    def idle(self) -> bool:
        """Whether its request line and headers are still not here."""
        return self.cycle is None

    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self.since = self.loop.time()
        self.timer = self.loop.call_later(HEAD_S, self._overdue)
        uid = peer_uid(transport.get_extra_info("socket"))
        if uid != self.rpc.uid:
            self.rpc.door.stranger(self.rpc.caller.key, uid)
            self._drop()
        elif len(self.connections) > MAX_OPEN:
            # The one that has said nothing for the longest makes room. That is
            # this one, when all the others are being answered.
            min((c for c in self.connections if c.idle), key=lambda c: c.since)._drop()

    def data_received(self, data: bytes) -> None:
        # In small pieces: h11 measures the headers only while their end is
        # missing, and would take any size that is here whole in one read.
        for at in range(0, len(data), 1024):
            if self.transport.is_closing():
                return
            super().data_received(data[at:at + 1024])

    def connection_lost(self, exc: Exception | None) -> None:
        self.timer.cancel()                 # it would keep all of this until it ran
        super().connection_lost(exc)

    def _overdue(self) -> None:
        if self.idle:
            self._drop()
        else:
            self.timer = self.loop.call_later(WHOLE_S - HEAD_S, self._drop)

    def _drop(self) -> None:
        """Closed now, and what was not sent yet with it: whoever does not read
        their answer would otherwise keep it, and the connection, here."""
        self.connections.discard(self)
        self.transport.abort()


class Rpc:
    """What is behind one person's socket (ASGI)."""

    def __init__(self, door: "BoardDoor", name: str, uid: int):
        self.door, self.caller, self.uid = door, Caller(name), uid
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
        # One request and the connection is done: a person's daemon makes a new
        # one for each, and one kept open is one more to set limits for.
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
            (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})

    async def _answer(self, scope, receive) -> dict:
        # The body first, whatever is asked: closed on a client that is still
        # sending, the answer could be lost with the connection.
        body = await self._body(receive)
        if scope["method"] != "POST" or scope["path"] != "/rpc":
            raise Err("not_allowed", "only POST /rpc is answered here")
        # Asked once the request is here: it may have been on its way since
        # before its sender was taken out of the group.
        if self.shut:
            raise Err("not_allowed", "this socket is closed")
        try:
            # As on the panel's socket: half of a surrogate pair is U+FFFD.
            req = utf8.loads(body)
        except (ValueError, RecursionError):
            raise Err("bad_request", "the body is not JSON") from None
        typ = req.get("type") if isinstance(req, dict) else None
        if not isinstance(typ, str):
            raise Err("bad_request", "a request is an object with a string type")
        caller = self.door.caller(self.caller.key)
        allowed = TYPES | ADMIN_WRITES if caller.admin else TYPES
        if typ not in allowed:
            raise Err("not_allowed", f"{typ[:60]!r} is not answered through this socket")
        data = req.get("data") or {}
        if not isinstance(data, dict):
            raise Err("bad_request", "a request's data is an object")
        self.door.count(caller.key, typ)
        return await getattr(self.door.srv, "h_" + typ.replace(".", "_"))(caller, data)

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
        self._asked: dict[tuple[str, bool], list[float]] = {}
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
        self.srv.door_people = names
        await self.close([n for n, o in self.opened.items()
                          if n not in names or o.task.done() or not o.in_place()])
        for name in names:
            if name not in self.opened:
                await self._open(folder, name)

    def caller(self, key: str) -> Caller:
        """The caller for `key`, with admin rights when `board_admins` names them."""
        self.srv.cfg.refresh_tunnel()
        return Caller(key, admin=key in self.srv.cfg.board_admins)

    def count(self, key: str, typ: str) -> None:
        """One more request by `key`, or the refusal of one too many: changes
        and reads each have a count of their own. Kept here, not behind the
        socket, so a socket made again starts no new count."""
        write, now = (typ in WRITES or typ in ADMIN_WRITES), time.monotonic()
        most, what = (WRITES_PER_MIN, "changes") if write else (READS_PER_MIN, "reads")
        recent = [t for t in self._asked.get((key, write), []) if now - t < 60]
        self._asked[key, write] = recent
        if len(recent) >= most:
            raise Err("rate_limited", f"at most {most} {what} a minute; try again shortly")
        recent.append(now)

    def stranger(self, name: str, uid: int | None) -> None:
        self._say(f"{name}.sock", f"board door: {name}'s socket is theirs alone, and a process of"
                                  f" {'an unknown user' if uid is None else f'user {uid}'} was refused on it")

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
            app = Rpc(self, name, await asyncio.to_thread(uid_of, name))
            # Listening from here on, not from when uvicorn gets round to it: a
            # socket in `opened` is one whose person is answered, if only after
            # a moment in the queue, and never refused.
            sock.listen(MAX_OPEN)
            # Never `uds=`: uvicorn makes that socket itself and opens it to
            # everybody (0666). `backlog` is also how many connections are
            # taken before anything else of the daemon has its turn, and before
            # `Wire` has seen them. `limit_concurrency` (503) is for requests
            # whose connection is gone; one more than `Wire` holds, or idle
            # connections would count against the person's next request.
            server = Listener(uvicorn.Config(
                app, http=functools.partial(Wire, app), h11_max_incomplete_event_size=MAX_HEAD,
                interface="asgi3", lifespan="off", ws="none", proxy_headers=False, server_header=False,
                log_config=None, log_level="warning", access_log=False,
                backlog=MAX_OPEN, limit_concurrency=MAX_OPEN + 1, timeout_graceful_shutdown=2))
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


#: A product's id as the admin's board makes them (`divan.new_id`), and the
#: holding place's.
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


#: 10000-01-01 UTC: the first moment `datetime` cannot hold.
LAST_MOMENT = 253402300800.0


def _moment(value) -> float | None:
    """A time as the admin's board keeps one, or None: never text or a bool,
    and never a number SQLite cannot store as itself (NaN comes back NULL and
    would look changed on every round; a huge integer is no float at all),
    nor one past the year 9999 that no date can hold."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) and 0 <= value < LAST_MOMENT else None


def products(answer: dict) -> list[dict]:
    """The company's products out of a `board.snapshot` answer, every field
    checked as a product of this board's own would be, and the holding place
    left out: this daemon has its own."""
    out = []
    for p in answer.get("projects") or []:
        if not isinstance(p, dict) or p.get("hidden") or not _ID.fullmatch(str(p.get("id") or "")):
            continue
        name = " ".join(str(p.get("name") or "").split())[:divanmod.MAX_TITLE]
        slug = divanmod.slugify(str(p.get("slug") or ""))
        if not name or slug == divanmod.UNFILED:
            continue
        try:
            key = divanmod.project_key(p.get("key"))
        except ValueError:
            key = ""
        try:
            sort = int(p.get("sort") or 0)
        except (TypeError, ValueError, OverflowError):
            sort = 0
        if not -2**63 <= sort < 2**63:                   # SQLite's integer, or no product is stored
            sort = 0
        repos = p.get("repos") if isinstance(p.get("repos"), list) else []
        # An older admin's board says neither: that is no stage and no start day.
        stage = p.get("stage") if p.get("stage") in divanmod.STAGES else ""
        out.append({"id": p["id"], "name": name, "slug": slug, "key": key,
                    "summary": str(p.get("summary") or "")[:divanmod.MAX_SUMMARY],
                    "kind": divanmod.project_kind(p.get("kind")), "sort": sort,
                    "stage": stage, "started_at": _moment(p.get("started_at")),
                    "repos": [r for r in repos if isinstance(r, str) and divanmod.REPO_NAME.match(r)]})
    return out


def clones(roots: list[str]) -> dict[str, list[str]]:
    """This person's clones of the company's repositories: repository name ->
    the folders right inside `roots` whose `origin` ends in that name (a
    mirror's `/opt/repos/<name>.git`, or the code host's). Where a person
    starts work on a company repository (docs/MULTIUSER.md, "Prototypes on
    company repos"); a folder that is a link is not followed."""
    out: dict[str, list[str]] = {}
    for root in roots:
        try:
            folders = sorted(Path(root).expanduser().iterdir())
        except OSError:
            continue
        for folder in folders:
            try:
                if folder.is_symlink() or not (folder / ".git").exists():
                    continue
                r = subprocess.run(["git", "-C", str(folder), "config", "--get", "remote.origin.url"],
                                   capture_output=True, text=True, timeout=5)
            except (OSError, subprocess.SubprocessError):
                continue
            name = re.sub(r"\.git$", "", re.split(r"[/:]", r.stdout.strip().rstrip("/"))[-1])
            if divanmod.REPO_NAME.match(name):
                out.setdefault(name, []).append(str(folder))
    return out
