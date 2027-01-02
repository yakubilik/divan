"""The company board through a socket per person (`divan.boarddoor`), one test
per thing it promises. Real sockets in a temporary folder, real uvicorn behind
them, the board of `board_world`. The people are this user and `nobody`: an ACL
can name both, and no test needs a second login.

The ACL itself is macOS's. Where there is none the sockets are the owner's
alone, which is enough for what is said through them.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import tracemalloc
import types
from pathlib import Path

import httpx
import pytest
import uvicorn

if sys.platform == "win32":
    pytest.skip("unix sockets", allow_module_level=True)
import grp
import pwd

from board_world import ADMIN, run, world  # noqa: F401  (a fixture)
from divan import boarddoor, config
from divan import server as servermod
from divan.boarddoor import BoardDoor, Caller
from divan.config import Config
from divan.errors import Err
from divan.server import Server

ME, OTHER = pwd.getpwuid(os.getuid()).pw_name, "nobody"
# The admin's key on the board: the world's, unless this login has that name.
# Then the person at the socket would be the admin too, and the door rightly
# opens no socket for the admin's own key.
BOSS = ADMIN["key"] if ME != ADMIN["key"] else "boss"
UID_OF = boarddoor.uid_of
mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="macOS ACLs")


@pytest.fixture()
def people(monkeypatch):
    """Who is in the group; a test changes the list to change the group."""
    names = [ME, OTHER]
    monkeypatch.setattr(boarddoor, "members", lambda group: sorted(names))
    # One login plays both, so on both sockets it is the person's own. A test
    # of who is turned away puts the real one back.
    monkeypatch.setattr(boarddoor, "uid_of", lambda name: os.getuid())
    if sys.platform != "darwin":
        monkeypatch.setattr(boarddoor, "grant", lambda path, name: None)
    return names


@pytest.fixture()
def door(world, people):                                         # noqa: F811
    """The admin's door, not open yet, in a folder short enough for a socket."""
    top = Path(tempfile.mkdtemp(prefix="dv", dir="/tmp")).resolve()
    cfg = world.srv.cfg
    cfg.refresh_tunnel()            # the file is read; what is set here now stays
    cfg.people, cfg.board_door = {BOSS: []}, str(top / "board")
    yield BoardDoor(world.srv)
    shutil.rmtree(top, ignore_errors=True)


@contextlib.asynccontextmanager
async def opened(door):
    await door.sync()
    try:
        yield Path(door.srv.cfg.board_door)
    finally:
        await door.close(list(door.opened))


async def rpc(path, body, *, method="POST", at="/rpc"):
    """One request straight at a socket, as anybody who can use it may send it."""
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(path))) as client:
        answer = (await client.request(method, f"http://board{at}", content=content)).json()
    return answer["data"] if answer["type"] == "ok" else {"error": answer["data"]["code"]}


@pytest.fixture()
def persons_daemon(monkeypatch, tmp_path):
    """A person's own daemon with `board_home` set, asked as a phone asks it."""
    made = []

    def make(home: Path):
        monkeypatch.setattr(servermod, "DB_PATH", tmp_path / "person.sqlite")
        cfg = Config.load()
        cfg.refresh_tunnel()
        cfg.demo, cfg.board_home = False, str(home)
        srv = Server(cfg)
        srv._versions = {p: None for p in servermod.PROVIDERS}
        made.append(srv)

        async def ask(typ, data=None):
            sent = []

            async def send_to(ws, payload, **kw):
                sent.append(payload)
            srv.send_to = send_to
            await srv._dispatch(None, None, {"id": 1, "type": typ, "data": data or {}})
            return sent[0]["data"] if sent[0]["type"] == "ok" else {"error": sent[0]["data"]["code"]}
        return srv, ask
    yield make
    for srv in made:
        srv.db._c.close()               # as `world` closes its own


# ── 1 ────────────────────────────────────────────────────────────────────────

