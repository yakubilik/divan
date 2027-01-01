"""What a review of the call found, each held by a test that failed before its fix.

The shell's folder decides what a command destroys; a revoked phone's call
stops; a read-back that was cut is not a read-back that was heard; what is
approved is said or shown in full; a long stretch of sound does not bury the
engine; and a call is offered only where it was asked for and can run.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from divan.talk import engine as engine_mod
from divan.talk import enginelink, models, policy, wire
from divan.talk.service import TalkService
from test_talk_policy import GOOD, FakeEngine, do, heard, make_call, propose_stop, read_back, run  # noqa: F401

HOME = str(Path.home())


# ── 1 · the shell's folder ─────────────────────────────────────────────────
@pytest.mark.parametrize("cmd", ["rm -rf build", "rm -rf src node_modules", "find . -delete"])
def test_a_command_is_judged_where_the_shell_stands(tmp_path, cmd):
    """In the chat's folder `rm -rf build` is everyday work. With the shell in
    the home folder it is not, and the permission hook knows where the shell is."""
    from divan import security
    project = str(tmp_path / "shop")
    os.makedirs(project, exist_ok=True)
    hazard = security.destructive_reason(cmd, project, HOME)
    assert hazard, "the hook's own check calls this destructive"

    async def go():
        # as the Claude hook reports it: the raw finding, though `ask_for` kept it off the approval
        ap = {"request_id": "r1", "tool": "Bash", "input": {"command": cmd}, "preview": cmd, "danger": False,
              "reason": None, "hazard": hazard}
        call, server, engine = make_call(tmp_path, ap)
        await call._line(do("approve"))
        assert call.pending is None and engine.said()[-1] == "app_only"
        # as Codex reports it: the shell's folder beside the command
        ap = {"request_id": "r1", "tool": "Bash", "input": {"command": cmd, "cwd": HOME}, "preview": cmd,
              "danger": False, "reason": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._line(do("approve"))
        assert call.pending is None and engine.said()[-1] == "app_only"
        # and with neither, nobody knows where it would run: not by voice
        ap = {"request_id": "r1", "tool": "Bash", "input": {"command": "ls"}, "preview": "ls", "danger": False,
              "reason": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._line(do("approve"))
        assert call.pending is None and engine.said()[-1] == "app_only"
    run(go())


def test_the_claude_hook_hands_on_what_it_found_whatever_ask_for_says(tmp_path):
    from divan.providers.claude import ClaudeProvider
    seen = []

    async def ask(tool, tool_input, reason, hazard=False):
        seen.append((reason, hazard))
        return "deny"
    me = SimpleNamespace(cfg=SimpleNamespace(perm_mode="ask", bypass_asks=False, ask_for=["money"], cwd=str(tmp_path)),
                         scratch_dir=lambda: None, _session_allow=set(), _session_reasons=set(),
                         _folder_allowed=lambda r: False, _ask=ask, _session_folders=set())
    data = {"tool_name": "Bash", "tool_input": {"command": "rm -rf build"}, "cwd": HOME}
    asyncio.run(ClaudeProvider._pre_tool_hook(me, data, None, None))
    reason, hazard = seen[0]
    assert reason is None, "this machine asks about money only"
    assert hazard and hazard.startswith("can destroy")


# ── 2 · a minute of somebody else talking ──────────────────────────────────
class _Loud:
    WINDOW = 512

    def reset(self):
        pass

    def prob(self, window):
        return 1.0


def test_a_minute_of_unbroken_sound_is_a_few_utterances_not_hundreds_of_jobs(monkeypatch):
    monkeypatch.setattr(models, "Vad", _Loud)
    calls, longest = [], [0]

    class Stt:
        def hear(self, pcm, langs, prefer, hints):
            calls.append(len(pcm))
            time.sleep(0.01)
            return models.Heard("on and on", "en", -0.2, 0.0, 1.0, 10)

    async def go():
        e = engine_mod.Engine(0)
        e.stt, e.turn = Stt(), SimpleNamespace(complete=lambda audio: 0.9)
        line = engine_mod.Line(e, lambda data: None, {"call": "t", "lang": "en", "codec": "pcm16"})
        frame = (np.ones(320) * 3000).astype("<i2").tobytes()
        for i in range(60 * 50):                              # a minute, as fast as it arrives after a stall
            line.feed(i * 20, frame)
            longest[0] = max(longest[0], len(line.utt))
            if i % 50 == 0:
                await asyncio.sleep(0)
        await asyncio.sleep(0.5)
        depth = e.gpu.depth()
        line.close()
        return depth
    depth = asyncio.run(go())
    assert longest[0] * engine_mod.WIN_MS <= (engine_mod.MAX_UTT_S + 1) * 1000, "the clip is capped"
    assert len(calls) <= 6, f"{len(calls)} recognitions for a minute of sound"
    assert max(calls) <= (engine_mod.MAX_UTT_S + 1) * models.RATE
    assert depth == 0


def test_a_job_nobody_wants_any_more_is_not_run():
    ran = []

    async def go():
        gpu = engine_mod.Gpu()
        gate = asyncio.Event()
        first = gpu.submit(0, lambda: (time.sleep(0.05), ran.append("first")))
        stale = gpu.submit(0, lambda: ran.append("stale"), alive=lambda: False)
        wanted = gpu.submit(0, lambda: ran.append("wanted"), alive=lambda: True)
        await asyncio.gather(first, wanted)
        assert await stale is None
        gate.set()
    asyncio.run(go())
    assert ran == ["first", "wanted"]


# ── 3 · a phone that was revoked ───────────────────────────────────────────
def test_a_revoked_phone_cannot_confirm_and_its_call_is_closed(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        await propose_stop(call)
        server.paired = False                                # `divan revoke`, in another process
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.stopped == [] and call.closing == "revoked"
        # and the sweep that closes a revoked device's sockets closes its calls
        call, server, engine = make_call(tmp_path)
        svc = TalkService(server, tmp_path)
        svc.calls[call.id] = call
        call.svc = svc
        svc._link = SimpleNamespace(done=lambda: None)
        assert await svc.close_revoked() == 0
        server.cfg.devices.clear()
        assert await svc.close_revoked() == 1 and call.closing == "revoked" and not svc.calls
    run(go())


# ── 4 · a read-back that was cut ───────────────────────────────────────────
def test_a_read_back_the_caller_spoke_over_was_not_heard_out(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        await call._line(do("stop", "c1"))
        await call._event({"ev": "utt", "utt": 7, "tag": "readback", "text": "..."})
        await call._event({"ev": "flush", "utt": 7})                       # the caller spoke over it
        await call._event({"ev": "utt_end", "utt": 7, "tag": "readback", "cut": True})
        await call.from_phone_message({"t": "played", "utt": 7})           # what a phone reports of a dropped utterance
        assert call.pending.played is False
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.stopped == []
        assert engine.said()[-1] == "readback", "it is read out again, so that it can be heard this time"
        utt = await read_back(call)
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.stopped == ["chat1"] and utt
    run(go())


# ── 5, 6 · what is approved is said and shown in full ──────────────────────
def test_the_card_says_what_is_being_approved(tmp_path):
    async def go():
        cmd = "npm install --save-dev typescript eslint prettier"
        ap = {"request_id": "r1", "tool": "Bash", "input": {"command": cmd, "cwd": str(tmp_path / "shop")},
              "preview": cmd, "danger": False, "reason": None, "hazard": None}
        call, server, engine = make_call(tmp_path, ap)
        told = []

        async def tell(t, **data):
            told.append({"t": t, **data})
        call.tell = tell
        await call._line(do("approve"))
        card = [m for m in told if m["t"] == "pending"][-1]
        assert card["text"] == cmd and card["id"] == call.pending.id
        say = [o for o in engine.ops if o["op"] == "say"][-1]
        assert cmd in say["text"], "and the read-back says all of it"
    run(go())


@pytest.mark.parametrize("tool,tool_input", [
    ("Edit", {"file_path": HOME + "/.ssh/authorized_keys"}),
    ("Write", {"file_path": HOME + "/.zshrc"}),
    ("Write", {"file_path": "/etc/hosts"}),
    ("Bash", {"command": "echo " + "a-long-argument " * 30, "cwd": None}),
])
def test_what_cannot_be_said_in_full_is_not_approved_by_voice(tmp_path, tool, tool_input):
    async def go():
        if tool == "Bash":
            tool_input["cwd"] = str(tmp_path / "shop")
        ap = {"request_id": "r1", "tool": tool, "input": tool_input, "preview": "x", "danger": False, "reason": None,
              "hazard": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._line(do("approve"))
        assert call.pending is None and engine.said()[-1] == "app_only"
    run(go())


def test_a_file_in_the_project_is_named_with_its_folder(tmp_path):
    async def go():
        ap = {"request_id": "r1", "tool": "Edit", "input": {"file_path": str(tmp_path / "shop" / "src" / "tax.py")},
              "preview": "x", "danger": False, "reason": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._line(do("approve"))
        assert call.pending is not None and call.pending.text == "Edit src/tax.py"
    run(go())


# ── 8 · only where it was asked for and can run ────────────────────────────
def test_calls_are_off_until_somebody_turns_them_on(monkeypatch):
    from divan.config import CONFIG_PATH, Config

    def load(**lines):
        Config.load()
        text = [ln for ln in CONFIG_PATH.read_text().splitlines()
                if not ln.startswith(("talk", "voice"))]
        CONFIG_PATH.write_text("\n".join([f"{k} = {v}" for k, v in lines.items()] + text) + "\n")
        return Config.load()
    assert load().talk is False, "nothing in the file: no engine is started and nothing is downloaded"
    assert load(talk="true").talk is True
    assert load(talk="true", voice="false").talk is False, "voice = false is all speech"
    assert load(talk="true", voice_call="false").talk is False, "the old switch still means off"
    assert load(talk_engine='"/tmp/x.sock"').talk is True, "naming an engine is asking for calls"


def test_the_call_is_offered_only_where_it_can_run(monkeypatch):
    from divan.talk import service
    monkeypatch.setattr(sys, "platform", "linux")
    assert service.can_run("") is False
    assert service.can_run("/tmp/somebody-elses.sock") is True, "a shared engine does the work"
    monkeypatch.setattr(sys, "platform", "win32")
    assert service.can_run("/tmp/x.sock") is False, "no unix sockets there"


# ── 7, 10 · the engine's socket ────────────────────────────────────────────
def test_an_engine_socket_anybody_could_have_put_there_is_not_trusted():
    d = tempfile.mkdtemp(prefix="tk", dir="/tmp")
    path = os.path.join(d, "e.sock")
    import socket
    s = socket.socket(socket.AF_UNIX)
    s.bind(path)
    try:
        os.chmod(d, 0o700)
        os.chmod(path, 0o600)
        assert enginelink.safe_socket(path) is None
        os.chmod(path, 0o666)
        assert enginelink.safe_socket(path), "anybody may write to it"
        os.chmod(path, 0o600)
        os.chmod(d, 0o777)
        assert enginelink.safe_socket(path), "anybody may replace it"
        os.chmod(d, 0o700)
        assert enginelink.safe_socket(os.path.join(d, "none.sock"))
        open(os.path.join(d, "file"), "w").close()
        assert enginelink.safe_socket(os.path.join(d, "file")), "not a socket"
    finally:
        s.close()
        os.unlink(path)
        os.unlink(os.path.join(d, "file"))
        os.rmdir(d)


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")
def test_a_daemon_does_not_call_on_an_engine_of_another_protocol():
    """An engine of the first protocol answers with a model of its own, which
    this daemon would never hear: a call on it would hear and never answer. It
    is refused, in words. One of this protocol and other code is called on."""
    d = tempfile.mkdtemp(prefix="tk", dir="/tmp")
    path = os.path.join(d, "e.sock")
    opens: list[dict] = []

    async def go(first_reply: dict):
        async def handle(r, w):
            m = json.loads((await wire.read_frame(r))[1])
            opens.append(m)
            w.write(wire.jframe(first_reply if m.get("build") else {"ev": "ready", "voices": {},
                                                                   "capabilities": [wire.CONFIRM_TIMELINE]}))
            await w.drain()
            await asyncio.sleep(0.2)
            w.close()
        server = await asyncio.start_unix_server(handle, path=path)
        try:
            return await enginelink.EngineLink(Path(d), path).open({"call": "x"}, wait_s=5)
        finally:
            server.close()
    try:
        with pytest.raises(RuntimeError, match="another version"):
            asyncio.run(go({"ev": "error", "message": "build", "build": "old"}))      # what a first engine says
        assert len(opens) == 1 and opens[0]["v"] == wire.ENGINE, "and it is not forced"
        opens.clear()
        call = asyncio.run(go({"ev": "error", "message": "build", "build": "other", "v": wire.ENGINE}))
        assert call and [m["build"] for m in opens] == [wire.build(), None]
    finally:
        if os.path.exists(path):
            os.unlink(path)
        os.rmdir(d)


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")
def test_a_client_with_other_code_cannot_stop_the_engine(monkeypatch):
    async def ready(self):
        self.ready.set()
    monkeypatch.setattr(engine_mod.Engine, "load", ready)
    d = tempfile.mkdtemp(prefix="tk", dir="/tmp")
    path = os.path.join(d, "e.sock")

    async def go():
        server = asyncio.ensure_future(engine_mod.serve(path))
        for _ in range(100):
            if os.path.exists(path):
                break
            await asyncio.sleep(0.02)
        r, w = await asyncio.open_unix_connection(path)
        w.write(wire.jframe({"op": "open", "build": "somebody-elses", "call": "x", "v": wire.ENGINE}))
        kind, payload = await wire.read_frame(r)
        assert b'"build"' in payload
        w.close()
        # a daemon of the first protocol (it sends no `v`, and would wait for answers this engine never
        # writes) is refused, and told why, whatever build it claims
        for build in ("somebody-elses", None):
            r, w = await asyncio.open_unix_connection(path)
            w.write(wire.jframe({"op": "open", "build": build, "call": "x"}))
            kind, payload = await wire.read_frame(r)
            reply = json.loads(payload)
            assert reply["ev"] == "error" and reply["message"] != "build" and "version" in reply["message"]
            w.close()
        await asyncio.sleep(0.3)
        assert os.path.exists(path) and not server.done(), "the engine is still there for everybody else"
        r, w = await asyncio.open_unix_connection(path)
        w.write(wire.jframe({"op": "stats"}))
        kind, payload = await wire.read_frame(r)
        assert b'"ready": true' in payload
        w.close()
        server.cancel()
    try:
        asyncio.run(go())
    finally:
        if os.path.exists(path):
            os.unlink(path)
        os.rmdir(d)


# ── the rest ───────────────────────────────────────────────────────────────
def test_one_phone_does_not_hold_many_calls(tmp_path):
    call, server, _ = make_call(tmp_path)
    svc = TalkService(server, tmp_path)
    for i in range(TalkService.PER_DEVICE):
        assert svc.room_for(call.dev)
        svc.calls[f"c{i}"] = call
    assert not svc.room_for(call.dev)
    assert svc.room_for(SimpleNamespace(id="another-phone"))


def test_an_oversized_frame_is_dropped_not_decoded():
    assert wire.unpack_up(wire.pack_up(1, 0, b"x" * (wire.MAX_PACKET + 1))) is None
    assert wire.unpack_up(wire.pack_up(1, 0, b"x" * 640)) is not None


# ── the second review ──────────────────────────────────────────────────────
@pytest.mark.parametrize("path", ["(file change)", "", "README.md", "../elsewhere/x.py", "."])
def test_a_file_approval_with_no_real_place_is_not_for_a_voice(tmp_path, path):
    """Codex sends `(file change)`, or a folder it wants the run of, where a
    file's path would be. Neither names a file somebody could agree to."""
    project = tmp_path / "shop"
    project.mkdir(exist_ok=True)
    assert policy.spoken("Edit", {"file_path": path}, str(project)) is None
    assert policy.voice_refusal("Edit", {"file_path": path}, False, None, str(project))
    assert policy.spoken("Edit", {"file_path": str(project)}, str(project)) is None, "a folder is not a file"
    assert policy.spoken("Edit", {"file_path": str(project / "src" / "a.py")}, str(project)) is None, "no such folder"
    (project / "src").mkdir(exist_ok=True)
    assert policy.spoken("Edit", {"file_path": str(project / "src" / "a.py")}, str(project)) == "Edit src/a.py"


