"""A held CLI that dies never leaves its chat stuck (`held.py`).

6 Dec 2026, on the Air: a chat sat "running" for 21 hours. Its holder was alive,
its CLI was dead, and the state file still said in_turn true, exit null. Every
one of 16 daemon restarts took the CLI back mid-turn, because `live_keys` asked
only whether the holder and its socket were there; the holder answered the
handshake from its cache and then waited on an exit nothing would record. It
ignored SIGTERM. Only a SIGKILL freed it, after which the daemon saw the CLI
killed mid-turn, picked the turn up again and recovered.

So: a holder keeping a dead CLI it never saw exit is not live and is stopped;
a holder notices its CLI's exit from the process when its output does not end
it, and tells the attached relay, so the turn ends as a kill without a restart;
and SIGTERM ends a holder whatever it was waiting on.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from divan import held
from divan.config import Config
from divan.db import DB
from divan.session import REVIVE_PROMPT, ChatSession, SessionManager

from test_held_takeback_fails import config_kept  # noqa: F401  (a fixture)
from test_restart_holds_sends import server

pytestmark = pytest.mark.skipif(not held.enabled(), reason="held CLIs are unix-only")

DAEMON = Path(__file__).resolve().parents[1]
FAKE = Path(__file__).with_name("fake_claude.py")

# A CLI that waits on its stdin and says nothing: something to kill.
QUIET_CLI = [sys.executable, "-c", "import sys; sys.stdin.read()"]

# The holder the Air had: its reader gone (4 Dec 2026, a full disk), no watcher
# on the process, and a stop that waits on an exit nothing will ever record.
# Run as `-c` with `divan.held` named in it, as `reap` checks a holder's
# command line before it signals it.
GONE_READER = """
import sys
import divan.held as held

async def reader_gone(self):
    held.note(self.key, "test: the reader is gone")

async def no_watcher(self):
    pass

held.Holder.read_cli = reader_gone
held.Holder.watch_cli = no_watcher
"""
OLD_STOP = """
async def old_stop(self, why=""):
    self._stopping = True
    await self.done.wait()

held.Holder.stop = old_stop
"""
# Hands the CLI's lines over until its turn has begun, then is gone: the
# handshake and the start of the answer reach the daemon, nothing after.
READER_DIES_MID_TURN = """
import sys
import divan.held as held

async def reader_dies_mid_turn(self):
    while True:
        raw = await self.proc.stdout.readline()
        if not raw:
            return
        line = raw.decode(errors="replace").rstrip("\\n")
        o = held._obj(line)
        keep = self._classify_out(self._end(), o) if o is not None else True
        self.lines.append(line if keep else None)
        await self._pump_out()
        if '"content_block_delta"' in line:
            held.note(self.key, "test: the reader is gone")
            return