@mac_only
def test_one_socket_per_member_that_names_only_them(door, people, monkeypatch, caplog):
    folder = Path(door.srv.cfg.board_door)
    folder.mkdir()
    victim = folder.parent / "victim"
    victim.write_text("kept")
    (folder / f"{ME}.sock").symlink_to(victim)          # a link where a socket goes
    stale = socket.socket(socket.AF_UNIX)
    stale.bind(str(folder / "gone.sock"))               # and one a dead daemon left
    stale.close()

    # What another user would meet before the ACL is set: the owner's alone by
    # its mode, and nobody listening.
    before, real = [], boarddoor.grant

    def grant(path, name):
        with socket.socket(socket.AF_UNIX) as c:
            before.append((oct(stat.S_IMODE(path.lstat().st_mode)), c.connect_ex(str(path)) != 0,
                           boarddoor.acl(path)))
        real(path, name)
    monkeypatch.setattr(boarddoor, "grant", grant)

    async def main():
        async with opened(door):
            assert stat.S_IMODE(folder.lstat().st_mode) == 0o755
            assert sorted(p.name for p in folder.iterdir()) == sorted([f"{ME}.sock", f"{OTHER}.sock"])
            for name in (ME, OTHER):
                path = folder / f"{name}.sock"
                st = path.lstat()
                assert stat.S_ISSOCK(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
                ls = subprocess.run(["/bin/ls", "-le", str(path)], capture_output=True, text=True).stdout
                assert [ln.strip() for ln in ls.splitlines()[1:]] == [f"0: user:{name} allow read,write"]
            assert before == [("0o600", True, [])] * 2
            assert victim.read_text() == "kept" and victim.exists()
            # A folder somebody else can write is not used, not even one that
            # was fine a minute ago.
            for widen, narrow in ((["777"], ["755"]), (["+a", f"user:{OTHER} allow add_file"], ["-N"])):
                subprocess.run(["/bin/chmod", *widen, str(folder)], check=True)
                await door.sync()
                assert not door.opened and not list(folder.iterdir())
                subprocess.run(["/bin/chmod", *narrow, str(folder)], check=True)
                await door.sync()
                assert set(door.opened) == {ME, OTHER}
        assert not list(folder.iterdir()), "a closed door leaves no socket behind"
        # A socket that is answered (the voice engine's, say) is not a stale one.
        with boarddoor.bind(folder / "talk.sock") as live:
            live.listen()
            boarddoor.sweep(folder)
            assert (folder / "talk.sock").exists()
        (folder / "talk.sock").unlink()
        # An ACL that cannot be set is no socket at all, and a line in the log.
        people[:] = ["nosuchuser"]
        async with opened(door):
            assert not door.opened and not list(folder.iterdir())
        assert "no board socket for nosuchuser" in caplog.text
    run(main())


# ── 2 ────────────────────────────────────────────────────────────────────────

def test_a_persons_daemon_answers_from_the_admins_board_in_their_name(
        world, door, persons_daemon, monkeypatch, tmp_path):     # noqa: F811
    async def main():
        async with opened(door) as folder:
            product = world.board.create_project("Divan", repos=[str(world.root / "divan")])
            srv, ask = persons_daemon(folder / f"{ME}.sock")
            assert srv.host_info()["board"] == "relay" and world.srv.cfg.board_home == ""
            # Whatever the request says about its sender is not read.
            boss = {**ADMIN, "key": BOSS}
            liar = {**boss, "created_by": BOSS, "who": BOSS, "actor": boss, "you": boss}
            item = (await ask("board.item.create", {"project_id": product["id"], "title": "Mine",
                                                    "column": "in_progress", **liar}))["item"]
            assert (item["created_by"], item["column"]) == (ME, "ice_box")
            moved = await ask("board.item.move", {"item_id": item["id"], "column": "queued", **liar})
            assert moved["item"]["column"] == "queued"
            said = await ask("board.comment", {"item_id": item["id"], "text": "hello", **liar})
            assert said["event"]["who"] == ME
            # The same three on the admin's board itself, and nothing on theirs.
            events = [(e["kind"], e["who"]) for e in world.board.events(item["id"])]
            assert events == [("created", ME), ("moved", ME), ("comment", ME)]
            snap = await ask("board.snapshot")
            assert snap["you"] == {"key": ME, "name": ME.capitalize(), "admin": False}
            assert [i["title"] for i in snap["items"]] == ["Mine"]
            assert not srv.db.divan.company(admin=True)[1]
            # `divan-person board` writes the file under a running daemon: it is
            # followed, and a save keeps it.
            monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
            config.CONFIG_PATH.write_text('board_home = "/a/b.sock"\n')
            assert srv._board_home() == "/a/b.sock"
            config.CONFIG_PATH.write_text('board_home = "/a/c.sock"\nboard_door = "/a"\nboard_group = "team"\n')
            os.utime(config.CONFIG_PATH, (1, 1))        # Linux may give two writes this close the same time
            monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
            monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
            srv.cfg.save()
            again = Config.load()
            assert (again.board_home, again.board_door, again.board_group) == ("/a/c.sock", "/a", "team")
    run(main())


# ── 3 ────────────────────────────────────────────────────────────────────────

def test_the_six_types_pass_and_every_other_is_refused_twice(world, door):   # noqa: F811
    async def main():
        async with opened(door) as folder:
            path = folder / f"{ME}.sock"
            product = world.board.create_project("Divan", repos=[str(world.root / "divan")])

            async def ask(typ, **data):
                return await rpc(path, {"type": typ, "data": data})
            item = (await ask("board.item.create", project_id=product["id"], title="One"))["item"]["id"]
            assert (await ask("board.snapshot"))["items"]
            assert (await ask("board.item.get", item_id=item))["item"]["title"] == "One"
            assert (await ask("board.item.update", item_id=item, priority="high"))["item"]["priority"] == "high"
            assert (await ask("board.item.move", item_id=item, column="done"))["item"]["column"] == "done"
            assert (await ask("board.comment", item_id=item, text="hi"))["event"]["who"] == ME

            # Every request the daemon knows, by a name `_dispatch` would take.
            known = {n[2:].replace("_", ".") for n in dir(world.srv) if n.startswith("h_")}
            assert boarddoor.TYPES < known
            assert {"board.answer", "board.request.decide", "divan.snapshot", "ustabasi.list", "chat.send"} < known
            others = [*sorted(known - boarddoor.TYPES), "board_comment", "board.snapshot ", "board.", ""]
            for typ in others:
                assert await ask(typ, item_id=item, text="x", decision="approve") == {"error": "not_allowed"}, typ
            for method, at in (("GET", "/rpc"), ("POST", "/"), ("POST", "/ws"), ("GET", "/health")):
                got = await rpc(path, {"type": "board.snapshot"}, method=method, at=at)
                assert got == {"error": "not_allowed"}, (method, at)

            # The rights function says no by itself, with no door in front of it.
            for handler in (world.srv.h_board_answer, world.srv.h_board_request_decide):
                with pytest.raises(Err) as no:
                    await handler(Caller(ME), {"item_id": item, "text": "x", "decision": "approve"})
                assert no.value.code == "not_allowed"

            # The size of a request, and how many changes a minute.
            fits = {"type": "board.snapshot", "data": {"pad": ""}}
            fits["data"]["pad"] = "x" * (boarddoor.MAX_BODY - len(json.dumps(fits)))
            assert "items" in await rpc(path, fits)
            fits["data"]["pad"] += "x"
            assert await rpc(path, fits) == {"error": "too_large"}
            for junk in (b"[" * 60000, b"not json", b"[]", b'{"type": 1}', b'{"type": "board.comment", "data": [1]}'):
                assert await rpc(path, junk) == {"error": "bad_request"}
            said = [await ask("board.comment", item_id=item, text="again") for _ in range(27)]
            assert [a.get("error") for a in said] == [None] * 26 + ["rate_limited"], "30 writes with the four above"
            assert "items" in await ask("board.snapshot"), "reading goes on"
            theirs = await rpc(folder / f"{OTHER}.sock",
                               {"type": "board.comment", "data": {"item_id": item, "text": "mine"}})
            assert theirs["event"]["who"] == OTHER, "one person's count is not another's"
    run(main())


# ── 4 ────────────────────────────────────────────────────────────────────────

@mac_only
def test_the_system_refuses_a_socket_whose_acl_names_somebody_else(door, persons_daemon):
    """This process owns both sockets, as the admin does, so it is first put
    where a person stands: the owner's bits are taken off, and what is left is
    the ACL the door set. Then it may use the one that names its user, and the
    system refuses it the one that names another."""
    async def main():
        async with opened(door) as folder:
            for name in (ME, OTHER):
                os.chmod(folder / f"{name}.sock", 0)
            probe = ("import socket, sys\n"
                     "s = socket.socket(socket.AF_UNIX)\n"
                     "try: s.connect(sys.argv[1]); print('in')\n"
                     "except OSError as e: print(type(e).__name__)\n")
            got = {name: (await asyncio.to_thread(
                subprocess.run, [sys.executable, "-c", probe, str(folder / f"{name}.sock")],
                capture_output=True, text=True)).stdout.strip() for name in (ME, OTHER)}
            assert got == {ME: "in", OTHER: "PermissionError"}
            _, mine = persons_daemon(folder / f"{ME}.sock")
            assert "items" in await mine("board.snapshot")
            _, theirs = persons_daemon(folder / f"{OTHER}.sock")
            assert await theirs("board.snapshot") == {"error": "board_unreachable"}
    run(main())


# ── 5 ────────────────────────────────────────────────────────────────────────

def test_the_admins_daemon_stopped_is_board_unreachable_until_it_is_back(
        door, persons_daemon):
    async def main():
        path = Path(door.srv.cfg.board_door) / f"{ME}.sock"
        _, ask = persons_daemon(path)

        async def fails_in() -> float:
            t = time.monotonic()
            assert await ask("board.snapshot") == {"error": "board_unreachable"}
            return time.monotonic() - t
        async with opened(door):
            assert "items" in await ask("board.snapshot")
        assert await fails_in() < 8, "stopped: no socket"
        # Killed: its socket is still there, and nobody answers on it.
        boarddoor.bind(path).close()
        assert await fails_in() < 8, "refused"
        # Stuck: it takes the connection and says nothing.
        path.unlink()
        with boarddoor.bind(path) as stuck:
            stuck.listen()
            # Eight seconds, and some room for a busy computer to say so.
            assert boarddoor.TIMEOUT_S == 8 and 7.9 < await fails_in() < 12
            # Not one to talk to at all.
            os.chmod(path, 0o666)
            assert await ask("board.snapshot") == {"error": "board_untrusted"}
        async with opened(door):                # back, over what the last one left
            assert "items" in await ask("board.snapshot"), "the very next request"
    run(main())


# ── 6 ────────────────────────────────────────────────────────────────────────

def test_the_sockets_follow_the_group(door, people, monkeypatch):
    assert boarddoor.EVERY_S < 60
    monkeypatch.setattr(boarddoor, "EVERY_S", 0.05)
    startup = boarddoor.Listener.startup

    async def slowly(self, sockets=None):       # a busy computer: a socket that is there is answered even so
        await asyncio.sleep(0.3)
        await startup(self, sockets=sockets)
    monkeypatch.setattr(boarddoor.Listener, "startup", slowly)

    async def until(names):
        folder = Path(door.srv.cfg.board_door)
        for _ in range(1000):
            if folder.is_dir() and {p.stem for p in folder.iterdir()} == set(door.opened) == names:
                return True
            await asyncio.sleep(0.02)
        return False

    async def main():
        people[:] = [ME]
        task = asyncio.create_task(door.run())
        try:
            assert await until({ME})
            people.append(OTHER)
            assert await until({ME, OTHER}), "added: a socket"
            # Somebody connected when they are taken out is not answered either.
            reader, writer = await asyncio.open_unix_connection(str(door.opened[OTHER].path))
            body = b'{"type": "board.snapshot"}'
            writer.write(b"POST /rpc HTTP/1.1\r\nhost: board\r\ncontent-length: %d\r\n\r\n" % len(body))
            await writer.drain()
            async with asyncio.timeout(20):
                while not door.opened[OTHER].server.server_state.tasks:     # until it is being read
                    await asyncio.sleep(0.02)
            people.remove(OTHER)
            assert await until({ME}), "removed: no socket"
            writer.write(body)
            assert b"not_allowed" in await asyncio.wait_for(reader.read(), 10)
            writer.close()
            # The admin's key on the board is nobody else's, whoever is in the group.
            people.append(OTHER)
            assert await until({ME, OTHER})
            door.srv.cfg.people = {OTHER: []}
            assert await until({ME}), "a person never has the admin's key"
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert await until(set())
    run(main())


def test_the_group_is_read_for_users_with_a_usable_name(monkeypatch):
    asked = []
    monkeypatch.setattr(grp, "getgrnam", lambda g: asked.append(g) or types.SimpleNamespace(
        gr_mem=[ME, "../up", "nosuchuser", "_www", "a b", ME.upper(), f"{ME}\n"]))
    assert boarddoor.members("divanpeople") == [ME] and asked == ["divanpeople"]


# ── 7 ────────────────────────────────────────────────────────────────────────

def test_without_the_settings_nothing_is_opened_or_forwarded(world, monkeypatch, tmp_path):  # noqa: F811
    async def main():
        srv = world.srv
        srv.cfg.demo = True
        door = BoardDoor(srv)
        await door.sync()
        assert door.folder is None and not door.opened
        assert srv._board_home() == "" and srv.host_info()["board"] == "home"
        monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
        monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
        monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
        Config().save()
        assert "board_" not in config.CONFIG_PATH.read_text()
    run(main())


# ── 8 ────────────────────────────────────────────────────────────────────────

# Another process, as a person's would be: this one has 256 files at most.
CROWD = """
import resource, socket, sys, time
path, many = sys.argv[1], int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_NOFILE, (many + 64, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
held = []
while len(held) < many:
    s = socket.socket(socket.AF_UNIX)
    try:
        s.connect(path)
        held.append(s)
    except OSError:                 # the queue is full for a moment
        s.close()
        time.sleep(0.001)
print("all in", flush=True)
sys.stdin.read()
"""
READ = {"type": "board.snapshot"}


def head(length: int, extra: bytes = b"") -> bytes:
    return b"POST /rpc HTTP/1.1\r\nhost: board\r\n%scontent-length: %d\r\n\r\n" % (extra, length)


async def until(true, seconds: float = 20) -> None:
    async with asyncio.timeout(seconds):
        while not true():
            await asyncio.sleep(0.01)


async def hung_up(reader) -> bytes:
    """What is still said on a connection before the door closes it."""
    said = b""
    with contextlib.suppress(ConnectionError):
        async with asyncio.timeout(20):
            while part := await reader.read(65536):
                said += part
    return said


def test_a_crowd_on_one_socket_is_held_to_a_few_and_nobody_else_notices(
        world, door, monkeypatch):                               # noqa: F811
    assert boarddoor.MAX_OPEN <= 32
    few, crowd = 8, 600
    monkeypatch.setattr(boarddoor, "MAX_OPEN", few)     # this process has its own files to think of
    monkeypatch.setattr(boarddoor, "HEAD_S", 600.0)     # the number alone holds them, not the clock
    monkeypatch.setattr(boarddoor, "READS_PER_MIN", 10 ** 6)        # asked all the while the crowd comes

    async def main():
        async with opened(door) as folder:
            # The admin's daemon as their phone meets it, in the same loop.
            front = uvicorn.Server(uvicorn.Config(world.srv.app, host="127.0.0.1", port=0, lifespan="off",
                                                  log_config=None))
            front.capture_signals = contextlib.nullcontext
            serving = asyncio.create_task(front.serve())
            await until(lambda: front.started)
            url = f"http://127.0.0.1:{front.servers[0].sockets[0].getsockname()[1]}/health"
            mine = door.opened[ME].server.server_state.connections

            def files() -> int:
                return len(os.listdir("/dev/fd"))

            async def others_are_served():
                async with asyncio.timeout(10):
                    async with httpx.AsyncClient() as phone:
                        assert (await phone.get(url)).json()["ok"] is True
                    assert "items" in await world.call("board.snapshot", {}, ADMIN)
                    assert "items" in await boarddoor.forward(str(folder / f"{OTHER}.sock"), "board.snapshot", {})
            await others_are_served()
            before, most, held = files(), 0, 0
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c", CROWD, str(folder / f"{ME}.sock"), str(crowd),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                coming = asyncio.create_task(proc.stdout.readline())
                while not coming.done():
                    most, held = max(most, files() - before), max(held, len(mine))
                    await others_are_served()
                assert coming.result() == b"all in\n"
                await until(lambda: files() - before < 2 * few)
                assert held <= few and len(mine) == few, "what is held, of all that came"
                # The few not yet looked at, and the few being closed, come on top for a moment.
                assert most < 10 * few < crowd
                await others_are_served()
                # Their own daemon is not shut out by it: the longest silent one makes room.
                assert "items" in await boarddoor.forward(str(folder / f"{ME}.sock"), "board.snapshot", {})
                await until(lambda: len(mine) == few - 1)
            finally:
                proc.kill()
                await proc.communicate()
            await until(lambda: not mine)

            # All of them in the middle of a request: the new one is closed, and
            # they are answered.
            body = json.dumps(READ).encode()
            busy = [await asyncio.open_unix_connection(str(folder / f"{ME}.sock")) for _ in range(few)]
            for _, writer in busy:
                writer.write(head(len(body)))
            await until(lambda: len(mine) == few and not any(c.idle for c in mine))
            reader, writer = await asyncio.open_unix_connection(str(folder / f"{ME}.sock"))
            assert await hung_up(reader) == b""
            writer.close()
            for reader, writer in busy:
                writer.write(body)
                assert b'"type": "ok"' in await hung_up(reader)
                writer.close()
            front.should_exit = True
            await serving
    run(main())


# ── 9 ────────────────────────────────────────────────────────────────────────

def test_a_request_that_does_not_end_is_closed_and_costs_nothing(world, door, monkeypatch):  # noqa: F811
    assert boarddoor.HEAD_S <= 5 and boarddoor.MAX_HEAD <= 16 * 1024

    async def pour(path, start: bytes, piece: bytes) -> int:
        """Send `start`, then `piece` again and again: how much of 32 MB went in."""
        loop, sent = asyncio.get_running_loop(), 0
        with socket.socket(socket.AF_UNIX) as c:
            c.setblocking(False)
            async with asyncio.timeout(20):
                await loop.sock_connect(c, str(path))
                with contextlib.suppress(ConnectionError):
                    await loop.sock_sendall(c, start)
                    while sent < 32 << 20:
                        await loop.sock_sendall(c, piece)
                        sent += len(piece)
        return sent

    async def main():
        async with opened(door) as folder:
            path, body = folder / f"{ME}.sock", json.dumps(READ).encode()
            mine = door.opened[ME].server.server_state.connections
            # Too long. With the clock out of it, what is not taken is not kept.
            with monkeypatch.context() as m:
                m.setattr(boarddoor, "HEAD_S", 600.0)
                for start, piece in ((b"POST /", b"a" * 8192),                                  # the address
                                     (b"POST /rpc HTTP/1.1\r\nx: ", b"a" * 8192),               # one header
                                     (b"POST /rpc HTTP/1.1\r\n", b"x: " + b"a" * 94 + b"\r\n"),  # many
                                     (b"POST /rpc HTTP/1.1\r\nhost: board\r\ntransfer-encoding: chunked\r\n\r\n",
                                      b"f" * 8192)):                                            # a chunk's size
                    tracemalloc.start()
                    now, _ = tracemalloc.get_traced_memory()
                    sent = await pour(path, start, piece)
                    grew = tracemalloc.get_traced_memory()[1] - now
                    tracemalloc.stop()
                    assert sent < 1 << 20 and grew < 4 << 20, (start, sent, grew)
                    await until(lambda: not mine)
                # One that has an end, and is here whole, is measured as well.
                for size, answered in ((boarddoor.MAX_HEAD - 1024, True), (boarddoor.MAX_HEAD + 2048, False)):
                    reader, writer = await asyncio.open_unix_connection(str(path))
                    writer.write(head(len(body), b"x: " + b"a" * size + b"\r\n") + body)
                    assert (b'"type": "ok"' in await hung_up(reader)) is answered, size
                    writer.close()
            # Too slow: silent, or a byte now and then.
            monkeypatch.setattr(boarddoor, "HEAD_S", 0.5)
            for drip in (b"", b"P" * 10000):
                reader, writer = await asyncio.open_unix_connection(str(path))
                began, end = time.monotonic(), asyncio.create_task(hung_up(reader))
                for at in range(len(drip)):
                    if end.done():
                        break
                    writer.write(drip[at:at + 1])
                    await asyncio.sleep(0.02)
                assert await end == b"" and time.monotonic() - began > 0.4
                writer.close()
            # A connection is for one request: a second has no clock of its own to outwait.
            reader, writer = await asyncio.open_unix_connection(str(path))
            writer.write((head(len(body)) + body) * 2)
            said = await hung_up(reader)
            assert said.count(b"HTTP/1.1 ") == 1 and b'"type": "ok"' in said
            writer.close()
            # An answer nobody reads is not kept for them either.
            monkeypatch.setattr(boarddoor, "WHOLE_S", 1.0)

            async def much(dev, d):
                return {"pad": "x" * (4 << 20)}
            monkeypatch.setattr(world.srv, "h_board_snapshot", much)
            with socket.socket(socket.AF_UNIX) as c:
                c.connect(str(path))
                c.sendall(head(len(body)) + body)
                await until(lambda: any(w.transport.get_write_buffer_size() for w in mine))
                await until(lambda: not mine)
    run(main())


# ── 10 ───────────────────────────────────────────────────────────────────────

def test_reading_the_board_is_limited_per_person(world, door, monkeypatch):      # noqa: F811
    # A client with an item open asks for both, every four seconds (`BOARD_POLL_MS`).
    assert 4 * 2 * 15 <= boarddoor.READS_PER_MIN <= 120

    async def main():
        async with opened(door) as folder:
            product = world.board.create_project("Divan", repos=[str(world.root / "divan")])

            async def ask(name, typ, **data):
                try:
                    return await boarddoor.forward(str(folder / f"{name}.sock"), typ, data)
                except Err as no:
                    return no.code
            item = (await ask(ME, "board.item.create", project_id=product["id"], title="One"))["item"]["id"]
            rev = (await ask(ME, "board.snapshot"))["rev"]
            assert (await ask(ME, "board.item.get", item_id=item))["item"]["title"] == "One"
            for n in range(2, boarddoor.READS_PER_MIN):
                assert "rev" in await ask(ME, "board.snapshot"), n
            with monkeypatch.context() as m:
                m.setattr(world.srv, "_board_fresh", None)      # the board itself is not asked
                assert await ask(ME, "board.snapshot") == "rate_limited"
                assert await ask(ME, "board.snapshot", since=rev) == "rate_limited"
                assert await ask(ME, "board.item.get", item_id=item) == "rate_limited"
            assert "items" in await ask(OTHER, "board.snapshot"), "one person's count is not another's"
            assert (await ask(ME, "board.comment", item_id=item, text="hi"))["event"]["who"] == ME, "nor a change's"
            real = time.monotonic
            monkeypatch.setattr(boarddoor, "time", types.SimpleNamespace(monotonic=lambda: real() + 60))
            assert "items" in await ask(ME, "board.snapshot"), "a minute later"
    run(main())


# ── 11 ───────────────────────────────────────────────────────────────────────

def test_a_socket_answers_only_its_persons_own_processes(door, monkeypatch, caplog):
    """This process owns both sockets and can connect to both, as the admin's
    and root's can. Only one of them carries its own user's name."""
    monkeypatch.setattr(boarddoor, "uid_of", UID_OF)

    async def ask(path) -> bytes:
        reader, writer = await asyncio.open_unix_connection(str(path))
        body = json.dumps(READ).encode()
        writer.write(head(len(body)) + body)
        try:
            return await hung_up(reader)
        finally:
            writer.close()

    async def main():
        async with opened(door) as folder:
            mine, theirs = folder / f"{ME}.sock", folder / f"{OTHER}.sock"
            assert b'"type": "ok"' in await ask(mine)
            assert "refused" not in caplog.text
            for _ in range(2):
                assert await ask(theirs) == b""
            assert caplog.text.count(f"a process of user {os.getuid()} was refused") == 1, "said once"
            for uid in (os.getuid() + 1, 0 if os.getuid() else 1, None):    # another, root, not said
                with monkeypatch.context() as m:
                    m.setattr(boarddoor, "peer_uid", lambda sock: uid)
                    assert await ask(mine) == b"", uid
            assert b'"type": "ok"' in await ask(mine)
            assert not door.opened[OTHER].server.server_state.total_requests
    run(main())


# ── 12: the company's products on a person's daemon ─────────────────────────

def clone(path: Path, origin: str) -> None:
    """A clone as far as `boarddoor.clones` looks: a git folder and its origin."""
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin], check=True)


