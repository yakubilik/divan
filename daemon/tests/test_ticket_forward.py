"""Handing a ticket to a paired computer that is home, plugged in and free.

Three parts: `host.status` says whether the computer is on AC (`pmset`), a
daemon files a ticket it is handed (`ustabasi.add`), and `divan ticket forward`
hands one over only when every condition holds, saying `local: <reason>` and
exiting 3 otherwise, having sent nothing.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import socket
import sqlite3
import subprocess

import pytest

import divan.__main__ as cli
from divan import fleet, link_peer
from divan import server as servermod
from divan.errors import Err
from board_world import run, world  # noqa: F401

AC = """Now drawing from 'AC Power'
 -InternalBattery-0 (id=36307043)\t79%; AC attached; not charging present: true
"""
BATTERY = """Now drawing from 'Battery Power'
 -InternalBattery-0 (id=36307043)\t42%; discharging; 3:10 remaining present: true
"""
TOKEN = "peer-credential-" + "x" * 8
PEER = "Worker Mac"


# ── host.status.power ─────────────────────────────────────────────────────

def test_pmset_on_ac_and_on_battery():
    assert servermod.parse_pmset(AC) == {"ac": True, "percent": 79}
    assert servermod.parse_pmset(BATTERY) == {"ac": False, "percent": 42}
    # A desktop Mac: no battery, so no percent.
    assert servermod.parse_pmset("Now drawing from 'AC Power'\n") == {"ac": True, "percent": None}
    assert servermod.parse_pmset("") is None


def test_host_status_carries_power(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(servermod.sys, "platform", "darwin")
    world.srv._versions = {}            # no CLI asked its version: not what this is about
    real = subprocess.run
    for text, want in ((AC, {"ac": True, "percent": 79}), (BATTERY, {"ac": False, "percent": 42})):
        def fake(cmd, *a, _t=text, **k):
            if cmd[:3] == ["pmset", "-g", "batt"]:
                return subprocess.CompletedProcess(cmd, 0, _t, "")
            return real(cmd, *a, **k)
        monkeypatch.setattr(servermod.subprocess, "run", fake)
        assert world.srv.host_info()["power"] == want


# ── ustabasi.add ──────────────────────────────────────────────────────────

def _spec(repo: str, **card) -> dict:
    return {"title": "Harmless smoke", "repo": repo,
            "card": {"goal": "g", "done_criteria": ["it is done"], **card}}


def _rows(db) -> list:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT id, title, repo FROM tickets").fetchall()


def test_ustabasi_add_files_a_ticket_and_answers_its_id(world):  # noqa: F811
    repo = str(world.root / "divan")
    got = run(world.srv.h_ustabasi_add(None, _spec(repo)))
    assert got == {"id": 1}
    assert _rows(world.queue_db) == [(1, "Harmless smoke", repo)]


def test_ustabasi_add_refuses_a_ticket_without_done_criteria(world):  # noqa: F811
    for card in ({"done_criteria": []}, {"done_criteria": None}):
        spec = _spec(str(world.root / "divan"), **card)
        with pytest.raises(Err) as exc:
            run(world.srv.h_ustabasi_add(None, spec))
        assert exc.value.code == "bad_card"
    with pytest.raises(Err):
        run(world.srv.h_ustabasi_add(None, {"title": "x", "repo": "/r"}))
    assert _rows(world.queue_db) == []


# ── divan ticket forward ──────────────────────────────────────────────────

def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class FakePeer:
    """The paired computer: what its socket answers, and what it was sent."""

    def __init__(self, power=None, projects=None, tickets=(), slots=2, reachable=True):
        self.power = {"ac": True, "percent": 80} if power is None else power
        self.projects = projects
        self.tickets = list(tickets)
        self.slots = slots
        self.reachable = reachable
        self.sent: list[dict] = []
        self.dials = 0
        self._out: list[str] = []
        self.closed = False

    async def dial(self, host, port, token, once=False):
        self.dials += 1
        assert token == TOKEN and once
        if not self.reachable:
            raise fleet.PeerError("peer_unreachable", f"{host}:{port} did not answer")
        first = {"event": "host.status", "data": {"name": PEER, "power": self.power}}
        return self, json.dumps(first)

    async def send(self, raw):
        req = json.loads(raw)
        self.sent.append(req)
        data = {"host.projects": {"projects": self.projects},
                "ustabasi.list": {"available": True, "tickets": self.tickets,
                                  "queue": {"slots": self.slots}},
                "ustabasi.add": {"id": 77}}[req["type"]]
        # An event in between, as a live daemon sends them.
        self._out += [json.dumps({"event": "chats.changed", "data": {}}),
                      json.dumps({"id": req["id"], "type": "ok", "data": data})]

    async def recv(self):
        return self._out.pop(0)

    async def close(self):
        self.closed = True

    @property
    def types(self):
        return [r["type"] for r in self.sent]


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """This computer: a config, a pairing with the peer, a banshee checkout
    level with its origin, and the peer's door listening on loopback."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "projects" / "banshee"
    repo.parent.mkdir()
    _git(tmp_path, "clone", "-q", str(origin), str(repo))
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "one")
    _git(repo, "push", "-q", "origin", "HEAD:main")
    _git(repo, "branch", "-q", "-u", "origin/main")

    door = socket.create_server(("127.0.0.1", 0))
    closed = socket.create_server(("127.0.0.1", 0))
    dead = f"127.0.0.1:{closed.getsockname()[1]}"
    closed.close()

    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cli, "CONFIG_PATH", tmp_path / "config.toml")
    peers = {"peers": {"3ef49cd597de": {
        "name": PEER, "host": "127.0.0.1", "port": 8821, "token": TOKEN,
        "link": {"fp": "a" * 64, "addrs": [f"127.0.0.1:{door.getsockname()[1]}"]}}}}
    (tmp_path / "peers.json").write_text(json.dumps(peers))

    @contextlib.asynccontextmanager
    async def reach(host, port, token, link, pem=None):
        yield "127.0.0.1", 9

    monkeypatch.setattr(link_peer, "reach", reach)
    peer = FakePeer(projects=[{"name": "banshee", "path": "/srv/projects/banshee", "is_git": True},
                              {"name": "other", "path": "/srv/projects/other", "is_git": True}])
    monkeypatch.setattr(fleet, "dial", peer.dial)

    class Home:
        pass
    h = Home()
    h.tmp, h.repo, h.peer, h.dead = tmp_path, repo, peer, dead
    h.config = lambda text: (tmp_path / "config.toml").write_text(text)
    h.spec = tmp_path / "ticket.json"
    h.spec.write_text(json.dumps(_spec(str(repo))))
    h.config(f'[executor]\npeer = "{PEER}"\nkeep_local = ["divan"]\n')
    yield h
    door.close()