held.Holder.read_cli = reader_dies_mid_turn
"""
RUN = "\nsys.exit(held.main(sys.argv[1:]))\n"


@pytest.fixture()
def hdir(monkeypatch):
    # Short: a unix socket path may be at most 104 bytes on macOS.
    d = Path(tempfile.mkdtemp(prefix="dvd-", dir="/tmp"))
    monkeypatch.setenv(held.ENV_DIR, str(d))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def env_for(hdir: Path) -> dict:
    # This tree's `divan`, not whatever the venv has installed.
    path = os.pathsep.join(p for p in (str(DAEMON), os.environ.get("PYTHONPATH", "")) if p)
    return {**os.environ, held.ENV_DIR: str(hdir), "PYTHONPATH": path}


class Started:
    """A holder process of the test's own, reaped as soon as it exits so that
    its pid stops being alive the moment it is gone."""

    def __init__(self, key: str, code: str | None, cli: list[str], hdir: Path, fp: str = "fp",
                 cwd: str | None = None):
        head = [sys.executable, "-c", code + RUN] if code else [sys.executable, "-m", "divan.held"]
        with open(hdir / f"{key}.test.log", "ab") as err:
            self.p = subprocess.Popen([*head, "hold", key, "claude", fp, "--", *cli],
                                      env=env_for(hdir), cwd=cwd or str(hdir), start_new_session=True,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        self.ended = threading.Event()
        threading.Thread(target=self._reap, daemon=True).start()

    def _reap(self):
        self.p.wait()
        self.ended.set()

    def gone_within(self, seconds: float) -> bool:
        return self.ended.wait(seconds)

    def kill(self):
        if not self.ended.is_set():
            try:
                os.killpg(self.p.pid, signal.SIGKILL)
            except OSError:
                pass
            self.ended.wait(5)


def until(pred, timeout: float = 15) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def serving(key: str) -> dict | None:
    st = held.read_state(key)
    return st if st and st.get("cli_pid") and held.sock_path(key).exists() else None


def kill_cli(key: str) -> int:
    cli = held.read_state(key)["cli_pid"]
    os.kill(cli, signal.SIGKILL)
    assert until(lambda: not held._alive(cli), 10)
    return cli


def events(hdir: Path) -> str:
    p = hdir / "events.log"
    return p.read_text() if p.exists() else ""


# ── a holder keeping a dead CLI is not live ────────────────────────────────

def test_a_holder_keeping_a_dead_cli_is_not_live_and_is_stopped(hdir):
    h = Started("dead-cli-1", GONE_READER + OLD_STOP, QUIET_CLI, hdir)
    try:
        assert until(lambda: serving("dead-cli-1"))
        kill_cli("dead-cli-1")
        time.sleep(0.5)
        # What the Air's state file said: the holder alive, its CLI dead, in a
        # turn it never saw end.
        st = held.read_state("dead-cli-1")
        assert held._alive(st["pid"]) and st["exit"] is None and held.cli_lost(st)
        assert not h.ended.is_set()

        assert "dead-cli-1" not in held.live_keys()

        assert h.gone_within(1)                           # stopped, not left behind
        assert not held.state_path("dead-cli-1").exists()
        assert not held.sock_path("dead-cli-1").exists()
        log = events(hdir)
        assert "keeps a dead CLI" in log and f"holder {st['pid']} stopped" in log
    finally:
        h.kill()


def test_a_holder_whose_cli_exited_is_still_live_for_its_tail(hdir):
    """A CLI that exited and was seen to: the holder keeps what it said last
    for the daemon to collect, as it always has."""
    h = Started("exited-cli-1", None, QUIET_CLI, hdir)
    try:
        assert until(lambda: serving("exited-cli-1"))
        kill_cli("exited-cli-1")
        # Asked at once, while the exit may not be written down yet: a holder
        # that is only a moment late is waited for, not stopped.
        assert "exited-cli-1" in held.live_keys()
        assert held.read_state("exited-cli-1")["exit"] == -signal.SIGKILL
        assert not h.ended.is_set()
    finally:
        asyncio.run(held.stop("exited-cli-1"))
        h.kill()


# ── …nor taken back ────────────────────────────────────────────────────────

def test_a_returning_daemon_resumes_the_turn_instead_of_taking_back_a_dead_cli(
        hdir, monkeypatch, config_kept):  # noqa: F811
    """The 16 restarts of 6 Dec 2026, once more: the chat was in a turn when the
    daemon stopped, and the holder is still there with its CLI dead. The
    returning daemon does not take it back: it stops the holder and resumes
    the turn from the transcript, as for a CLI that died in the restart."""
    async def go():
        srv, cwd = server()
        cid = (await srv.h_chat_create(None, {"cwd": cwd, "title": "dead cli"}))["id"]
        srv.db.append_event(cid, "message.user", {"text": "ship it", "attachments": []})
        h = Started(cid, GONE_READER + OLD_STOP, QUIET_CLI, hdir)
        try:
            assert await asyncio.to_thread(until, lambda: serving(cid))
            await asyncio.to_thread(kill_cli, cid)
            srv.db.held_at_start = [cid]                  # in its turn, held, at the start
            took_back: list = []

            async def attach(state):
                took_back.append(state)
                return True
            monkeypatch.setattr(srv.sessions.get(cid), "attach", attach)
            plans = await srv.attach_held()
            assert took_back == []
            assert plans == [{"chat_id": cid, "messages": [
                ("ship it", [], srv.db.deliveries(cid, ("pending",))[0]["seq"])]}]
            assert await asyncio.to_thread(h.gone_within, 1)
        finally:
            h.kill()
    asyncio.run(go())


@pytest.mark.parametrize("fresh", [True, False])
def test_a_relay_does_not_attach_to_a_holder_keeping_a_dead_cli(hdir, monkeypatch, fresh):
    """A daemon's relay reaching such a holder stops it. Asked for a CLI that
    runs, it gets a new one; taking a turn back, it fails, since no new CLI is
    in that turn, and the daemon resumes it instead."""
    monkeypatch.setenv("PYTHONPATH", env_for(hdir)["PYTHONPATH"])
    key = f"relay-{fresh}"
    h = Started(key, GONE_READER + OLD_STOP, QUIET_CLI, hdir)

    async def go():
        assert await asyncio.to_thread(until, lambda: serving(key))
        old_cli = await asyncio.to_thread(kill_cli, key)
        if not fresh:
            with pytest.raises(RuntimeError):
                await held._attach(key, "claude", "fp", QUIET_CLI, fresh=False)
            return
        r, w = await held._attach(key, "claude", "fp", QUIET_CLI, fresh=True)
        try:
            st = held.read_state(key)
            assert st["pid"] != h.p.pid and held._alive(st["cli_pid"]) and st["cli_pid"] != old_cli
        finally:
            w.close()
            await held.stop(key)
    try:
        asyncio.run(go())
        assert h.gone_within(1)
        assert "keeps a dead CLI" in events(hdir)
    finally:
        h.kill()


# ── SIGTERM ends a holder whose CLI is gone ────────────────────────────────

@pytest.mark.parametrize("which", ["exited", "reader-gone"])
def test_sigterm_ends_a_holder_whose_cli_is_gone(hdir, which):
    """`exited`: the CLI's exit was recorded and the holder waits for a daemon
    to collect its tail. `reader-gone`: nothing recorded it — the reader died
    and nothing watches the process, the Air's holder."""
    key = f"term-{which}"
    h = Started(key, GONE_READER if which == "reader-gone" else None, QUIET_CLI, hdir)
    try:
        assert until(lambda: serving(key))
        kill_cli(key)
        if which == "exited":
            assert until(lambda: (held.read_state(key) or {}).get("exit") is not None)
        else:
            time.sleep(0.5)
            assert held.read_state(key)["exit"] is None
        os.kill(h.p.pid, signal.SIGTERM)
        assert h.gone_within(6), "the holder stayed after SIGTERM"
        assert not held.sock_path(key).exists() and not held.state_path(key).exists()
    finally:
        h.kill()