@pytest.fixture()
def products(world):                                                # noqa: F811
    """The admin's two products, the way this Mac's are: one repository each
    checked out in the projects folder, and Gri Koc with a second one."""
    (world.root / "navi").mkdir()
    divan = world.board.create_project("Divan", repos=[str(world.root / "divan")])
    gri = world.board.create_project("Gri Koc Navigasyon", slug="grikoc",
                                     repos=[str(world.root / "grikoc"), str(world.root / "navi")])
    return divan, gri


async def listed(ask) -> dict:
    return {p["id"]: p for p in (await ask("divan.projects"))["projects"]}


def test_a_persons_daemon_has_the_companys_products_and_files_chats_in_their_clones(
        world, door, products, persons_daemon, tmp_path):            # noqa: F811
    divan, gri = products

    async def main():
        async with opened(door) as folder:
            srv, ask = persons_daemon(folder / f"{ME}.sock")
            mine = tmp_path / "mine"
            clone(mine / "grikoc-dark", "/opt/repos/grikoc.git")
            clone(mine / "navi-login", "git@github.com:grikocnavigasyon/navi.git")
            clone(mine / "theirs", "/opt/repos/theirs.git")
            srv.cfg.allowed_roots = [str(mine)]
            await srv.sync_company()
            got = await listed(ask)
            assert {(p["slug"], p["key"], p["name"], p["company"]) for p in got.values()} == {
                ("divan", divan["key"], "Divan", True), ("grikoc", gri["key"], "Gri Koc Navigasyon", True)}
            assert set(got) == {divan["id"], gri["id"]}, "the admin's ids, and no holding place"
            assert sorted(got[gri["id"]]["repos"]) == [str(mine / "grikoc-dark"), str(mine / "navi-login")]
            assert {p["id"] for p in (await ask("divan.snapshot"))["projects"]} == set(got)
            db = srv.db
            worked = db.create_chat(cwd=str(mine))
            for _ in range(2):
                db.append_event(worked["id"], "tool.use",
                                {"tool": "Edit", "input": {"file_path": str(mine / "grikoc-dark" / "x.py")}})
            db.file_chat(worked["id"])
            assert db.get_chat(worked["id"])["project_id"] == gri["id"]
            assert db.get_chat(db.create_chat(cwd=str(mine / "theirs"))["id"])["project_id"] == ""
            # A chat filed before its clone was there is filed once it is.
            late = db.create_chat(cwd=str(mine / "grikoc-late"))
            assert db.get_chat(late["id"])["project_id"] == ""
            clone(mine / "grikoc-late", "https://github.com/yakubilik/grikoc")
            await srv.sync_company()
            assert db.get_chat(late["id"])["project"] == "Gri Koc Navigasyon"
            # Where the product is, as the admin says it: its page there names the stage.
            assert (got[gri["id"]]["stage"], got[gri["id"]]["started_at"]) == ("", None)
            world.board.update_project(gri["id"], stage="beta", started_at="2026-12-06")
            await srv.sync_company()
            said = world.board.list_projects()
            began = next(p["started_at"] for p in said if p["id"] == gri["id"])
            got = await listed(ask)
            assert (got[gri["id"]]["stage"], got[gri["id"]]["started_at"]) == ("beta", began)
            world.board.update_project(gri["id"], stage="live")
            await srv.sync_company()
            assert (await listed(ask))[gri["id"]]["stage"] == "live"
            # Off: nothing is asked, and nothing more is written.
            srv.cfg.board_home = ""
            world.board.create_project("Later", repos=[])
            await srv.sync_company()
            assert set(await listed(ask)) == {divan["id"], gri["id"]}
    run(main())