class _Switch:
    """Voice activity on command: loud while `on`, silent otherwise."""
    WINDOW = 512
    on = True

    def reset(self):
        pass

    def prob(self, window):
        return 1.0 if _Switch.on else 0.0


@pytest.mark.parametrize("fault", ["raises", "skipped"])
def test_a_recognition_that_fails_at_the_cap_does_not_deafen_the_call(monkeypatch, fault):
    monkeypatch.setattr(models, "Vad", _Switch)
    events, n = [], [0]

    class Stt:
        def hear(self, pcm, langs, prefer, hints):
            n[0] += 1
            if n[0] == 1 and fault == "raises":
                raise RuntimeError("the recogniser fell over")
            return models.Heard("a sentence", "en", -0.2, 0.0, 1.0, 10)

    async def go():
        import json
        e = engine_mod.Engine(0)
        e.stt, e.turn = Stt(), SimpleNamespace(complete=lambda audio: 0.9)

        def send(data):
            if data[4] == wire.J:
                events.append(json.loads(data[5:]))
        line = engine_mod.Line(e, send, {"call": "t", "lang": "en", "codec": "pcm16"})
        frame = (np.ones(320) * 3000).astype("<i2").tobytes()
        t = 0

        async def sound(seconds, on):
            nonlocal t
            _Switch.on = on
            for i in range(int(seconds * 50)):
                line.feed(t, frame)
                t += 20
                if i % 25 == 0:
                    await asyncio.sleep(0)
            await asyncio.sleep(0.05)
        if fault == "skipped":
            real = e.gpu.submit

            def submit(prio, fn, *args, alive=None):          # the first job is one nobody wants by the time it runs
                first = fn == e.stt.hear and not getattr(submit, "done", False)
                if first:
                    submit.done = True
                return real(prio, fn, *args, alive=(lambda: False) if first else alive)
            e.gpu.submit = submit
        await sound(engine_mod.MAX_UTT_S + 2, True)          # past the cap
        await sound(1.5, False)
        for _ in range(5):                                   # five more sentences
            await sound(1.2, True)
            await sound(1.5, False)
        line.close()
    asyncio.run(go())
    heard = [ev for ev in events if ev.get("ev") == "heard"]
    assert any(ev.get("dropped") == "lost" for ev in heard), "the caller is told their words were lost"
    assert len([ev for ev in heard if not ev.get("dropped")]) >= 4, f"later sentences are heard: {heard}"


