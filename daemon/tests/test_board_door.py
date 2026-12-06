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
import types
from pathlib import Path

import httpx
import pytest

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
mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="macOS ACLs")


@pytest.fixture()
def people(monkeypatch):
    """Who is in the group; a test changes the list to change the group."""
    names = [ME, OTHER]
    monkeypatch.setattr(boarddoor, "members", lambda group: sorted(names))
    if sys.platform != "darwin":
        monkeypatch.setattr(boarddoor, "grant", lambda path, name: None)
    return names


@pytest.fixture()
def door(world, people):                                         # noqa: F811
    """The admin's door, not open yet, in a folder short enough for a socket."""
    top = Path(tempfile.mkdtemp(prefix="dv", dir="/tmp")).resolve()
    cfg = world.srv.cfg
    cfg.refresh_tunnel()            # the file is read; what is set here now stays
    cfg.people, cfg.board_door = {"yakup": []}, str(top / "board")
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
        cfg.demo, cfg.board_home = True, str(home)
        srv = Server(cfg)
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
            liar = {"key": "yakup", "name": "Yakup", "admin": True, "created_by": "yakup", "who": "yakup",
                    "actor": ADMIN, "you": ADMIN}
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
            assert not srv.db.divan.company()[1]
            # `divan-person board` writes the file under a running daemon: it is
            # followed, and a save keeps it.
            monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
            config.CONFIG_PATH.write_text('board_home = "/a/b.sock"\n')
            assert srv._board_home() == "/a/b.sock"
            config.CONFIG_PATH.write_text('board_home = "/a/c.sock"\nboard_door = "/a"\nboard_group = "team"\n')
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