def forward(h, capsys) -> tuple[int, str]:
    try:
        cli.cmd_ticket(argparse.Namespace(what="forward", json=str(h.spec)))
        code = 0
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr().out
    assert TOKEN not in out
    return code, out.strip()


def refused(h, capsys, why: str) -> str:
    code, out = forward(h, capsys)
    assert code == 3, out
    assert out.startswith("local: ") and "\n" not in out, out
    assert why in out, out
    assert "ustabasi.add" not in h.peer.types
    return out


def test_forwards_when_every_condition_holds(home, capsys):
    code, out = forward(home, capsys)
    assert (code, out) == (0, f"forwarded {PEER} #77")
    assert home.peer.types == ["host.projects", "ustabasi.list", "ustabasi.add"]
    sent = home.peer.sent[-1]["data"]
    assert sent["repo"] == "/srv/projects/banshee"
    assert sent["base_branch"] == "origin/main"
    assert sent["card"]["done_criteria"] == ["it is done"] and sent["title"] == "Harmless smoke"
    assert home.peer.closed


def test_no_executor_peer(home, capsys):
    home.config('keep_local = ["divan"]\n')
    refused(home, capsys, "no [executor] peer")
    (home.tmp / "config.toml").unlink()
    refused(home, capsys, "no [executor] peer")
    assert home.peer.dials == 0