def test_only_repository_names_cross_the_socket(world, door, products):     # noqa: F811
    divan, gri = products
    world.board.update_project(gri["id"], repos=[str(world.root / "grikoc"), str(world.root / "navi"),
                                                 str(world.root / "grikoc" / "api")])

    async def main():
        async with opened(door) as folder:
            answer = await rpc(folder / f"{ME}.sock", {"type": "board.snapshot", "data": {}})
        said = json.dumps(answer)
        assert str(world.root) not in said and str(world.tmp) not in said
        repos = {p["slug"]: p["repos"] for p in answer["projects"]}
        assert repos == {"divan": ["divan"], "grikoc": ["grikoc", "navi"], "unfiled": []}
    run(main())


def test_a_products_stage_and_start_day_are_checked_as_they_come():
    base = {"id": "p-" + "a" * 12, "name": "Shop", "slug": "shop"}
    said = [{**base, "stage": "launched", "started_at": "2026-12-06"},
            {**base, "stage": "beta", "started_at": True},
            {**base, "stage": "live", "started_at": 1796504400},
            {**base, "started_at": float("nan")},
            {**base, "started_at": 10**400, "sort": float("inf")},
            {**base, "started_at": 1e300, "sort": 1e30},
            base]
    got = boarddoor.products({"projects": said})
    assert [(p["stage"], p["started_at"]) for p in got] == [
        ("", None), ("beta", None), ("live", 1796504400.0), ("", None), ("", None), ("", None), ("", None)]
    assert [p["sort"] for p in got[4:6]] == [0, 0], "SQLite could store neither"


