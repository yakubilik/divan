"""Runtime boundaries with dummy files, fake peers and owned fake processes."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import sqlite3
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException, UploadFile

from divan import fleet, processes, residents, screen, server, tools, transcribe, ustabasi, workers
from divan.db import DB
from divan.providers import claude
from divan.talk import engine as engine_mod, models
from test_talk_policy import GOOD, do, heard, make_call, read_back


def test_push_reads_like_a_chat_app(monkeypatch):
    """Owner's call, 22 Dec 2026: the banner names the chat and starts its
    reply."""
    send = AsyncMock()
    monkeypatch.setattr(server, "send_push", send)
    phone = SimpleNamespace(lang="en", id="phone", push_token="dummy", push_done=True, push_approval=True)
    srv = SimpleNamespace(_phones=lambda: [phone], cfg=SimpleNamespace(host_name="computer"))
    chat = {"id": "chat", "title": "Deploy  plan", "last_preview": "It is live.\nTwo services restarted.",
            "preview": "git push origin main"}
    async def run():
        for kind in ("done", "approval", "queue"):
            await server.Server.notify(srv, kind, chat)
        await server.Server.notify(srv, "done", {**chat, "last_preview": "x" * 500})
        await server.Server.notify(srv, "done", {"id": "bare"})
    asyncio.run(run())
    sent = [(c.args[1], c.args[2], c.args[3]["kind"]) for c in send.call_args_list]
    assert sent[:3] == [
        ("Deploy plan", "It is live. Two services restarted.", "done"),
        ("Deploy plan", "Approval pending: git push origin main", "approval"),
        ("Deploy plan", "It is live. Two services restarted.", "done"),
    ]
    assert len(sent[3][1]) == server.PUSH_BODY_MAX and sent[3][1].endswith("…")
    assert sent[4][:2] == ("Divan", "Task finished")
    assert len(sent) == 5


@pytest.mark.parametrize("port,ws,http", [(8790, "ws://[::1]:8790/ws", "http://[::1]:8790"),
                                         (443, "wss://[::1]/ws", "https://[::1]")])
def test_ipv6_peer_urls(port, ws, http):
    assert fleet._host_ok("::1")
    peer = SimpleNamespace(host="::1", port=port)
    assert fleet.upstream_url(peer) == ws
    assert fleet.http_base(peer) == http


def test_body_limit_is_checked_during_streaming():
    seen = []
    async def stream():
        for chunk in (b"abc", b"def", b"unused"):
            seen.append(chunk)
            yield chunk
    async def run():
        got = []
        with pytest.raises(HTTPException) as exc:
            async for chunk in server._body_chunks(SimpleNamespace(stream=stream), 5):
                got.append(chunk)
        assert exc.value.status_code == 413 and got == [b"abc"]
    asyncio.run(run())
    assert seen == [b"abc", b"def"]


def test_upload_streams_off_loop_and_removes_partial_files(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(server, "UPLOAD_MAX", 100)
    monkeypatch.setattr(server, "UPLOAD_CHUNK", 16)
    loop_thread = threading.get_ident()
    class File(io.BytesIO):
        def read(self, size=-1):
            assert threading.get_ident() != loop_thread
            assert 0 < size <= 64
            return super().read(size)
    srv = SimpleNamespace(_device=lambda *args: None)
    async def run():
        for n in (80, 120):
            upload = UploadFile(file=File(b"a" * n), filename="note.txt")
            try:
                if n == 80:
                    result = await server.Server.upload(srv, upload, "chat", "dummy", None)
                    assert Path(result["path"]).read_bytes() == b"a" * n
                else:
                    with pytest.raises(HTTPException) as exc:
                        await server.Server.upload(srv, upload, "chat", "dummy", None)
                    assert exc.value.status_code == 413
            finally:
                upload.file.close()
    asyncio.run(run())
    assert len(list((tmp_path / "chat").iterdir())) == 1


def test_upload_keeps_names_and_sniffed_types_without_overwriting(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "UPLOAD_DIR", tmp_path)
    srv = SimpleNamespace(_device=lambda *args: None)
    bodies = [b"first document", b"second document", b"\x00\x00\x00\x18ftypisom" + b"dummy video"]
    async def run():
        files = [UploadFile(file=io.BytesIO(body), filename="notes%20draft.txt") for body in bodies]
        try:
            results = await asyncio.gather(*(
                server.Server.upload(srv, file, "chat", "dummy", None) for file in files))
        finally:
            for file in files:
                file.file.close()
        assert len({result["path"] for result in results}) == 3
        for result, body, ext, kind in zip(results, bodies, (".txt", ".txt", ".mp4"), ("file", "file", "video")):
            assert result["name"].endswith(f"-notes-draft{ext}")
            assert result["kind"] == kind and result["size"] == len(body)
            assert Path(result["path"]).read_bytes() == body
    asyncio.run(run())


def test_worker_cancellation_keeps_its_slot_until_work_exits(monkeypatch):
    monkeypatch.setattr(workers, "LIMIT", 1)
    entered, finish = threading.Event(), threading.Event()
    second = []
    def work():
        entered.set()
        assert finish.wait(3)
    async def run():
        first = asyncio.create_task(workers.run(work))
        try:
            for _ in range(100):
                if entered.is_set():
                    break
                await asyncio.sleep(.005)
            assert entered.is_set()
            first.cancel()
            next_job = asyncio.create_task(workers.run(lambda: second.append(True)))
            await asyncio.sleep(.02)
            assert not first.done() and not second
        finally:
            finish.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        await next_job
        assert second == [True]
    asyncio.run(run())


@pytest.mark.parametrize("fault", ["converter", "parser"])
def test_failed_decode_removes_unique_wav(tmp_path, monkeypatch, fault):
    source = tmp_path / "voice.bin"
    source.write_bytes(b"dummy")
    outputs = []
    monkeypatch.setattr(transcribe.shutil, "which", lambda _: "dummy-converter")
    def convert(args, **kwargs):
        target = Path(args[-1])
        outputs.append(target)
        target.write_bytes(b"not a wave file")
        if fault == "converter":
            raise subprocess.CalledProcessError(1, args)
    monkeypatch.setattr(transcribe.subprocess, "run", convert)
    for _ in range(2):
        with pytest.raises((subprocess.CalledProcessError, EOFError, transcribe.wave.Error)):
            transcribe._decode(source)
    assert outputs[0] != outputs[1]
    assert all(not path.exists() and not path.parent.exists() for path in outputs)
    assert source.read_bytes() == b"dummy"


def test_all_outbox_lanes_share_the_limit(monkeypatch):
    monkeypatch.setattr(server, "OUTBOX_MAX", 3)
    q = server.Outbox()
    dropped = []
    srv = SimpleNamespace(outbox={"socket": q}, _mark_dropped=lambda *a: None,
                          _drop=lambda ws: dropped.append(ws))
    for urgent in (False, True, True, True):
        server.Server._enqueue(srv, "socket", "dummy", urgent=urgent)
    assert q.qsize() == 3 and dropped == ["socket"]


def test_claude_idle_housekeeping_does_not_accumulate_and_active_output_waits():
    async def run():
        provider = claude.ClaudeProvider(claude.ProviderConfig(cwd="/dummy", model=None, effort=None, perm_mode="ask", session_id=None), AsyncMock(), AsyncMock())
        provider._track_task = AsyncMock()
        provider.on_idle_output = AsyncMock()
        done = asyncio.Event()
        class Client:
            async def receive_messages(self):
                for _ in range(300):
                    yield claude.SystemMessage(subtype="status", data={})
                done.set()
                await asyncio.Event().wait()
        task = asyncio.create_task(provider._read_stream(Client()))
        await done.wait()
        assert provider._inbox.qsize() == 0
        assert provider._track_task.await_count == 300
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        provider._turn_active = True
        task = asyncio.create_task(provider._read_stream(Client()))
        await asyncio.sleep(0)
        assert provider._inbox.qsize() == provider._inbox.maxsize == 256
        assert not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_local_refusal_keeps_no_per_address_history():
    srv = SimpleNamespace(cfg=SimpleNamespace(find_device_by_token=lambda token: None),
                          refusal=lambda *args: "unknown")
    for peer in ("127.0.0.1", "::1"):
        assert server.Server._admit(srv, "dummy", None, peer) == (None, "unknown")
    assert not hasattr(srv, "failed_auth")


def test_routine_manual_limit_and_retry_without_restart(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    now = [1000.0]
    db.residents.put_resident("agent", home_chat_id="home", proactivity="normal")
    host = residents.Host()
    host.start = AsyncMock(return_value="run")
    host.wait = AsyncMock(side_effect=lambda *a: asyncio.sleep(10))
    host.changed = Mock()
    host.deliver = AsyncMock(side_effect=[RuntimeError("try later"), None])
    sched = residents.Scheduler(db.residents, host, clock=lambda: now[0], settles=False)
    async def run():
        routines = [sched.add("agent", f"Routine {i}", "Dummy task", "every 10m") for i in range(4)]
        ids = [sched.run_now(r["id"]) for r in routines[:3]]
        with pytest.raises(residents.ResidentError) as exc:
            sched.run_now(routines[3]["id"])
        assert exc.value.code == "busy" and len(db.residents.running()) == 3
        await sched.close()
        sched.tasks.clear()
        for rid in ids:
            db.residents.set_run(rid, status="quiet")
        rid = ids[0]
        db.residents.set_run(rid, status="reported", ended_at=now[0])
        await sched._deliver(db.residents.resident("agent"), routines[0], rid, "Dummy report", "reported")
        row = db.residents.run(rid)
        assert row["delivered"] == 2 and row["delivery_at"] > now[0]
        sched.tick()
        assert host.deliver.await_count == 1
        now[0] = row["delivery_at"]
        sched.tick()
        sched.tick()
        await asyncio.gather(*sched.tasks.values())
        assert host.deliver.await_count == 2 and db.residents.run(rid)["delivered"] == 1
        sched.tick()
        assert host.deliver.await_count == 2
        await sched.close()
    try:
        asyncio.run(run())
    finally:
        db._c.close()


def test_routine_event_retry_reuses_persisted_sequence(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    try:
        chat = db.create_chat(title="Dummy")
        data = {"text": "Dummy report", "origin": {"kind": "routine", "run_id": 12}}
        first = db.append_event(chat["id"], "message.assistant", data)
        second = db.append_event(chat["id"], "message.assistant", data)
        assert first["seq"] == second["seq"] and len(db.events(chat["id"])) == 1
    finally:
        db._c.close()


@pytest.mark.parametrize("path", ["disconnect", "disable", "revoke", "expiry", "shutdown"])
def test_screen_owned_buttons_are_released_with_control_off(monkeypatch, path):
    events = []
    monkeypatch.setattr(screen, "_do", lambda action, display: events.append(action["kind"]))
    monkeypatch.setattr(screen, "_pick", lambda display: None)
    monkeypatch.setattr(screen, "_input_lock", asyncio.Lock())
    async def run():
        srv = object.__new__(server.Server)
        owner = object()
        dev = SimpleNamespace(id="phone", name="Dummy")
        srv.cfg = SimpleNamespace(remote_control=True, save=Mock())
        srv.clients, srv.outbox, srv.writers, srv._dispatches = {owner: dev}, {}, {}, set()
        srv.terms = SimpleNamespace(detach=Mock())
        srv.broadcast, srv.host_info = AsyncMock(), lambda: {}
        srv.host_info_async = AsyncMock(return_value={})
        await screen.act({"kind": "down", "x": .5, "y": .5}, owner=owner)
        assert events == ["down"]
        srv.cfg.remote_control = False
        if path == "disable":
            await srv.h_screen_enable(dev, {"enabled": False})
        elif path == "disconnect":
            srv._drop(owner)
            await asyncio.gather(*screen._releases)
        elif path == "revoke":
            srv.peer_socks, srv.conns = {}, {}
            class Socket:
                async def close(self, **kw):
                    pass
            socket = Socket()
            # Use the same connection owner as the down event.
            await screen.release_inputs(owner)
            events.clear()
            await screen.act({"kind": "down"}, owner=socket)
            srv.clients = {socket: dev}
            await srv._shut_revoked(socket, dev)
            await asyncio.gather(*screen._releases)
        elif path == "expiry":
            for key, (who, action, display, _) in list(screen._held_inputs.items()):
                screen._held_inputs[key] = (who, action, display, 0)
            await screen.release_inputs(expired=True)
        else:
            await screen.close_inputs()
        assert events == ["down", "up"] and not screen._held_inputs
        assert screen._input_timer is None
    asyncio.run(run())


def test_yes_must_start_after_readback_for_the_same_proposal(tmp_path):
    async def run():
        call, srv, _ = make_call(tmp_path)
        await call._line(do("stop", "c1"))
        proposal = call.pending.id
        utt = await read_back(call, played=False)
        await call._event({"ev": "speech", "on": True, "speech_t": 900, "proposal": proposal})
        await call.from_phone_message({"t": "played", "utt": utt, "t_ms": 1000})
        await call._event(heard("Yes.", proposal=proposal, speech_t=900))
        await call._event({"ev": "flush", "utt": utt})
        assert srv.stopped == []
        await call._event(heard("Yes.", proposal="previous-proposal", speech_t=2000))
        assert srv.stopped == []
        await call._event(heard("Yes.", proposal=proposal, speech_t=2000))
        assert srv.stopped == ["chat1"]
    asyncio.run(run())


def test_words_begun_before_a_proposal_are_still_answered(tmp_path):
    """Speech that began before the read-back was staged carries another (or no)
    proposal. It can never confirm, but it must not vanish: the caller would
    wait on silence."""
    async def run():
        call, srv, _ = make_call(tmp_path)
        await call._line(do("stop", "c1"))
        await read_back(call)
        await call._event(heard("How is the build going?", {**GOOD, "words": 5}, proposal=None))
        await asyncio.sleep(0.01)
        assert srv.stopped == [] and call.pending is None
        assert call.talker.asked[-1].endswith("SAID: How is the build going?")
        # A yes begun before this proposal is asked about again, never run.
        await call._line(do("stop", "c1"))
        await read_back(call)
        await call._event(heard("Yes.", proposal=None))
        assert srv.stopped == [] and call.pending is not None
        await call._event(heard("Yes.", proposal=call.pending.id))
        assert srv.stopped == ["chat1"]
    asyncio.run(run())


def test_a_no_begun_before_a_proposal_still_cancels_it(tmp_path):
    async def run():
        call, srv, _ = make_call(tmp_path)
        await call._line(do("stop", "c1"))
        await read_back(call)
        assert call.pending is not None
        await call._event(heard("No.", proposal=None))
        assert srv.stopped == [] and call.pending is None
    asyncio.run(run())


@pytest.mark.parametrize("caller", ["tools", "queue"])
@pytest.mark.parametrize("ending", ["cancel", "timeout"])
def test_helper_callers_reap_owned_processes(tmp_path, monkeypatch, caller, ending):
    async def run():
        entered, stopped = asyncio.Event(), asyncio.Event()
        class Process:
            pid = 123456789
            returncode = None
            stderr = None
            async def read(self, size):
                await stopped.wait()
                return b""
            async def communicate(self, *args):
                entered.set()
                await asyncio.Event().wait()
            async def wait(self):
                await stopped.wait()
                return self.returncode
            async def readline(self):
                entered.set()
                await asyncio.Event().wait()
        proc = Process()
        proc.stdout = proc
        spawn = AsyncMock(return_value=proc)
        monkeypatch.setattr(processes.asyncio, "create_subprocess_exec", spawn)
        signals = []
        def stop_group(pid, sig):
            assert pid == proc.pid
            signals.append(sig)
            proc.returncode = -15
            stopped.set()
        monkeypatch.setattr(processes.os, "killpg", stop_group)
        monkeypatch.setattr(tools, "find_cli", lambda _: "dummy-cli")
        monkeypatch.setattr(tools.shutil, "which", lambda _: "dummy-npm")
        monkeypatch.setattr(tools, "INSTALL_TIMEOUT", .02 if ending == "timeout" else 10)
        monkeypatch.setattr(ustabasi, "CLI_TIMEOUT", .02 if ending == "timeout" else 10)
        cli = tmp_path / "dummy-cli"
        cli.touch()
        monkeypatch.setattr(ustabasi, "CLI", cli)
        coro = (tools.install("claude", AsyncMock()) if caller == "tools" else ustabasi._cli("status"))
        task = asyncio.create_task(coro)
        await entered.wait()
        if ending == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises((ValueError, tools.Err)):
                await task
        assert stopped.is_set() and signals == [processes.signal.SIGTERM, processes.signal.SIGKILL]
        assert spawn.call_args.kwargs["start_new_session"] is True
    asyncio.run(run())


def test_socket_requests_are_bounded_and_ping_still_answers(monkeypatch):
    monkeypatch.setattr(server, "REQUESTS_MAX", 2)
    async def run():
        dev = SimpleNamespace(id="phone", name="Dummy", last_seen=0)
        seen, active = [], set()
        class Socket:
            headers, query_params = {}, {}
            client = SimpleNamespace(host="127.0.0.1")
            def __init__(self):
                self.requests = iter([{"id": i, "type": "wait"} for i in range(4)] + [{"id": 5, "type": "ping"}])
            async def accept(self):
                pass
            async def receive_text(self):
                await asyncio.sleep(0)
                try:
                    return json.dumps(next(self.requests))
                except StopIteration:
                    raise server.WebSocketDisconnect(1000)
        socket = Socket()
        srv = object.__new__(server.Server)
        srv.clients, srv.conns, srv.outbox, srv.writers, srv._dispatches = {}, {}, {}, {}, set()
        srv.cfg = SimpleNamespace(record=Mock())
        srv.terms = SimpleNamespace(detach=Mock())
        srv._auth = lambda ws: (dev, "")
        srv._still_paired, srv.host_info = lambda did: True, lambda: {}
        srv.host_info_async = AsyncMock(return_value={})
        srv.send_to = AsyncMock(side_effect=lambda ws, payload, **kw: seen.append(payload))
        async def writer(*args):
            await asyncio.Event().wait()
        srv._writer = writer
        ping = srv.h_ping
        async def tracked_ping(dev, data, ws):
            assert asyncio.current_task() in srv._dispatches
            assert len(srv._dispatches) == server.REQUESTS_MAX + 1
            return await ping(dev, data, ws)
        srv.h_ping = tracked_ping
        async def handler(dev, data):
            task = asyncio.current_task()
            active.add(task)
            try:
                await asyncio.Event().wait()
            finally:
                active.remove(task)
        srv.h_wait = handler
        await srv.ws_endpoint(socket)
        await asyncio.gather(*srv._dispatches, return_exceptions=True)
        assert len([r for r in seen if r.get("data", {}).get("code") == "busy"]) == 2
        assert any(r.get("id") == 5 and r["type"] == "ok" for r in seen)
        assert not active and not srv._dispatches
    asyncio.run(run())


def test_peer_body_is_streamed_and_closed_on_limit(monkeypatch):
    import httpx
    sent = []
    client = SimpleNamespace(aclose=AsyncMock())
    client.build_request = lambda *a, **kw: kw
    async def send(request, **kw):
        async for part in request["content"]:
            sent.append(part)
    client.send = send
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client)
    async def stream():
        yield b"abc"
        yield b"def"
    request = SimpleNamespace(headers={}, query_params=SimpleNamespace(get=lambda *a: "", multi_items=lambda: []),
                              stream=stream, method="POST")
    srv = SimpleNamespace(PEER_HTTP={"dictate"}, _device=lambda *a: None,
                          _peer_for=lambda *a: SimpleNamespace(host="peer", port=8790, link=False, token="dummy"),
                          MAX_DICTATION_BYTES=5)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.Server.peer_http(srv, request, "peer", "dictate"))
    assert exc.value.status_code == 413 and sent == [b"abc"]
    client.aclose.assert_awaited_once()


def test_routine_recovery_delivery_has_a_fixed_concurrency_limit(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    now = [1000.0]
    host = residents.Host()
    host.changed = Mock()
    sched = residents.Scheduler(db.residents, host, clock=lambda: now[0], settles=False)
    async def run():
        gate = asyncio.Event()
        calls = []
        async def deliver(res, routine, run, text, status):
            calls.append(run["id"])
            await gate.wait()
        host.deliver = deliver
        routine = sched.add("agent", "Dummy", "Dummy", "every 10m")
        for i in range(8):
            rid = db.residents.claim(routine, i)
            db.residents.set_run(rid, status="reported", delivered=2, result="Dummy report")
        await sched.recover()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        sched.tick()
        assert len(calls) == residents.MAX_PARALLEL and len(sched.tasks) == residents.MAX_PARALLEL
        gate.set()
        await asyncio.gather(*sched.tasks.values())
        for _ in range(3):
            sched.tick()
            await asyncio.gather(*sched.tasks.values())
        assert len(calls) == len(set(calls)) == 8
        await sched.close()
    try:
        asyncio.run(run())
    finally:
        db._c.close()


def test_queue_retry_returns_the_same_durable_ticket(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "ustabasi"))
    from ustabasi import db as queue_db
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(queue_db.SCHEMA)
        queue_db._migrate(conn)
        args = {"title": "Dummy", "repo": "/dummy", "card": {"goal": "Dummy"}, "idempotency_key": "plane:dummy:1"}
        first = queue_db.add_ticket(conn, **args)
        conn.commit()
        assert queue_db.add_ticket(conn, **args) == first
        assert conn.execute("SELECT count(*) FROM tickets").fetchone()[0] == 1
        assert queue_db.add_ticket(conn, **{**args, "idempotency_key": "plane:dummy:2"}) != first
    finally:
        conn.close()


def test_engine_keeps_speech_onset_and_proposal_before_vad_delay(monkeypatch):
    import numpy as np
    class Vad:
        WINDOW = 512
        def reset(self):
            pass
        def prob(self, pcm):
            return 1.0
    monkeypatch.setattr(models, "Vad", Vad)
    async def run():
        engine = engine_mod.Engine(0)
        line = engine_mod.Line(engine, lambda data: None, {"call": "dummy", "codec": "pcm16"})
        line.op({"op": "mode", "mode": "confirm", "proposal": "first"})
        frames = (np.ones(512) * 1000).astype("<i2").tobytes()
        line.feed(1000, frames)
        onset = line.speech_t
        line.op({"op": "mode", "mode": "confirm", "proposal": "second"})
        for i in range(1, engine_mod.BARGE_WINDOWS + 1):
            line.feed(1000 + i * 32, frames)
        assert line.speech_t == onset and line.speech_proposal == "first"
        line.close()
    asyncio.run(run())


def test_idle_account_updates_are_observed_without_opening_a_turn():
    async def run():
        emit = AsyncMock()
        p = claude.ClaudeProvider(claude.ProviderConfig(cwd="/dummy", model=None, effort=None,
                                                       perm_mode="ask", session_id=None), emit, AsyncMock())
        p._limits = lambda info: info
        update = object.__new__(claude.RateLimitEvent)
        update.rate_limit_info = {"dummy": True}
        done = asyncio.Event()
        class Client:
            async def receive_messages(self):
                yield claude.SystemMessage(subtype="init", data={"session_id": "dummy-session"})
                yield update
                done.set()
                await asyncio.Event().wait()
        task = asyncio.create_task(p._read_stream(Client()))
        try:
            await asyncio.wait_for(done.wait(), 1)
            assert p._session_id == "dummy-session" and p._inbox.empty()
            emit.assert_awaited_once_with("limits", {"dummy": True}, False)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_audio_attachment_preparation_does_not_hold_another_chat(tmp_path, monkeypatch):
    from divan import attachments
    from divan.config import Config
    from divan.session import ChatSession
    started, finish = threading.Event(), threading.Event()
    monkeypatch.setattr(attachments, "extract", lambda *a: [{"kind": "audio", "path": "/dummy.wav"}])
    def shape(found):
        started.set()
        assert finish.wait(3)
        return found
    monkeypatch.setattr(attachments, "with_peaks", shape)
    db = DB(tmp_path / "db.sqlite")
    sessions = [ChatSession(db.create_chat(title=f"Dummy {i}"), db, Config(), AsyncMock(), AsyncMock()) for i in range(2)]
    async def run():
        task = asyncio.create_task(sessions[0].emit("message.assistant", {"text": "Dummy audio"}, True))
        try:
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(.005)
            assert started.is_set()
            event = await asyncio.wait_for(sessions[1].emit("text.delta", {"text": "Still streaming"}, False), .5)
            assert event["data"]["text"] == "Still streaming"
        finally:
            finish.set()
            await task
    try:
        asyncio.run(run())
    finally:
        db._c.close()


def test_helper_escalates_to_kill_and_waits_for_exit(monkeypatch):
    async def run():
        exited = asyncio.Event()
        class Process:
            pid = 123456789
            returncode = None
            stdout = stderr = None
            async def wait(self):
                await exited.wait()
                return self.returncode
        proc = Process()
        sent = []
        def signal_group(pid, sig):
            assert pid == proc.pid
            sent.append(sig)
            if sig == processes.signal.SIGKILL:
                proc.returncode = -9
                exited.set()
        monkeypatch.setattr(processes.os, "killpg", signal_group)
        monkeypatch.setattr(processes, "GRACE_S", .01)
        await processes.stop(proc)
        assert sent == [processes.signal.SIGTERM, processes.signal.SIGKILL] and proc.returncode == -9
    asyncio.run(run())


def test_cancelled_upload_waits_for_writer_then_removes_its_file(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "UPLOAD_DIR", tmp_path)
    started, release = threading.Event(), threading.Event()
    class File(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                started.set()
                assert release.wait(3)
            return super().read(size)
    upload = UploadFile(file=File(b"a" * 80), filename="note.txt")
    srv = SimpleNamespace(_device=lambda *args: None)
    async def run():
        task = asyncio.create_task(server.Server.upload(srv, upload, "chat", "dummy", None))
        try:
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(.005)
            assert started.is_set()
            task.cancel()
            await asyncio.sleep(.01)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not list((tmp_path / "chat").iterdir())
    try:
        asyncio.run(run())
    finally:
        upload.file.close()


def test_voice_work_does_not_occupy_chat_workers(tmp_path, monkeypatch):
    (tmp_path / "voice").write_bytes(b"dummy recording")
    finish = threading.Event()
    entered = threading.Event()

    def slow(*args):
        entered.set()
        assert finish.wait(5)

    monkeypatch.setattr(transcribe, "available", lambda: True)
    monkeypatch.setattr(transcribe, "_backend", lambda: "mlx")
    monkeypatch.setattr(transcribe, "_transcribe_sync", slow)
    monkeypatch.setattr(transcribe, "pcm", slow)

    async def run():
        jobs = [asyncio.create_task(transcribe.transcribe(tmp_path / "voice"))
                for _ in range(workers.LIMIT)]
        jobs.append(asyncio.create_task(transcribe.dictate(b"audio")))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            # Let all of the other requests finish their probes and queue up.
            await asyncio.sleep(.05)
            assert await asyncio.wait_for(workers.run(lambda: True), timeout=.5)
        finally:
            finish.set()
            results = await asyncio.gather(*jobs, return_exceptions=True)
        # Dictation may be told the slots are full; nothing else may fail.
        assert all(r is None or isinstance(r, transcribe.Busy) for r in results)
    asyncio.run(run())


def test_a_routine_report_pushes_only_when_its_run_says_so(monkeypatch):
    """Owner's call, 22 Dec 2026: the routine decides; `[PUSH]` alone on the
    first line is the run's word for it, and never reaches the chat."""
    from divan import residents as residentsmod
    assert residentsmod.pushed("[PUSH]\nThe price fell to 40.") == ("The price fell to 40.", True)
    assert residentsmod.pushed("The price is 50.") == ("The price is 50.", False)
    assert residentsmod.pushed("It said [PUSH] once.") == ("It said [PUSH] once.", False)
    assert "[PUSH]" in residentsmod.run_prompt(
        {"title": "Prices", "schedule": "daily 08:00", "kind": "check", "prompt": "x"}, "normal")
    said = []

    async def say_at_home(home, text, segment, origin, note, failed=False, push=False):
        said.append((text, push))
    srv = SimpleNamespace(resident_home=AsyncMock(return_value="home"), after_turn=AsyncMock(),
                          say_at_home=say_at_home, db=SimpleNamespace(residents=SimpleNamespace(
                              resident=lambda _a: None)))
    host = server.ResidentHost.__new__(server.ResidentHost)
    host.s = srv
    routine = {"id": 1, "title": "Prices"}
    async def run():
        await host.deliver({"agent_id": "a"}, routine, {"id": 7}, "[PUSH]\nThe price fell to 40.", "reported")
        await host.deliver({"agent_id": "a"}, routine, {"id": 8}, "The price is 50.", "reported")
        await host.deliver({"agent_id": "a"}, routine, {"id": 9}, "It failed 3 times.", "failed")
    asyncio.run(run())
    assert said == [("The price fell to 40.", True), ("The price is 50.", False), ("It failed 3 times.", True)]