# ── the holder notices its CLI's exit without its reader ───────────────────

class Writer:
    def __init__(self):
        self.frames: list[dict] = []

    def write(self, b: bytes):
        for ln in b.decode().splitlines():
            self.frames.append(json.loads(ln))

    async def drain(self):
        pass

    def close(self):
        pass


# Says one line, then leaves behind a child that keeps its stdout open — a
# background job, say — so the CLI's output does not end when the CLI does.
LEAVES_A_CHILD = """
import json, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print(json.dumps({"type": "stream_event", "child": child.pid,
                  "event": {"type": "content_block_start"}}), flush=True)
sys.stdin.read()
"""


@pytest.mark.parametrize("how", ["reader-gone", "output-held-open"])
def test_the_holder_sees_its_cli_exit_without_the_end_of_its_output(hdir, how):
    async def go():
        h = held.Holder(f"watch-{how}", "claude", "fp", [])
        code = "import sys; sys.stdin.read()" if how == "reader-gone" else LEAVES_A_CHILD
        h.proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", code, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        w = Writer()
        h.writer = w
        child = None
        if how == "reader-gone":
            h._reader = asyncio.create_task(asyncio.sleep(0))   # it ran, and it is gone
        else:
            h._reader = asyncio.create_task(h.read_cli())
            for _ in range(100):
                if w.frames:
                    break
                await asyncio.sleep(0.05)
            child = json.loads(w.frames[0]["l"])["child"]
        watcher = asyncio.create_task(h.watch_cli())
        try:
            await asyncio.sleep(0.2)
            h.proc.kill()
            began = time.monotonic()
            await asyncio.wait_for(h.done.wait(), held.EXIT_DRAIN_S + 3)
            assert time.monotonic() - began < held.EXIT_DRAIN_S + 2
            assert h.exit_code == -signal.SIGKILL
            assert w.frames[-1] == {"x": -signal.SIGKILL}          # the relay is told
            assert held.read_state(h.key)["exit"] == -signal.SIGKILL
            assert h._reader.done()
            await asyncio.wait_for(watcher, 1)
        finally:
            if child:
                try:
                    os.kill(child, signal.SIGKILL)
                except OSError:
                    pass
            for t in (h._reader, watcher):
                t.cancel()
    asyncio.run(go())
    assert "its output did not end" in events(hdir)