def test_the_companys_products_are_read_only_on_a_persons_daemon(
        world, door, products, persons_daemon, tmp_path):            # noqa: F811
    divan, gri = products

    async def main():
        async with opened(door) as folder:
            srv, ask = persons_daemon(folder / f"{ME}.sock")
            srv.cfg.allowed_roots = [str(tmp_path)]
            await srv.sync_company()
            for change in ({"name": "Mine"}, {"repos": [str(tmp_path)]}, {"archived": True}):
                assert await ask("divan.project.update", {"project": gri["id"], **change}) == {
                    "error": "company_project"}
            assert await ask("divan.project.create", {"name": "Gri Koc", "slug": "grikoc"}) == {
                "error": "bad_project"}
            assert world.board.get_project(gri["id"])["name"] == "Gri Koc Navigasyon"
            assert (await listed(ask))[gri["id"]]["name"] == "Gri Koc Navigasyon"
    run(main())


def test_a_product_of_the_persons_own_keeps_its_slug_and_key(
        world, door, products, persons_daemon, tmp_path):            # noqa: F811
    divan, gri = products

    async def main():
        async with opened(door) as folder:
            srv, ask = persons_daemon(folder / f"{ME}.sock")
            srv.cfg.allowed_roots = [str(tmp_path)]
            own = srv.db.divan.create_project("My grikoc", slug="grikoc")
            mine = srv.db.divan.create_project("Diving log")
            await srv.sync_company()
            got = await listed(ask)
            assert set(got) == {own["id"], mine["id"], divan["id"]}
            assert (got[own["id"]]["name"], got[own["id"]]["company"]) == ("My grikoc", False)
            # Only the key taken: the company's product still comes, without one.
            assert (got[mine["id"]]["key"], got[divan["id"]]["key"]) == ("DIV", "")
            assert got[divan["id"]]["company"]
    run(main())


