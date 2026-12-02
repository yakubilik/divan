"""What a review of the call found, each held by a test that failed before its fix.

The shell's folder decides what a command destroys; a revoked phone's call
stops; a read-back that was cut is not a read-back that was heard; what is
approved is said or shown in full; a long stretch of sound does not bury the
engine; and a call is offered only where it was asked for and can run.
"""
from __future__ import annotations

import asyncio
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
from test_talk_policy import GOOD, FakeEngine, do, heard, make_call, propose_send, read_back, run  # noqa: F401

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
        await call._event(do("approve"))
        assert call.pending is None and engine.said()[-1] == "app_only"
        # as Codex reports it: the shell's folder beside the command
        ap = {"request_id": "r1", "tool": "Bash", "input": {"command": cmd, "cwd": HOME}, "preview": cmd,
              "danger": False, "reason": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._event(do("approve"))
        assert call.pending is None and engine.said()[-1] == "app_only"
        # and with neither, nobody knows where it would run: not by voice
        ap = {"request_id": "r1", "tool": "Bash", "input": {"command": "ls"}, "preview": "ls", "danger": False,
              "reason": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._event(do("approve"))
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
        e.stt, e.turn, e.brain = Stt(), SimpleNamespace(complete=lambda audio: 0.9), None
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
        await propose_send(call)
        server.paired = False                                # `divan revoke`, in another process
        await call._event(heard("Yes."))
        assert server.sent == [] and call.closing == "revoked"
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
        await call._event(do("send", "c1", "Also update the changelog."))
        await call._event({"ev": "utt", "utt": 7, "tag": "readback", "text": "..."})
        await call._event({"ev": "flush", "utt": 7})                       # the caller spoke over it
        await call._event({"ev": "utt_end", "utt": 7, "tag": "readback", "cut": True})
        await call.from_phone_message({"t": "played", "utt": 7})           # what a phone reports of a dropped utterance
        assert call.pending.played is False
        await call._event(heard("Yes."))
        assert server.sent == []
        assert engine.said()[-2:] == ["readback", "ask"], "it is read out again, so that it can be heard this time"
        utt = await read_back(call)
        await call._event(heard("Yes."))
        assert len(server.sent) == 1 and utt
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
        await call._event(do("approve"))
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
        await call._event(do("approve"))
        assert call.pending is None and engine.said()[-1] == "app_only"
    run(go())


def test_a_file_in_the_project_is_named_with_its_folder(tmp_path):
    async def go():
        ap = {"request_id": "r1", "tool": "Edit", "input": {"file_path": str(tmp_path / "shop" / "src" / "tax.py")},
              "preview": "x", "danger": False, "reason": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._event(do("approve"))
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
        w.write(wire.jframe({"op": "open", "build": "somebody-elses", "call": "x"}))
        kind, payload = await wire.read_frame(r)
        assert b'"build"' in payload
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