def test_repo_in_keep_local(home, capsys):
    home.config(f'[executor]\npeer = "{PEER}"\nkeep_local = ["banshee"]\n')
    refused(home, capsys, "banshee is in keep_local")
    assert home.peer.dials == 0


def test_repo_missing_on_the_peer(home, capsys):
    home.peer.projects = [{"name": "banshee", "path": "/x/banshee", "is_git": False},
                          {"name": "other", "path": "/x/other", "is_git": True}]
    refused(home, capsys, "has no checkout of banshee")


def test_local_commits_ahead_of_origin(home, capsys):
    _git(home.repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "two")
    refused(home, capsys, "not on origin")
    assert home.peer.dials == 0


def test_no_origin_remote(home, capsys):
    _git(home.repo, "remote", "remove", "origin")
    refused(home, capsys, "git remote failed")
    assert home.peer.dials == 0


def test_lan_address_unreachable(home, capsys):
    peers = json.loads((home.tmp / "peers.json").read_text())
    peers["peers"]["3ef49cd597de"]["link"]["addrs"] = [home.dead]
    (home.tmp / "peers.json").write_text(json.dumps(peers))
    refused(home, capsys, "not on this network")
    assert home.peer.dials == 0


def test_peer_on_battery(home, capsys):
    home.peer.power = {"ac": False, "percent": 42}
    refused(home, capsys, "on battery")
    assert home.peer.sent == []


def test_peer_queue_full(home, capsys):
    home.peer.tickets = [{"id": 1, "status": "running"}, {"id": 2, "status": "running"},
                         {"id": 3, "status": "queued"}]
    refused(home, capsys, "queue is full (2 running)")
    # With no slots known, one running ticket is enough to be full.
    home.peer.slots, home.peer.tickets = None, [{"id": 1, "status": "running"}]
    refused(home, capsys, "queue is full (1 running)")


def test_peer_unreachable(home, capsys):
    home.peer.reachable = False
    refused(home, capsys, "unreachable")
    assert home.peer.sent == []


def test_a_save_keeps_the_executor_table(monkeypatch, tmp_path):
    from divan import config
    from divan.config import Config
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    cfg = Config.load()                             # a daemon running from before the edit
    config.CONFIG_PATH.write_text(config.CONFIG_PATH.read_text()
                                  + f'\n[executor]\npeer = "{PEER}"\nkeep_local = ["divan"]\n')
    cfg.save()
    assert Config.load().executor == {"peer": PEER, "keep_local": ["divan"]}


def test_home_check_without_netcat(home, capsys, monkeypatch):
    """Where there is no Apple netcat (Linux, Windows) the connect is the
    interpreter's own, with the same answer."""
    monkeypatch.setattr(cli, "NC", "/nonexistent/nc")
    assert forward(home, capsys) == (0, f"forwarded {PEER} #77")
    assert run(cli._home([home.dead])) is False


@pytest.mark.parametrize("answer", ["lost", "slow_cli"])
def test_a_ticket_sent_whose_answer_is_lost_is_not_filed_here_as_well(home, capsys, monkeypatch, answer):
    from websockets.exceptions import ConnectionClosedError
    send = home.peer.send

    async def add_then(raw):
        await send(raw)
        if json.loads(raw)["type"] == "ustabasi.add":
            home.peer._out.pop()                      # the answer to the add never comes back
            if answer == "slow_cli":
                home.peer._out.append(json.dumps({"id": "3", "type": "error", "data": {
                    "code": "ustabasi_refused", "message": "ustabasi did not answer"}}))
    home.peer.send = add_then

    async def recv():
        if not home.peer._out:
            raise ConnectionClosedError(None, None)
        return home.peer._out.pop(0)
    home.peer.recv = recv
    code, out = forward(home, capsys)
    assert code == 4 and out.startswith("unknown: "), out
    assert home.peer.types[-1] == "ustabasi.add"