def test_the_last_seen_products_stay_while_the_socket_is_down(
        world, door, products, persons_daemon, tmp_path, caplog):   # noqa: F811
    divan, gri = products

    async def main():
        path = Path(door.srv.cfg.board_door) / f"{ME}.sock"
        srv, ask = persons_daemon(path)
        srv.cfg.allowed_roots = [str(tmp_path)]
        await srv.sync_company()
        assert not await listed(ask), "never answered: nothing to show"
        async with opened(door):
            await srv.sync_company()
        caplog.clear()
        await srv.sync_company()
        await srv.sync_company()
        assert set(await listed(ask)) == {divan["id"], gri["id"]}
        assert caplog.text.count("the company's products: the company board") == 1, "once an outage"
        world.board.update_project(gri["id"], name="Navi")
        world.board.update_project(divan["id"], archived=True)
        async with opened(door):
            await srv.sync_company()
        got = await listed(ask)
        assert set(got) == {gri["id"]} and got[gri["id"]]["name"] == "Navi"
        # Archived, not deleted: a chat filed under it keeps its name.
        assert srv.db.divan.get_project(divan["id"])["archived"]
    run(main())


def test_board_admins_can_answer_and_keep_non_board_rpcs_closed(world, door, monkeypatch, tmp_path):  # noqa: F811
    async def main():
        world.board.create_project("Divan", repos=[str(world.root / "divan")])
        world.ticket(1, "Merge it", str(world.root / "divan"), "blocked",
                     escalation="Shall I merge it by hand?")
        door.srv.cfg.board_admins = [ME]
        async with opened(door) as folder:
            admin_sock = folder / f"{ME}.sock"
            other_sock = folder / f"{OTHER}.sock"
            snap = await rpc(admin_sock, {"type": "board.snapshot", "data": {}})
            assert snap["you"] == {"key": ME, "name": ME.capitalize(), "admin": True}
            item = snap["items"][0]
            # Someone not in board_admins is still refused.
            other_snap = await rpc(other_sock, {"type": "board.snapshot", "data": {}})
            assert other_snap["you"]["admin"] is False
            assert await rpc(other_sock, {"type": "board.answer",
                                          "data": {"item_id": item["id"], "text": "No"}}) == {"error": "not_allowed"}
            # Non-board RPCs stay refused even for a board admin.
            for typ in ("chat.send", "ustabasi.list", "divan.snapshot", "divan.project.update"):
                assert await rpc(admin_sock, {"type": typ, "data": {}}) == {"error": "not_allowed"}, typ
            # The board admin's answer reaches the queue under their own name.
            got = await rpc(admin_sock, {"type": "board.answer",
                                         "data": {"item_id": item["id"], "text": "Yes, merge it"}})
            assert got["event"]["kind"] == "answer" and got["event"]["who"] == ME
            assert world.notes(1) == ["Yes, merge it"]
            # Changing board_admins in config.toml persists on save and is re-read.
            monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
            monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
            monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
            config.CONFIG_PATH.write_text(f'board_admins = ["{ME}", "  {OTHER.upper()}  "]\n')
            os.utime(config.CONFIG_PATH, (1, 1))
            door.srv.cfg.save()
            again = Config.load()
            assert again.board_admins == sorted([ME, OTHER])
    run(main())


