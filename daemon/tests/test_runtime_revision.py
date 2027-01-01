"""Review follow-up checks: in-memory ASGI, fake engines and fake Windows jobs."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import processes, server, windows_job
from divan.config import Config
from divan.talk import enginelink, wire


@pytest.fixture
def upload_server(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(server, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(server, "UPLOAD_MAX", 64)
    monkeypatch.setattr(server, "UPLOAD_OVERHEAD", 256)
    monkeypatch.setattr(server, "UPLOAD_SLOTS", 1)
    monkeypatch.setattr(server.Server, "_load_accounts", lambda self: None)
    srv = server.Server(Config())
    srv._device = Mock()
    yield srv
    srv.db._c.close()


def multipart(data):
    return (b'--dummy\r\nContent-Disposition: form-data; name="file"; filename="note.txt"\r\n'
            b'Content-Type: text/plain\r\n\r\n' + data + b'\r\n--dummy--\r\n')


async def upload(srv, chunks, length=None, pause=None, query=b"", path="/upload"):
    messages = []
    consumed = []
    headers = [(b"content-type", b"multipart/form-data; boundary=dummy")]
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    parts = iter(chunks)
    async def receive():
        if consumed and pause:
            started, resume = pause
            started.set()
            await resume.wait()
        try:
            chunk = next(parts)
        except StopIteration:
            return {"type": "http.request", "body": b"", "more_body": False}
        consumed.append(chunk)
        return {"type": "http.request", "body": chunk, "more_body": True}
    await srv.app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                   "method": "POST", "path": path, "raw_path": path.encode(),
                   "query_string": query, "scheme": "http", "headers": headers,
                   "client": ("127.0.0.1", 1234), "server": ("dummy", 80)},
                  receive, AsyncMock(side_effect=messages.append))
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, body, consumed


def test_recording_receipt_needs_only_the_saved_file(upload_server, monkeypatch):
    hear = AsyncMock(return_value={"text": "spoken words"})
    shape = Mock(return_value=[12, 45])
    monkeypatch.setattr(server, "transcribe", hear)
    monkeypatch.setattr(server, "peaks", shape)
    part = multipart(b"recording").replace(b"note.txt", b"voice.m4a")
    status, body, _ = asyncio.run(upload(upload_server, [part], query=b"voice=1"))
    receipt = json.loads(body)
    assert status == 200 and receipt["kind"] == "audio" and receipt["transcribing"]
    assert server.Path(receipt["path"]).read_bytes() == b"recording"
    hear.assert_not_awaited()
    shape.assert_not_called()
    _, body, _ = asyncio.run(upload(upload_server, [part]))
    assert json.loads(body)["transcript"] == "spoken words"
    assert json.loads(body)["peaks"] == [12, 45]


def test_a_voice_note_from_outside_the_app_opens_one_chat(upload_server, monkeypatch):
    srv = upload_server
    srv._device.return_value = SimpleNamespace(id="d1", name="Dummy phone", push_token="dummy", app=True)
    srv._start_voice = Mock()
    asked = []

    async def create(dev, d, ws=None):
        asked.append(d)
        if "model" in d:
            raise server.Err("unknown_model", "no such model")
        return srv.db.create_chat(cwd="/tmp", title="New chat", agent_id=d.get("agent_id"))
    monkeypatch.setattr(srv, "h_chat_create", create)
    part = multipart(b"recording").replace(b"note.txt", b"voice.m4a")
    def post(query, part=part):
        status, body, _ = asyncio.run(upload(srv, [part], query=query, path="/voice-note"))
        return status, json.loads(body)

    status, first = post(b"voice=1&id=dummy-note-1&model=gone")
    chat = srv.db.get_chat(first["chat_id"])
    assert status == 200 and chat["agent_id"] == srv.NOTICE_AGENT
    assert [("model" in d) for d in asked] == [True, False]
    sent = srv.db.delivery(chat["id"], "dummy-note-1")
    assert sent["via"] == "shortcut" and sent["phone"] and sent["attachments"][0]["use_transcript"]
    kept = server.Path(sent["attachments"][0]["path"])
    assert kept.parent.name == chat["id"] and kept.read_bytes() == b"recording"
    srv._start_voice.assert_called_once()
    # The answer was lost and the phone sends the recording again.
    assert post(b"voice=1&id=dummy-note-1") == (200, first)
    assert len(srv.db.list_chats(True)) == 1

    # Refused: nothing is left behind, and the phone still has it.
    monkeypatch.setattr(srv, "h_chat_send", AsyncMock(side_effect=server.Err("busy", "busy")))
    assert post(b"voice=1&id=dummy-note-2")[0] == 409
    assert post(b"voice=1&id=dummy-note-3", multipart(b"words"))[0] == 422
    assert len(srv.db.list_chats(True)) == 1
    assert [p for p in server.UPLOAD_DIR.rglob("*") if p.is_file()] == [kept]


@pytest.mark.parametrize("length", [None, 1, 1000])
def test_asgi_multipart_limit_before_spooling(upload_server, monkeypatch, length):
    import starlette.formparsers as forms
    spools = []
    original = forms.SpooledTemporaryFile
    def spool(*args, **kwargs):
        f = original(*args, **kwargs)
        spools.append(f)
        return f
    monkeypatch.setattr(forms, "SpooledTemporaryFile", spool)
    data = multipart(b"a" * 220)
    status, _, consumed = asyncio.run(upload(upload_server, [data[:140], data[140:], b"unused"], length))
    assert status == 413
    assert consumed == ([] if length == 1000 else [data[:140], data[140:]])
    assert all(f.closed for f in spools)
    assert not list(server.UPLOAD_DIR.glob("**/*"))


def test_asgi_multipart_legitimate_file_and_per_file_limit(upload_server):
    async def run():
        data = multipart(b"dummy")
        status, body, _ = await upload(upload_server, [data[:120], data[120:]], len(data))
        assert status == 200
        result = json.loads(body)
        assert result["size"] == 5 and result["kind"] == "file"
        status, _, _ = await upload(upload_server, [multipart(b"a" * 65)])
        assert status == 413
        files = list(server.UPLOAD_DIR.glob("**/*.txt"))
        assert len(files) == 1 and files[0].read_bytes() == b"dummy"
    asyncio.run(run())


def test_asgi_upload_admission_and_auth_precede_body_reads(upload_server):
    async def run():
        upload_server._device.side_effect = server.HTTPException(401, "unknown")
        status, _, consumed = await upload(upload_server, [multipart(b"dummy")])
        assert status == 401 and not consumed
    asyncio.run(run())


def test_new_upload_waits_behind_a_slow_upload(upload_server):
    async def run():
        started, resume = asyncio.Event(), asyncio.Event()
        data = multipart(b"slow")
        slow = asyncio.create_task(upload(upload_server, [data[:90], data[90:]], pause=(started, resume)))
        await asyncio.wait_for(started.wait(), 1)
        second = asyncio.create_task(upload(upload_server, [multipart(b"next")]))
        try:
            await asyncio.sleep(0)
            assert not second.done()
        finally:
            resume.set()
        first_result, second_result = await asyncio.wait_for(asyncio.gather(slow, second), 1)
        assert first_result[0] == second_result[0] == 200
    asyncio.run(run())


def test_overloaded_upload_is_rejected_before_body_reads(upload_server):
    async def run():
        upload_server._upload_admission = asyncio.Semaphore(1)
        async with upload_server._upload_admission:
            status, _, consumed = await upload(upload_server, [multipart(b"dummy")])
            assert status == 503 and not consumed
    asyncio.run(run())


def test_idle_upload_releases_its_slot(upload_server, monkeypatch):
    async def run():
        monkeypatch.setattr(server, "UPLOAD_IDLE_SECONDS", 0.02, raising=False)

        async def receive():
            await asyncio.Event().wait()

        request = server.Request({"type": "http", "headers": [
            (b"content-type", b"multipart/form-data; boundary=dummy")]}, receive)
        with pytest.raises(server.HTTPException) as exc:
            await asyncio.wait_for(upload_server.upload_request(request, "dummy", None), 1)
        assert exc.value.status_code == 408
        status, _, _ = await upload(upload_server, [multipart(b"next")])
        assert status == 200
    asyncio.run(run())


def test_cancelled_multipart_closes_spool_and_releases_admission(upload_server, monkeypatch):
    import starlette.formparsers as forms
    original, spools = forms.SpooledTemporaryFile, []
    def spool(*args, **kwargs):
        f = original(*args, **kwargs)
        spools.append(f)
        return f
    monkeypatch.setattr(forms, "SpooledTemporaryFile", spool)
    async def run():
        started = asyncio.Event()
        async def receive():
            if not started.is_set():
                started.set()
                return {"type": "http.request", "body": multipart(b"dummy")[:-15], "more_body": True}
            await asyncio.Event().wait()
        request = server.Request({"type": "http", "headers": [
            (b"content-type", b"multipart/form-data; boundary=dummy")]}, receive)
        task = asyncio.create_task(upload_server.upload_request(request, "dummy", None))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert spools and all(f.closed for f in spools)
        assert not upload_server._uploads.locked()
    asyncio.run(run())


@pytest.mark.parametrize("compatible", [False, True])
@pytest.mark.parametrize("mismatch", [False, True])
def test_engine_capability_checked_even_after_build_fallback(tmp_path, monkeypatch, compatible, mismatch):
    async def run():
        link = enginelink.EngineLink(tmp_path, shared="dummy.sock")
        events = ([{"ev": "error", "message": "build", "v": wire.ENGINE}] if mismatch else []) + [
            {"ev": "ready", **({"capabilities": [wire.CONFIRM_TIMELINE]} if compatible else {})}]
        calls = []
        async def connect():
            ev = events.pop(0)
            async def responses():
                yield "event", ev
            call = SimpleNamespace(op=Mock(), events=responses, close=Mock())
            calls.append(call)
            return call
        monkeypatch.setattr(link, "_connect", connect)
        if compatible:
            assert await link.open({"call": "dummy"}) is calls[-1]
            assert link.calls == 1
            calls[-1].close.assert_not_called()
            link.done()
        else:
            with pytest.raises(RuntimeError, match="update and restart"):
                await link.open({"call": "dummy"})
            assert link.calls == 0
            calls[-1].close.assert_called_once()
        if mismatch:
            calls[0].close.assert_called_once()
            assert calls[-1].op.call_args.kwargs["build"] is None
    asyncio.run(run())


@pytest.mark.parametrize("exited", [False, True])
def test_windows_owned_job_closes_with_exited_parent_and_stuck_pipes(monkeypatch, exited):
    async def run():
        job = SimpleNamespace(command=lambda args: ("dummy-bootstrap", *args), close=Mock())
        monkeypatch.setattr(windows_job, "Job", lambda: job)
        monkeypatch.setattr(processes, "os", SimpleNamespace(name="nt"))
        monkeypatch.setattr(processes.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
        monkeypatch.setattr(processes, "GRACE_S", .01)
        class Pipe:
            async def read(self, size):
                await asyncio.Event().wait()
        proc = SimpleNamespace(pid=123456789, returncode=0 if exited else None,
                               stdout=Pipe(), stderr=None, _transport=Mock())
        async def wait():
            await asyncio.Event().wait()
        proc.wait = wait
        async def spawn(*args, **kwargs):
            # A missing/failing taskkill must have no bearing on job cleanup.
            if args[0] == "taskkill":
                raise OSError("taskkill unavailable")
            assert args == ("dummy-bootstrap", "dummy-cli")
            return proc
        monkeypatch.setattr(processes.asyncio, "create_subprocess_exec", spawn)
        async with asyncio.timeout(.5):
            with pytest.raises(asyncio.CancelledError):
                async with processes.owned("dummy-cli"):
                    raise asyncio.CancelledError()
        assert job.close.call_count >= 1
        proc._transport.close.assert_called_once()
        assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    asyncio.run(run())


def test_windows_job_closed_when_spawn_fails(monkeypatch):
    job = SimpleNamespace(command=lambda args: args, close=Mock())
    monkeypatch.setattr(windows_job, "Job", lambda: job)
    monkeypatch.setattr(processes, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(processes.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    monkeypatch.setattr(processes.asyncio, "create_subprocess_exec", AsyncMock(side_effect=OSError("dummy failure")))
    async def run():
        with pytest.raises(OSError, match="dummy failure"):
            async with processes.owned("dummy-cli"):
                pytest.fail("must not run")
        job.close.assert_called_once()
    asyncio.run(run())


def test_windows_bootstrap_assigns_before_running_command(monkeypatch):
    events = []
    api = SimpleNamespace(OpenJobObjectW=Mock(return_value=123), GetCurrentProcess=lambda: 456,
                          AssignProcessToJobObject=lambda *args: events.append("assign") or True,
                          CloseHandle=lambda h: events.append("close"))
    monkeypatch.setattr(windows_job, "_api", lambda: api)
    monkeypatch.setattr(windows_job.subprocess, "call", lambda args: events.append(tuple(args)) or 7)
    assert windows_job.run("dummy-job", ["dummy-cli", "arg"]) == 7
    assert events == ["assign", "close", ("dummy-cli", "arg")]


def test_windows_bootstrap_never_runs_without_job_ownership(monkeypatch):
    api = SimpleNamespace(OpenJobObjectW=Mock(return_value=123), GetCurrentProcess=lambda: 456,
                          AssignProcessToJobObject=Mock(return_value=False), CloseHandle=Mock())
    monkeypatch.setattr(windows_job, "_api", lambda: api)
    monkeypatch.setattr(windows_job.ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(windows_job.ctypes, "WinError", lambda code: OSError("job refused"), raising=False)
    command = Mock()
    monkeypatch.setattr(windows_job.subprocess, "call", command)
    with pytest.raises(OSError, match="job refused"):
        windows_job.run("dummy-job", ["dummy-cli"])
    command.assert_not_called()
    api.CloseHandle.assert_called_once_with(123)


def test_windows_job_enables_kill_on_close_and_closes_once(monkeypatch):
    flags = []
    def set_limits(handle, kind, pointer, size):
        assert handle == 123 and kind == 9
        flags.append(pointer._obj.basic.flags)
        return True
    api = SimpleNamespace(CreateJobObjectW=Mock(return_value=123),
                          SetInformationJobObject=set_limits, CloseHandle=Mock(return_value=True))
    monkeypatch.setattr(windows_job, "_api", lambda: api)
    job = windows_job.Job()
    assert flags == [0x2000]
    assert job.command(("dummy-cli",))[1:3] == ("-I", windows_job.__file__)
    job.close()
    job.close()
    api.CloseHandle.assert_called_once_with(123)


def test_legacy_phone_can_confirm_after_capture_margin(tmp_path):
    from test_talk_policy import do, heard, make_call, read_back
    async def run():
        call, srv, _ = make_call(tmp_path)
        await call._line(do("stop", "c1"))
        proposal = call.pending.id
        utt = await read_back(call, played=False)
        call.last_audio_t = 1000
        await call.from_phone_message({"t": "played", "utt": utt})
        assert call.pending.played_t == 1500
        await call._event(heard("Yes.", proposal=proposal, speech_t=1600))
        assert srv.stopped == ["chat1"]
    asyncio.run(run())