def test_the_caller_is_told_when_their_words_were_lost(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        await call._event(heard("", dropped="lost", mode="talk", proposal=call.pending.id if call.pending else None))
        assert engine.said()[-1] == "lost_words"
    run(go())


def test_a_flush_that_names_a_later_utterance_cuts_the_read_back_before_it(tmp_path):
    """Speaking over a read-back that something else followed drops both;
    the flush names the last one dropped."""
    async def go():
        call, server, engine = make_call(tmp_path)
        await call._line(do("stop", "c1"))
        await call._event({"ev": "utt", "utt": 7, "tag": "readback", "text": "..."})
        await call._event({"ev": "utt_end", "utt": 7, "tag": "readback"})     # sent whole, still playing on the phone
        await call._event({"ev": "utt", "utt": 8, "tag": "notice", "text": "..."})
        await call._event({"ev": "flush", "utt": 8})
        await call.from_phone_message({"t": "played", "utt": 7})
        assert call.pending.played is False and call.pending.cut is True
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.stopped == [] and engine.said()[-1] == "readback"
    run(go())


def test_opus_goes_through_libopus_alone_and_falls_back_without_it(monkeypatch):
    from divan.talk import codec
    assert "av" not in sys.modules or not hasattr(codec, "_av"), "no FFmpeg build is loaded for a codec"
    monkeypatch.setattr(codec, "_lib", None)
    monkeypatch.setattr(codec, "_find", lambda: None)
    assert codec.available() is False and codec.pick(["opus", "pcm16"]) == "pcm16"
    monkeypatch.undo()
    if not codec.available():
        pytest.skip("no libopus on this machine")
    assert codec.pick(["opus", "pcm16"]) == "opus" and codec.pick(["pcm16"]) == "pcm16"
    for rate in (16000, 24000):
        n = rate // 50
        tone = (np.sin(np.arange(n * 25) * 2 * np.pi * 440 / rate) * 9000).astype(np.int16)
        enc, dec = codec.encoder("opus", rate), codec.decoder("opus", rate)
        out = np.concatenate([dec.decode(p) for i in range(0, len(tone), n) for p in enc.encode(tone[i:i + n])])
        assert len(out) == len(tone) and 3000 < np.abs(out[n * 5:]).max() < 20000
        assert all(len(p) < 200 for i in range(0, len(tone), n) for p in enc.encode(tone[i:i + n]))


def test_a_short_answer_is_judged_without_the_names_hint(monkeypatch):
    """The hint of chat names cost a spoken "yes" its confidence (-1.02 with it,
    -0.21 without, on the same clip): a yes that was said could not run."""
    monkeypatch.setattr(models, "Vad", _Switch)
    events, hints_seen = [], []

    class Stt:
        def hear(self, pcm, langs, prefer, hints):
            hints_seen.append(hints)
            return models.Heard("Yes" if hints else "Yes.", "en", -1.0 if hints else -0.2, 0.0, 1.0, 10)

    async def go():
        import json
        e = engine_mod.Engine(0)
        e.stt, e.turn = Stt(), SimpleNamespace(complete=lambda audio: 0.9)

        def send(data):
            if data[4] == wire.J:
                events.append(json.loads(data[5:]))
        line = engine_mod.Line(e, send, {"call": "t", "lang": "en", "codec": "pcm16",
                                         "hints": {"en": "alpha, README for the setup st..."}})
        line.mode = "confirm"                                # a proposal waits for its yes
        frame = (np.ones(320) * 3000).astype("<i2").tobytes()
        t = 0
        for on, seconds in ((True, 0.5), (False, 1.0)):
            _Switch.on = on
            for i in range(int(seconds * 50)):
                line.feed(t, frame)
                t += 20
                await asyncio.sleep(0.005)
        await asyncio.sleep(0.1)
        line.close()
    asyncio.run(go())
    heard = [ev for ev in events if ev.get("ev") == "heard"]
    assert len(heard) == 1 and heard[0]["conf"]["avg_logprob"] == -0.2, heard
    assert hints_seen[-1] is None



def test_an_answer_is_spoken_from_its_first_clause_and_not_once_the_caller_spoke_on(monkeypatch):
    """The daemon streams the answer as the model writes it. Its first clause
    is voiced at once, the rest when the answer is whole; an answer to words
    the caller has since spoken past is dropped, however much of it comes."""
    monkeypatch.setattr(models, "Vad", _Switch)              # no onnxruntime session for a test that hears nothing

    async def go():
        line = engine_mod.Line(engine_mod.Engine(0), lambda data: None, {"call": "t", "lang": "en", "codec": "pcm16"})
        opened: list[asyncio.Queue] = []

        def open_utt(lang, turn=None, tag=None):
            opened.append(asyncio.Queue())
            return len(opened), opened[-1]
        line._open_utt = open_utt
        line._reply(5, "Two chats", False, "en")
        assert not opened, "no clause yet, nothing to say"
        line._reply(5, "Two chats are running, and", False, "en")
        assert len(opened) == 1 and opened[0].get_nowait() == "Two chats are running, "
        line._reply(5, "Two chats are running, and one waits.", True, "en")
        assert [opened[0].get_nowait(), opened[0].get_nowait()] == ["and one waits.", None]
        line._reply(6, "Something rather long, about", False, "en")
        line._drop_replies()                                 # the caller's next words were committed
        line._reply(6, "Something rather long, about the sea.", True, "en")
        assert [opened[1].get_nowait(), opened[1].get_nowait()] == ["Something rather long, ", None]
        assert opened[1].empty() and len(opened) == 2
        line.close()
    asyncio.run(go())


def test_words_spoken_over_a_read_back_arrive_after_the_cut(monkeypatch):
    """The daemon weighs a yes by whether the read-back it answers was heard
    out. The cut used to be sent after the words: a yes spoken over the
    read-back was taken as unclear ("was that a yes?") before the daemon
    knew the read-back was cut, and the caller needed three yeses."""
    monkeypatch.setattr(models, "Vad", _Switch)
    events = []

    class Stt:
        def hear(self, pcm, langs, prefer, hints):
            return models.Heard("Yes.", "en", -0.2, 0.0, 1.0, 10)

    async def go():
        import json
        e = engine_mod.Engine(0)
        e.stt, e.turn = Stt(), SimpleNamespace(complete=lambda audio: 0.9)

        def send(data):
            if data[4] == wire.J:
                events.append(json.loads(data[5:]))
        line = engine_mod.Line(e, send, {"call": "t", "lang": "en", "codec": "pcm16"})
        line.mode = "confirm"
        line.speaking = {"utt": 3, "text": "Stop the checkout chat?", "until": time.monotonic() + 30}
        frame = (np.ones(320) * 3000).astype("<i2").tobytes()
        t = 0
        for on, seconds in ((True, 0.6), (False, 1.0)):
            _Switch.on = on
            for i in range(int(seconds * 50)):
                line.feed(t, frame)
                t += 20
                await asyncio.sleep(0.005)
        await asyncio.sleep(0.1)
        line.close()
    asyncio.run(go())
    kinds = [ev["ev"] for ev in events if ev.get("ev") in ("hold", "flush", "heard")]
    assert kinds == ["hold", "flush", "heard"], kinds


def test_a_call_that_cannot_open_leaves_neither_half_behind(tmp_path, monkeypatch):
    """The engine and the answering model are opened side by side. When one
    fails, the other is closed too: a claude left running for nobody, or an
    engine call left open, which keeps the daemon's own engine from leaving."""
    from divan.talk import service

    class Talker:
        made: list = []

        def __init__(self, system, env, fail=False):
            self.closed, self.started = False, False
            Talker.made.append(self)

        async def start(self):
            await asyncio.sleep(0.05)
            if Talker.fail_start:
                raise RuntimeError("calls are answered by Claude Code, which is not installed on this computer")
            self.started = True

        async def close(self):
            self.closed = True
    monkeypatch.setattr(service, "Talker", Talker)

    async def go(fail_start: bool, fail_open: bool):
        Talker.fail_start, Talker.made = fail_start, []
        call, server, _ = make_call(tmp_path)
        server._account = lambda account_id, provider: SimpleNamespace(env=lambda: {})
        opened = SimpleNamespace(closed=False, close=lambda: setattr(opened, "closed", True))
        link = SimpleNamespace(calls=0)

        async def open_(cfg):
            await asyncio.sleep(0.1)
            if fail_open:
                raise RuntimeError("the talk engine is not running")
            link.calls += 1
            return opened
        link.open, link.done = open_, lambda: setattr(link, "calls", link.calls - 1)
        call.svc.link = link
        with pytest.raises(RuntimeError):
            await call.start()
        await asyncio.sleep(0.2)
        assert Talker.made[0].closed, "the answering model is not left running"
        assert link.calls == 0 and (fail_open or opened.closed), "nor an engine call"
    asyncio.run(go(fail_start=True, fail_open=False))
    asyncio.run(go(fail_start=False, fail_open=True))


def test_a_call_never_runs_on_a_key_that_bills_per_call(tmp_path, monkeypatch):
    """The computer's own Claude account may hold a pay-per-call key; a call
    is then answered on a subscription, or not at all."""
    from divan.talk import service
    envs = []

    class Talker:
        def __init__(self, system, env):
            envs.append(env)

        async def start(self):
            raise RuntimeError("stop here")

        async def close(self):
            pass
    monkeypatch.setattr(service, "Talker", Talker)

    async def go(subscription):
        call, server, _ = make_call(tmp_path)
        server._account = lambda account_id, provider: SimpleNamespace(env=lambda: {"ACCOUNT": account_id})
        server._default_metered = lambda provider: True

        async def unmetered(provider, exclude=frozenset()):
            return subscription
        server._unmetered_account = unmetered

        async def open_(cfg):
            raise RuntimeError("no engine here")
        call.svc.link = SimpleNamespace(open=open_, done=lambda: None)
        with pytest.raises(RuntimeError):
            await call.start()
    asyncio.run(go("sub"))
    assert envs == [{"ACCOUNT": "sub"}]
    asyncio.run(go(None))
    assert envs == [{"ACCOUNT": "sub"}], "no subscription: no answering model on the key"


def test_a_call_does_not_open_on_a_spent_sign_in(tmp_path, monkeypatch):
    """The computer's own sign-in out of plan (7 Dec 2026: every line of every
    call was "the usage limit has been reached") is passed over for one with
    room."""
    from divan.talk import service
    envs = []

    class Talker:
        def __init__(self, system, env):
            envs.append(env)

        async def start(self):
            raise RuntimeError("stop here")

        async def close(self):
            pass
    monkeypatch.setattr(service, "Talker", Talker)

    async def go(blocked):
        call, server, _ = make_call(tmp_path)
        server._account = lambda account_id, provider: SimpleNamespace(
            id=account_id or "default-claude", env=lambda: {"ACCOUNT": account_id or "default-claude"})
        server._default_metered = lambda provider: False
        server.pool = SimpleNamespace(state=lambda aid, provider: SimpleNamespace(blocked=blocked))

        async def unmetered(provider, exclude=frozenset()):
            return "roomy"
        server._unmetered_account = unmetered

        async def open_(cfg):
            raise RuntimeError("no engine here")
        call.svc.link = SimpleNamespace(open=open_, done=lambda: None)
        with pytest.raises(RuntimeError):
            await call.start()
    asyncio.run(go(True))
    asyncio.run(go(False))
    assert envs == [{"ACCOUNT": "roomy"}, {"ACCOUNT": "default-claude"}]


def test_what_waited_to_be_said_when_the_caller_spoke_over_is_reported_unsaid(monkeypatch):
    """A cut drops what was queued behind the sentence being spoken. A chat's
    answer among it was never heard, and the daemon tells it again only if it
    hears that it ended unsaid."""
    monkeypatch.setattr(models, "Vad", _Switch)
    events = []

    async def go():
        import json
        line = engine_mod.Line(engine_mod.Engine(0), lambda data: events.append(json.loads(data[5:]))
                               if data[4] == wire.J else None, {"call": "t", "lang": "en", "codec": "pcm16"})
        line.say("One.", "en")
        line.say("Two.", "en", tag="e3")
        line.say("Three.", "en")
        await asyncio.sleep(0)                               # "One." is being said; two wait
        line._cut()
        await asyncio.sleep(0.05)
        line.close()
    asyncio.run(go())
    ends = [(e["utt"], e.get("tag"), e.get("spoke")) for e in events if e["ev"] == "utt_end"]
    assert (2, "e3", False) in ends and (3, None, False) in ends, ends


def test_long_spoken_text_is_capped_and_yields_the_gpu_between_clauses(monkeypatch):
    monkeypatch.setattr(models, "Vad", _Switch)
    order: list[str] = []
    spoken_parts: list[str] = []

    class SlowEnglish:
        def speak(self, text, voice):
            spoken_parts.append(text)
            for i in range(2):
                time.sleep(0.02)
                order.append(f"tts:{len(spoken_parts)}:{i}")
                yield np.full(480, 0.05, np.float32)

    async def go():
        e = engine_mod.Engine(0)
        e.english = SlowEnglish()
        events: list[dict] = []
        line = engine_mod.Line(e, lambda d: events.append(json.loads(d[5:])) if d[4] == wire.J else None,
                               {"call": "t", "lang": "en", "codec": "pcm16"})
        huge = ("First sentence is here. " * 200).strip()
        assert len(huge) > engine_mod.MAX_SAY_CHARS
        line.op({"op": "say", "text": huge, "lang": "en"})
        await asyncio.sleep(0.03)
        hear_fut = e.gpu.submit(0, lambda: (order.append("hear"), "words")[1])
        assert await hear_fut == "words"
        for _ in range(300):
            if any(ev.get("ev") == "utt_end" for ev in events):
                break
            await asyncio.sleep(0.01)
        line.close()
        return events

    events = asyncio.run(go())
    end = next(ev for ev in events if ev.get("ev") == "utt_end")
    assert 0 < len(end["text"]) <= engine_mod.MAX_SAY_CHARS
    hear_idx = order.index("hear")
    assert 0 < hear_idx < len(order) - 1, f"priority-0 hearing interleaved with synthesis: {order[:6]}...{order[-3:]}"