# ── 13: a product for admins only ────────────────────────────────────────────

def test_a_product_for_admins_only_is_not_on_the_socket_of_anybody_else(
        world, door, products):                                       # noqa: F811
    divan, gri = products
    secret = world.board.create_card(divan["id"], title="Secret plan", created_by="mira")
    world.board.update_project(divan["id"], admins_only=True)
    snapshot = {"type": "board.snapshot", "data": {}}

    async def main():
        door.srv.cfg.board_admins = [ME]
        async with opened(door) as folder:
            admin, other = folder / f"{ME}.sock", folder / f"{OTHER}.sock"
            mine, theirs = await rpc(admin, snapshot), await rpc(other, snapshot)
            assert {p["slug"] for p in mine["projects"]} == {"divan", "grikoc", "unfiled"}
            assert {p["slug"] for p in theirs["projects"]} == {"grikoc", "unfiled"}
            assert "Secret plan" not in json.dumps(theirs) and "Secret plan" in json.dumps(mine)
            ask = lambda sock, typ, data: rpc(sock, {"type": typ, "data": data})      # noqa: E731
            made_up = "0123456789ab"
            for typ, hidden, missing in (
                    ("board.item.get", {"item_id": secret["id"]}, {"item_id": made_up}),
                    ("board.comment", {"item_id": secret["id"], "text": "hm"}, {"item_id": made_up, "text": "hm"}),
                    ("board.item.create", {"project_id": divan["id"], "title": "x"},
                     {"project_id": made_up, "title": "x"})):
                got = await ask(other, typ, hidden)
                assert "error" in got and got == await ask(other, typ, missing), typ
                assert "error" not in await ask(admin, typ, hidden), typ
            # Said by the admin, a person's own door has no way to change it.
            assert await ask(other, "divan.project.update", {"project": "divan", "admins_only": False}) == {
                "error": "not_allowed"}
            assert world.board.get_project(divan["id"])["admins_only"]
    run(main())