# ── …and the turn attached to it ends as a kill and is picked up again ─────

@pytest.fixture()
def host(hdir, monkeypatch):
    """A daemon's chat sessions with the real Claude provider, relay and
    holder, driving the scripted CLI. No LLM is asked for a title, recap or
    review."""
    FAKE.chmod(FAKE.stat().st_mode | stat.S_IXUSR)
    logf = hdir / "cli.jsonl"
    monkeypatch.setenv("DIVAN_CLAUDE_CLI", str(FAKE))
    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    monkeypatch.setenv("FAKE_LOG", str(logf))
    monkeypatch.setenv("PYTHONPATH", env_for(hdir)["PYTHONPATH"])
    for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(ChatSession, "_recap_now", Mock())
    monkeypatch.setattr(ChatSession, "_rename_if_due", Mock())
    monkeypatch.setattr(ChatSession, "_review_if_due", Mock())
    monkeypatch.setattr(ChatSession, "_build_recap", lambda *a, **k: None)
    db = DB(hdir / "db.sqlite")
    cfg = Config()
    cfg.demo = False
    yield SessionManager(db, cfg, AsyncMock(), AsyncMock()), db, logf
    db._c.close()


def asked(logf: Path) -> list[str]:
    out = []
    for line in logf.read_text().splitlines():
        o = json.loads(line)["obj"]
        if o.get("type") == "user":
            c = (o.get("message") or {}).get("content")
            out.append(c if isinstance(c, str) else json.dumps(c))
    return out


def test_a_cli_dying_under_a_reader_that_is_gone_ends_the_turn_and_it_is_picked_up(host, hdir, caplog):
    sessions, db, logf = host
    caplog.set_level(logging.INFO)
    cwd = os.path.realpath(tempfile.mkdtemp(prefix="dvd-cwd-"))
    cid = db.create_chat(cwd=cwd, title="dies", perm_mode="bypass")["id"]
    # This chat's holder is already there — one whose reader goes once the turn
    # has begun — and the daemon's relay attaches to it as to any other.
    fp = held.fingerprint(str(FAKE), [], cwd, {})
    old = Started(cid, READER_DIES_MID_TURN, [str(FAKE)], hdir, fp=fp, cwd=cwd)

    async def go():
        assert await asyncio.to_thread(until, lambda: serving(cid))
        first_cli = held.read_state(cid)["cli_pid"]
        sess = sessions.get(cid)
        assert not await sess.send("SLOW please", None, client_id="m-1")   # not queued: it runs
        try:
            # The turn is under way, and nothing past its first words will come.
            assert await asyncio.to_thread(until, lambda: "the reader is gone" in events(hdir), 30)
            assert db.get_chat(cid)["status"] == "running"
            os.kill(first_cli, signal.SIGKILL)
            # No restart: the same sessions, the same process. The turn ends as
            # a kill and is picked up again on a fresh CLI.
            await asyncio.wait_for(sess.running, 60)
            assert db.get_chat(cid)["status"] == "idle"
            assert old.gone_within(15)                    # the old holder was stopped
            ends = [e["event"] for e in db.tail_events(cid, ("turn.done", "turn.error"), limit=10)]
            assert ends == ["turn.done"], ends
            said = [e["data"].get("text", "") for e in               # newest first
                    db.tail_events(cid, ("message.assistant",), limit=10)]
            assert said and said[0].strip() == "w0 w1 w2 w3"
            questions = asked(logf)
            assert len(questions) == 2 and "SLOW" in questions[0]
            assert REVIVE_PROMPT in questions[1]
            assert any("killed mid-turn; picking the turn up again" in r.getMessage()
                       for r in caplog.records)
            assert held.read_state(cid)["cli_pid"] != first_cli
        finally:
            if sess.provider is not None:
                await sess.provider.close()
            await held.stop(cid)
    try:
        asyncio.run(go())
        assert "its output did not end" in events(hdir)
    finally:
        old.kill()