def test_a_product_that_leaves_the_snapshot_leaves_a_persons_daemon_and_comes_back(
        world, door, products, persons_daemon, tmp_path):             # noqa: F811
    divan, gri = products

    async def main():
        async with opened(door) as folder:
            srv, ask = persons_daemon(folder / f"{ME}.sock")
            mine = tmp_path / "mine"
            clone(mine / "divan-dark", "/opt/repos/divan.git")
            clone(mine / "grikoc-dark", "/opt/repos/grikoc.git")
            srv.cfg.allowed_roots = [str(mine)]
            db = srv.db
            await srv.sync_company()
            assert set(await listed(ask)) == {divan["id"], gri["id"]}
            guessed = db.create_chat(cwd=str(mine / "divan-dark"))["id"]
            filed = db.create_chat(cwd=str(mine))["id"]
            db.set_project(filed, divan["id"])
            assert db.get_chat(guessed)["project_id"] == db.get_chat(filed)["project_id"] == divan["id"]
            assert db.get_chat(filed)["project"] == "Divan"

            # The admin sets it. This person is no admin, so the next look
            # at the board leaves it out.
            world.board.update_project(divan["id"], admins_only=True)
            await srv.sync_company()
            assert set(await listed(ask)) == {gri["id"]}, "the project list"
            assert {p["id"] for p in (await ask("divan.snapshot"))["projects"]} == {gri["id"]}, "home"
            assert db.divan.get_project(divan["id"])["archived"]
            assert db.divan.get_project(divan["id"])["repos"] == [], "no clone is its folder any more"
            # Chat filing: a chat only its folder filed, old or new, is filed
            # under nothing. One a person filed keeps the product's id and
            # not its name.
            fresh = db.create_chat(cwd=str(mine / "divan-dark"))["id"]
            assert db.get_chat(fresh)["project_id"] == db.get_chat(guessed)["project_id"] == ""
            assert db.get_chat(filed)["project_id"] == divan["id"] and not db.get_chat(filed)["project"]
            assert (await ask("divan.project.update", {"project": divan["id"], "name": "Mine"})) == {
                "error": "company_project"}
            # Still there for Gri Koc's own filing.
            assert db.get_chat(db.create_chat(cwd=str(mine / "grikoc-dark"))["id"])["project"] == "Gri Koc Navigasyon"

            # Said the other way, it is all back as it was.
            world.board.update_project(divan["id"], admins_only=False)
            await srv.sync_company()
            assert set(await listed(ask)) == {divan["id"], gri["id"]}
            assert db.divan.get_project(divan["id"])["repos"] == [str(mine / "divan-dark")]
            assert db.get_chat(filed)["project"] == "Divan"
            assert db.get_chat(guessed)["project_id"] == db.get_chat(fresh)["project_id"] == divan["id"]
    run(main())


def test_a_person_who_is_a_board_admin_keeps_the_product_on_their_daemon(
        world, door, products, persons_daemon, tmp_path):             # noqa: F811
    divan, gri = products
    world.board.update_project(divan["id"], admins_only=True)

    async def main():
        door.srv.cfg.board_admins = [ME]
        async with opened(door) as folder:
            srv, ask = persons_daemon(folder / f"{ME}.sock")
            srv.cfg.allowed_roots = [str(tmp_path)]
            await srv.sync_company()
            assert set(await listed(ask)) == {divan["id"], gri["id"]}
            # …until they are taken out of the list, and the next look says so.
            door.srv.cfg.board_admins = []
            world.board.touch()
            await srv.sync_company()
            assert set(await listed(ask)) == {gri["id"]}
    run(main())
