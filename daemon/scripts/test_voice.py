#!/usr/bin/env python3
"""The streaming voice session, driven over a real socket with the bench's audio.

    python scripts/test_voice.py                     # stand-ins: no model, no network (CI)
    PY=~/projects/divan/daemon/.venv312/bin/python
    $PY scripts/test_voice.py --real --account-home ~/.divan/accounts/<claude-id> \\
        [--rounds 2] [--out ../docs/voice-bench/voice-session.json]

A daemon of its own (DIVAN_HOME and a free port under a temporary folder, the
demo provider for chats, so no chat ever reaches a real CLI) runs in this
process, and a phone made of `websockets` talks to it with `voice.start` and
`voice.audio`, releasing each fixture in 100 ms messages on the wall clock the
way a microphone does.

The fixtures are the bench's (`voice_bench/make_fixtures.py`, synthetic Turkish
from the Mac's own voice; nothing recorded from a person). Without `say` (CI on
Linux) the same scenarios are rebuilt as level-only audio with the same timing.
The Turkish scenarios and replies come from the language pack (divan/lang.py);
without it the session is held in English, on the bench's English scenarios as
level-only audio, and `--real` is refused.

By default the two things that need a model are stand-ins: the recogniser
replays each fixture's script for whatever stretch of audio it is given, and
the conversational layer is a scripted stream. Everything between them — level
detection, the turn rule, turn ids, cancellation, the commit gate, the bridge
into the chats and their approvals — is the daemon's own code.

`--real` swaps in the daemon's whisper and a real fast layer (Haiku on the given
account's subscription) and measures speech end → first `voice.say` against
`docs/voice-bench/proof.json`.
"""
from __future__ import annotations

import argparse
import array
import asyncio
import base64
import json
import logging
import math
import os
import random
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = Path(__file__).resolve().parent / "voice_bench"
TMP = Path(tempfile.mkdtemp(prefix="rac-voice-"))
# The language pack stays where the real home keeps it (divan/lang.py).
os.environ.setdefault("DIVAN_LANG_DIR", str(Path(os.environ.get("DIVAN_HOME") or Path.home() / ".divan")
                                            .expanduser() / "lang"))
os.environ["DIVAN_HOME"] = str(TMP / "rac")
# The stand-in runs are about the daemon's own code: a voice engine running on
# this computer (docs/voice-engine.md) must not change which layers a call
# gets. `--engine` points at one on purpose.
os.environ["DIVAN_VOICE_ENGINE"] = str(TMP / "no-engine.sock")
os.environ["USTABASI_STATE_DIR"] = str(TMP / "nowhere")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(BENCH))

import bench                                                    # noqa: E402
import websockets                                               # noqa: E402

from divan import lang                                # noqa: E402
from divan import voice                               # noqa: E402
from divan.config import Config                       # noqa: E402

RATE = 16000
CHUNK = RATE // 10                    # 100 ms per voice.audio
failures: list[str] = []

# The call's language: Turkish when the pack has the session's lines, the
# scenarios and this test's replies; English otherwise.
TR = lang.load("tr", "tests/daemon/test_voice")
LANG = "tr" if TR and "tr" in voice.LINES and bench.scenarios("tr") else "en"
LOCALE = {"tr": "tr-TR", "en": "en-US"}[LANG]
LINES = voice.LINES[LANG]
if LANG == "en":
    print("skip: no language pack (the Turkish session; held in English instead)")


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


# ── fixtures ─────────────────────────────────────────────────────────────────
def synthesize(out: Path) -> None:
    """The scenarios as level-only audio: a voiced buzz at about -20 dBFS where
    the words are, at the bench's speaking rate, over the same noise floor."""
    cfg = bench.scenarios(LANG)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)

    def noise(n):
        amp = 32768 * 10 ** (-62 / 20) * 1.7
        return array.array("h", (int(rng.uniform(-amp, amp)) for _ in range(n)))

    def voiced(text, level_db=-20.0):
        n = int(len(text.split()) * 60 / cfg["rate_wpm"] * RATE)
        amp = 32768 * 10 ** (level_db / 20) * 1.41
        return array.array("h", (int(amp * math.sin(2 * math.pi * 160 * i / RATE)) for i in range(n)))

    def add(base, top, at, gain=1.0):
        for i, v in enumerate(top):
            if at + i >= len(base):
                base.append(0)
            base[at + i] = max(-32768, min(32767, int(base[at + i] + v * gain)))

    entries = []
    for sc in cfg["scenarios"]:
        track = array.array("h", bytes(2 * RATE * 300 // 1000))
        spans = []
        for seg in sc["segments"]:
            v = voiced(seg["text"])
            s0 = len(track)
            track.extend(v)
            spans.append({"text": seg["text"], "start_ms": s0 * 1000 // RATE, "end_ms": len(track) * 1000 // RATE})
            track.extend(array.array("h", bytes(2 * RATE * seg["pause_ms"] // 1000)))
        entry = {"id": sc["id"], "kind": sc["kind"], "reference": sc["reference"], "spans": spans}
        if sc["kind"] == "silence":
            track.extend(array.array("h", bytes(2 * RATE * sc["silence_ms"] // 1000)))
        if sc["kind"] == "barge-in":
            answer = voiced(sc["assistant"], -25.0)
            bench.write_wav(out / f"{sc['id']}.assistant.wav", answer)
            user = voiced(sc["segments"][0]["text"])
            track = array.array("h", [0] * len(answer))
            add(track, answer, 0, 10 ** (sc["echo_db"] / 20))
            onset = RATE * sc["user_onset_ms"] // 1000
            add(track, user, onset)
            entry["spans"] = [{"text": sc["segments"][0]["text"], "start_ms": sc["user_onset_ms"],
                               "end_ms": (onset + len(user)) * 1000 // RATE}]
            entry["echo_db"] = sc["echo_db"]
        track.extend(array.array("h", bytes(2 * RATE * 3)))
        mixed = noise(len(track))
        for i, v in enumerate(track):
            mixed[i] = max(-32768, min(32767, mixed[i] + v))
        bench.write_wav(out / f"{sc['id']}.wav", mixed)
        entry["duration_ms"] = len(mixed) * 1000 // RATE
        entry["speech_end_ms"] = spans[-1]["end_ms"] if spans else None
        if sc["kind"] == "barge-in":
            entry["speech_end_ms"] = entry["spans"][-1]["end_ms"]
        entries.append(entry)
    (out / "manifest.json").write_text(json.dumps({"voice": "synthetic", "fixtures": entries}, indent=1))


def fixtures(where: Path, synthetic: bool = False) -> dict:
    if synthetic or LANG != "tr":
        where = TMP / "synthetic"
        synthesize(where)
    elif not (where / "manifest.json").exists():
        has_voice = shutil.which("say") and bench.scenarios(LANG)["voice"] in subprocess.run(
            ["say", "-v", "?"], capture_output=True, text=True).stdout
        if has_voice:
            subprocess.run([sys.executable, str(BENCH / "make_fixtures.py"), "--out", str(where)], check=True,
                           capture_output=True)
        else:
            synthesize(where)
    m = json.loads((where / "manifest.json").read_text())
    return {f["id"]: {**f, "samples": bench.read_wav(where / f"{f['id']}.wav"), "dir": where}
            for f in m["fixtures"]}


# ── stand-ins for the two models ─────────────────────────────────────────────
# What each caller has said so far, on its session's timeline: the replaying
# recogniser reads it, the caller writes it as it streams a fixture.
TIMELINES: dict[str, list[tuple[int, int, str]]] = {}


class Replay:
    """Returns the words whose audio lies wholly inside the clip it is given:
    what a perfect recogniser would say for that stretch, and nothing at all
    for a stretch with no words in it."""

    def __init__(self, key: str, mode: str):
        self.key, self.mode, self.calls = key, mode, 0

    async def __call__(self, clip: voice.Clip) -> str:
        self.calls += 1
        await asyncio.sleep(0.08 if not clip.final else 0.2)
        if self.mode == "stt-fail":
            raise RuntimeError("recogniser down")
        said = [t for a, b, t in TIMELINES.get(self.key, []) if a >= clip.start_ms - 150 and b <= clip.end_ms]
        return " ".join(said)


# What the scripted layer says, in the call's language.
SCRIPT = {
    "request": r"\brun\b|\bfinish\b|\bfix\b|\bdeploy\b|\bmerge\b|could you check|take a look|\bsend\b",
    "short": ["Right now ", "one chat ", "is running, ", "another is waiting for approval. ", "Nothing else. "],
    "long": "This is sentence {n} of a long answer, read out slowly. ",
    "claim": ["OK, I ran the tests. ", "One chat is running right now. "],
    "claim_kept": "One chat is running right now.",
    "promise": "I'm looking at it now. ",
}
if LANG == "tr":
    SCRIPT.update({k: TR[k] for k in SCRIPT if k in TR})
REQUEST = re.compile(SCRIPT["request"], re.I)
SHORT = SCRIPT["short"]
LONG = [SCRIPT["long"].format(n=n) for n in range(1, 13)]


class Scripted:
    """The conversational layer as a scripted stream. In `act` mode a request
    (by its verb) is an intent and nothing is said; a question is answered.
    `talk` never acts; `slow` answers at length, a sentence every 350 ms;
    `brain-fail` fails every time. `act-slow` is `act` the way the CLI layer
    does it: the tool call comes late, and the model's turn after it later."""

    def __init__(self, mode: str, chat_id: str | None):
        self.mode, self.chat_id = mode, chat_id
        self.asked: list[str] = []
        self.cancels = 0
        self.closes = 0

    async def reply(self, text, lang, intend):
        self.asked.append(text)
        await asyncio.sleep(3.2 if self.mode == "late" else 0.15)   # a slow or a warm model's first token
        if self.mode == "brain-fail":
            raise RuntimeError("model unavailable")
        if self.mode == "act-slow" and REQUEST.search(text):
            await asyncio.sleep(0.6)
            intend("start", {"project": "app", "instruction": text})
            await asyncio.sleep(3.5)
            return
        if self.mode == "act" and REQUEST.search(text):
            if self.chat_id:
                intend("forward", {})
            else:
                intend("start", {"project": "app", "instruction": text})
            return
        if self.mode == "claim":
            for piece in SCRIPT["claim"]:
                yield piece
            return
        if self.mode == "promise":
            yield SCRIPT["promise"]
            return
        for piece in (LONG if self.mode == "slow" else SHORT):
            yield piece
            await asyncio.sleep(0.35 if self.mode == "slow" else 0.04)

    async def cancel(self):
        self.cancels += 1

    async def warm(self):
        pass

    async def close(self):
        self.closes += 1


# ── the phone ────────────────────────────────────────────────────────────────
class Phone:
    def __init__(self, ws):
        self.ws, self.rid, self.events = ws, 0, []
        self.waiting: dict[int, asyncio.Future] = {}
        self.arrived = asyncio.Event()
        self.replies: list[dict] = []
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            m = json.loads(raw)
            m["_at"] = time.time()
            if m.get("type") == "event":
                self.events.append(m)
                self.arrived.set()
            elif m.get("id") in self.waiting:
                self.waiting.pop(m["id"]).set_result(m)
            else:
                self.replies.append(m)

    async def call(self, typ, data=None):
        self.rid += 1
        fut = asyncio.get_running_loop().create_future()
        self.waiting[self.rid] = fut
        await self.ws.send(json.dumps({"id": self.rid, "type": typ, "data": data or {}}))
        m = await asyncio.wait_for(fut, 60)
        if m["type"] == "error":
            raise RuntimeError(f"{typ}: {m['data']}")
        return m["data"]

    async def tell(self, typ, data):
        await self.ws.send(json.dumps({"type": typ, "data": data}))

    def voice(self, sid, name=None):
        return [e for e in self.events if e["event"].startswith("voice.")
                and e["data"].get("session_id") == sid and (name is None or e["event"] == name)]

    async def until(self, pred, timeout=30.0, what=""):
        deadline = time.monotonic() + timeout
        while True:
            for e in self.events:
                if pred(e):
                    return e
            self.arrived.clear()
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"waited {timeout}s for {what}")
            try:
                await asyncio.wait_for(self.arrived.wait(), left)
            except asyncio.TimeoutError:
                pass


class Caller:
    """One voice session: streams audio in real time and plays what it is told."""

    def __init__(self, phone: Phone, key: str):
        self.phone, self.key = phone, key
        self.sent = 0                          # samples streamed
        self.seq = 0
        self.sid = None
        TIMELINES[key] = []

    async def start(self, **data):
        r = await self.phone.call("voice.start", {"lang": LOCALE, "sample_rate": RATE,
                                                  "client": {"build": "test", "device": self.key}, **data})
        self.sid = r["session_id"]
        return r

    def ms(self):
        return self.sent * 1000 // RATE

    async def stream(self, samples, on_chunk=None) -> float:
        """Release audio in 100 ms messages on the wall clock. Returns the wall
        time its first sample was released."""
        t0 = time.perf_counter()
        wall0 = time.time()
        i = 0
        while i < len(samples):
            due = t0 + i / RATE
            await asyncio.sleep(max(0.0, due - time.perf_counter()))
            chunk = samples[i:i + CHUNK]
            if on_chunk is not None:
                chunk = await on_chunk(i, chunk)
            await self.phone.tell("voice.audio", {"session_id": self.sid, "seq": self.seq,
                                                  "t_client_ms": int(time.time() * 1000),
                                                  "pcm_b64": base64.b64encode(chunk.tobytes()).decode()})
            self.seq += 1
            self.sent += len(chunk)
            i += CHUNK
        return wall0

    async def say(self, fx: dict, on_chunk=None) -> dict:
        """Speak one fixture: its words go on the timeline, its audio on the wire."""
        off = self.ms()
        TIMELINES[self.key].extend((off + s["start_ms"], off + s["end_ms"], s["text"]) for s in fx["spans"])
        wall0 = await self.stream(fx["samples"], on_chunk)
        end = fx.get("speech_end_ms")
        return {"offset_ms": off, "wall0": wall0,
                "speech_end_wall": None if end is None else wall0 + end / 1000}

    async def quiet(self, seconds: float):
        await self.stream(array.array("h", bytes(int(RATE * seconds) * 2)))


def silence(seconds):
    return array.array("h", bytes(int(RATE * seconds) * 2))


def norm(text):
    # Turkish casing only for Turkish: an English "I" is not a dotless i.
    return " ".join(bench.normalize_tr(text if LANG == "tr" else text.lower()))


def no_stale_audio(events: list[dict]) -> str | None:
    """None, or what broke the rule: no piece of a turn after that turn was
    cancelled or after a newer turn's first event, and ids never go back."""
    newest, dead = 0, set()
    for e in events:
        tid = e["data"].get("turn_id", 0)
        if e["event"] == "voice.say":
            if tid in dead:
                return f"say of cancelled turn {tid}: {e['data'].get('text')!r}"
            if tid < newest:
                return f"say of turn {tid} after turn {newest} began: {e['data'].get('text')!r}"
        if e["event"] == "voice.cancel":
            dead.add(tid)
        newest = max(newest, tid)
    return None


# ── the daemon ───────────────────────────────────────────────────────────────
E2E_ACCOUNT = "claude-voice-e2e"
SLOW_START = [0.0]                    # seconds the general call's "start work" takes, set by a test


class SlowHub(voice.Hub):
    async def start_work(self, project, instruction):
        await asyncio.sleep(SLOW_START[0])
        return await super().start_work(project, instruction)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def daemon(real: bool, account_home: str | None, agent_home: str | None = None, engine: str | None = None):
    """`agent_home`: chats run a real Claude agent on that existing account
    (`E2E_ACCOUNT`) instead of the scripted demo; only the end-to-end run asks."""
    import uvicorn
    from divan.server import Server
    projects = TMP / "projects"
    (projects / "app").mkdir(parents=True, exist_ok=True)
    (projects / "app" / "README.md").write_text("# Sample app\n\nA small exmaple project.\n")
    cfg = Config.load()
    cfg.bind = ["127.0.0.1"]
    cfg.allowed_roots = [str(projects)]
    cfg.auto_update = False
    cfg.demo = agent_home is None             # chats run the scripted demo agent, never a CLI
    if agent_home:
        cfg.accounts = {E2E_ACCOUNT: {"provider": "claude", "label": "voice e2e",
                                      "home": os.path.expanduser(agent_home)}}
    _, token = cfg.add_device("test")
    port = free_port()
    srv = Server(cfg)
    if engine:
        from llm_latency import STATE
        from divan import engine_client
        engine_client.set_client(engine_client.EngineClient(engine))

        def local(s, d):
            # The proof's synthetic state, so the timings compare with proof.json.
            # Requests go to the scripted CLI layer: the CLI is not what this
            # measures, and it is not run against a real account from a test.
            return voice.LocalBrain(lambda: (STATE, []), lambda: None, lambda: Scripted("act", s.chat_id),
                                    chat_id=s.chat_id)
        srv.voice = voice.Hub(srv, brain_factory=local)
    elif real:
        from llm_latency import STATE
        home = os.path.expanduser(account_home)

        def brain(s, d):
            # The proof's synthetic state, so the timings compare with proof.json.
            return voice.FastLayer(lambda: (STATE, []), lambda: (home, {}), chat_id=s.chat_id)
        srv.voice = voice.Hub(srv, brain_factory=brain)
    else:
        def rec(s, d):
            c = s.client
            return Replay(c.get("device", ""), c.get("mode", ""))

        def brain(s, d):
            return Scripted(s.client.get("mode", "talk"), s.chat_id)
        srv.voice = SlowHub(srv, recognizer_factory=rec, brain_factory=brain)
    uc = uvicorn.Config(srv.app, host="127.0.0.1", port=port, log_level="warning",
                        ws_ping_interval=None, ws_ping_timeout=None)
    server = uvicorn.Server(uc)
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.05)
    return srv, server, task, port, token, projects


async def connect(port, token):
    # A long open timeout: on a loaded Mac (the ticket runner sits in the
    # background band) the first handshake has taken longer than the default 10 s.
    ws = await websockets.connect(f"ws://127.0.0.1:{port}/ws?token={token}", max_size=8 * 1024 * 1024,
                                  open_timeout=60)
    phone = Phone(ws)
    await phone.call("hello", {"device_name": "test", "lang": LANG})
    return phone


# ── 1 · the replay: every scenario, at once ──────────────────────────────────
SPEECH = ["short-greeting", "short-status", "long-request", "pause-500", "pause-1000", "pause-1500",
          "pause-2000", "two-pauses", "correction", "correction-pause", "tech-names", "tech-agents"]


async def replay(port, token, fx: dict) -> None:
    print("replay: every scenario, in parallel sessions (one phone each)")
    callers = {}
    for sid in SPEECH + ["silence"]:
        c = Caller(await connect(port, token), f"replay-{sid}")
        await c.start()
        callers[sid] = c
    await asyncio.gather(*(c.say(fx[sid]) for sid, c in callers.items()))
    await asyncio.gather(*(c.quiet(1.0) for c in callers.values()))
    for sid in SPEECH:
        phone = callers[sid].phone
        ev = phone.voice(callers[sid].sid)
        turns = [e for e in ev if e["event"] == "voice.turn"]
        texts = [norm(e["data"]["committed_text"]) for e in turns]
        check(len(turns) == 1 and texts[0] == norm(fx[sid]["reference"]),
              f"{sid}: one committed turn with every word", f"{texts}")
        says = [e for e in ev if e["event"] == "voice.say"]
        check(bool(turns) and any(e["data"]["turn_id"] == turns[0]["data"]["turn_id"] and e["data"]["text"]
                                  for e in says),
              f"{sid}: answered under the committed turn's id")
        bad = no_stale_audio(ev)
        check(bad is None, f"{sid}: no piece of an old or cancelled turn", bad or "")
    multi = [s for s in ("pause-1000", "pause-1500", "two-pauses")
             if not any(e["event"] == "voice.cancel" for e in callers[s].phone.voice(callers[s].sid))]
    check(multi == ["pause-1000", "pause-1500", "two-pauses"],
          "a pause after a joining word starts no reply at all", str(multi))
    for sid in ("pause-2000", "correction-pause"):
        ev = callers[sid].phone.voice(callers[sid].sid)
        cancels = [e["data"]["reason"] for e in ev if e["event"] == "voice.cancel"]
        check(cancels == ["resumed"], f"{sid}: the early reply is cancelled when speech resumes", str(cancels))
    ev = callers["silence"].phone.voice(callers["silence"].sid)
    check(not [e for e in ev if e["event"] in ("voice.transcript", "voice.turn", "voice.say")],
          "silence: no transcript, no turn, nothing said",
          str([e["event"] for e in ev if e["event"] != "voice.state"]))
    for c in callers.values():
        await c.phone.call("voice.stop", {"session_id": c.sid})
        c.phone.reader.cancel()
        await c.phone.ws.close()


# ── 2 · barge-in ─────────────────────────────────────────────────────────────
async def barge(phone: Phone, fx: dict) -> None:
    print("barge-in: the caller cuts into a long answer")
    c = Caller(phone, "barge")
    await c.start(client={"build": "test", "device": "barge", "mode": "slow"})
    await c.say(fx["short-status"])
    first = await phone.until(lambda e: e["event"] == "voice.say" and e["data"]["session_id"] == c.sid,
                              10, "the first piece")
    old = first["data"]["turn_id"]
    await phone.tell("voice.playback", {"session_id": c.sid, "turn_id": old, "piece": 0, "state": "started",
                                        "played_ms": 0, "t_client_ms": int(time.time() * 1000)})
    bfx = fx["barge-in"]
    echo = bench.read_wav(bfx["dir"] / "barge-in.assistant.wav")
    gain = 10 ** (bfx["echo_db"] / 20)
    state = {"run": 0, "barged_at": None}

    async def phone_side(i, chunk):
        # The phone's own detector (plan §4): over the echo, 120 ms. Once it
        # has fired the player is stopped, so the microphone hears no answer.
        if state["barged_at"] is not None:
            return array.array("h", (max(-32768, min(32767, int(v - gain * (echo[i + k] if i + k < len(echo) else 0))))
                                     for k, v in enumerate(chunk)))
        for f in range(0, len(chunk) - 319, 320):
            if bench.frame_db(chunk[f:f + 320])[0] >= voice.BARGE_DB:
                state["run"] += 1
                if state["run"] * 20 >= voice.BARGE_MIN_MS:
                    state["barged_at"] = time.time()
                    await phone.tell("voice.barge", {"session_id": c.sid, "turn_id": old,
                                                     "played_ms": 1500, "t_client_ms": int(time.time() * 1000)})
                    break
            else:
                state["run"] = 0
        return chunk

    info = await c.say(bfx, phone_side)
    await c.quiet(1.0)
    ev = phone.voice(c.sid)
    check(state["barged_at"] is not None and state["barged_at"] - info["wall0"] > bfx["spans"][0]["start_ms"] / 1000,
          "the phone-side detector fires on the caller, not on the echo before them")
    cancel = [e for e in ev if e["event"] == "voice.cancel" and e["data"]["turn_id"] == old]
    check(bool(cancel) and cancel[0]["data"]["reason"] == "barge", "the answer is cancelled as a barge-in",
          str([e["data"] for e in cancel]))
    late = [e for e in ev if e["event"] == "voice.say" and e["data"]["turn_id"] == old
            and e["_at"] > (cancel[0]["_at"] if cancel else 0)]
    check(not late, "and none of it is sent after the cancel", str([e["data"]["text"] for e in late]))
    turns = [e for e in ev if e["event"] == "voice.turn"]
    check(len(turns) == 2 and norm(turns[1]["data"]["committed_text"]) == norm(bfx["reference"])
          and turns[1]["data"]["turn_id"] > old,
          "the cut-in becomes the next turn, under a newer id", str([e["data"] for e in turns]))
    check(no_stale_audio(ev) is None, "no piece of an old or cancelled turn", no_stale_audio(ev) or "")
    await phone.call("voice.stop", {"session_id": c.sid})


# ── 3 · the bridge into the real chats ───────────────────────────────────────
async def chat_bridge(phone: Phone, fx: dict, projects: Path) -> None:
    print("a chat call: a request goes to the chat once; questions do not wait for it")
    chat = await phone.call("chat.create", {"provider": "claude", "cwd": str(projects / "app")})
    cid = chat["id"]
    before = {c["id"] for c in (await phone.call("chat.list", {}))["chats"]}
    c = Caller(phone, "chat")
    await c.start(chat_id=cid, client={"build": "test", "device": "chat", "mode": "act"})
    await phone.tell("voice.ready", {"session_id": c.sid, "t_client_ms": int(time.time() * 1000)})
    await c.say(fx["correction-pause"])
    turn = await phone.until(lambda e: e["event"] == "voice.turn" and e["data"]["session_id"] == c.sid, 15,
                             "the committed request")
    check(turn["data"]["routed"] == f"chat:{cid}", "the committed request is routed to this chat",
          turn["data"]["routed"])
    question = await phone.until(lambda e: e["event"] == "voice.say" and e["data"]["session_id"] == c.sid
                                 and e["data"]["kind"] == "question", 20, "the approval, asked aloud")
    # While the chat waits on its approval, an ordinary question is answered.
    asked = await c.say(fx["short-status"])
    answer = await phone.until(lambda e: e["event"] == "voice.say" and e["data"]["session_id"] == c.sid
                               and e["data"]["kind"] == "reply" and e["_at"] > asked["speech_end_wall"],
                               10, "the answer to a status question")
    waiting = (await phone.call("chat.get", {"chat_id": cid}))["chat"]["status"]
    check(waiting == "awaiting_approval" and answer["_at"] - asked["speech_end_wall"] < 2.5,
          "a status question is answered while the chat is still waiting on its approval",
          f"status={waiting} after {answer['_at'] - asked['speech_end_wall']:.2f}s")
    req = next(e for e in phone.events if e["event"] == "approval.request" and e["chat_id"] == cid)
    check(question["_at"] >= req["_at"], "the spoken question follows the real approval request")
    await phone.call("approval.respond", {"chat_id": cid, "request_id": req["data"]["request_id"],
                                          "decision": "allow"})
    done = await phone.until(lambda e: e["event"] == "turn.done" and e["chat_id"] == cid, 20, "turn.done")
    spoken = await phone.until(lambda e: e["event"] == "voice.say" and e["data"]["session_id"] == c.sid
                               and e["data"]["kind"] == "reply" and e["_at"] >= done["_at"], 10,
                               "the finished turn, spoken")
    await c.quiet(0.5)
    ev = phone.voice(c.sid)
    progress = [e for e in ev if e["event"] == "voice.say" and e["data"]["kind"] == "progress"]
    check(len(progress) == 1 and progress[0]["data"]["text"] == LINES["tool"]["Bash"],
          "one progress line, from the agent's real tool call", str([e["data"]["text"] for e in progress]))
    before_done = [e for e in ev if e["event"] == "voice.say" and e["_at"] < done["_at"]
                   and "README" in e["data"]["text"]]
    check(not before_done and "README" in spoken["data"]["text"],
          "completion is spoken only after turn.done, in the agent's own words", spoken["data"]["text"])
    events = (await phone.call("chat.get", {"chat_id": cid}))["events"]
    users = [e["data"]["text"] for e in events if e["event"] == "message.user"]
    check(len(users) == 1 and norm(users[0]) == norm(fx["correction-pause"]["reference"]),
          "the chat received the whole corrected request exactly once, never its first half", str(users))
    after = (await phone.call("chat.get", {"chat_id": cid}))["chat"]
    check(all(after[k] == chat[k] for k in ("provider", "account_id", "perm_mode", "model")),
          "on the chat's own provider, account and permission mode",
          str({k: (chat[k], after[k]) for k in ("provider", "account_id", "perm_mode")}))
    now = {c2["id"] for c2 in (await phone.call("chat.list", {}))["chats"]}
    check(now == before, "and no other chat was made", str(now - before))
    states = [e["data"]["state"] for e in ev if e["event"] == "voice.state" and e["_at"] < done["_at"]]
    check("working" in states, "while the chat works the session says it is working", str(states))
    check(no_stale_audio(ev) is None, "no piece of an old or cancelled turn", no_stale_audio(ev) or "")
    await phone.call("voice.stop", {"session_id": c.sid})

    print("the general call: a request starts work in a project, once")
    g = Caller(phone, "general")
    await g.start(client={"build": "test", "device": "general", "mode": "act"})
    await g.say(fx["long-request"])
    turn = await phone.until(lambda e: e["event"] == "voice.turn" and e["data"]["session_id"] == g.sid, 15,
                             "the committed request")
    made = [x for x in (await phone.call("chat.list", {}))["chats"] if x["id"] not in now]
    check(len(made) == 1 and turn["data"]["routed"] == f"new:{made[0]['id']}" and made[0]["cwd"].endswith("/app"),
          "one new chat in the project, and the turn says so", f"{turn['data']['routed']} {len(made)}")
    if made:
        events = (await phone.call("chat.get", {"chat_id": made[0]["id"]}))["events"]
        users = [e["data"]["text"] for e in events if e["event"] == "message.user"]
        check(len(users) == 1 and norm(users[0]) == norm(fx["long-request"]["reference"]),
              "carrying the instruction once", str(users))
    said = [e["data"]["text"] for e in phone.voice(g.sid, "voice.say") if e["data"]["turn_id"] == turn["data"]["turn_id"]]
    check(said and said[-1] == LINES["started"].format(where="app"),
          "and what is said is the bridge's own line, after it happened", str(said))
    await phone.call("voice.stop", {"session_id": g.sid})


# ── 4 · acknowledgements ─────────────────────────────────────────────────────
async def acks(phone: Phone, fx: dict) -> None:
    print("acknowledgements: only while a slow action runs, never repeated, never over the caller")
    SLOW_START[0] = 2.5
    try:
        c = Caller(phone, "ack")
        await c.start(client={"build": "test", "device": "ack", "mode": "act"})
        await phone.tell("voice.ready", {"session_id": c.sid, "t_client_ms": int(time.time() * 1000)})
        for sid in ("long-request", "tech-names"):
            await c.say(fx[sid])
            await c.quiet(3.0)
        says = [e["data"] for e in phone.voice(c.sid, "voice.say") if e["data"]["text"]]
        turns = sorted({d["turn_id"] for d in says})
        per = [[(d["kind"], d["text"]) for d in says if d["turn_id"] == t] for t in turns]
        check(len(per) == 2 and all(len(p) == 2 and p[0][0] == "ack"
                                       and p[1][1] == LINES["started"].format(where="app") for p in per),
              "a slow action gets one acknowledgement, then the bridge's own line", str(per))
        check(len(per) == 2 and per[0][0][1] != per[1][0][1], "the next acknowledgement is a different line",
              str([p[0] for p in per]))
        await phone.call("voice.stop", {"session_id": c.sid})

        c = Caller(phone, "ack-over")
        await c.start(client={"build": "test", "device": "ack-over", "mode": "act"})
        await phone.tell("voice.ready", {"session_id": c.sid, "t_client_ms": int(time.time() * 1000)})
        await c.say(fx["long-request"])           # the commit is inside its 3 s tail; the ack would be 1.2 s after
        info = await c.say(fx["short-greeting"])
        await c.quiet(3.0)
        start = info["wall0"] + fx["short-greeting"]["spans"][0]["start_ms"] / 1000
        over = [e["data"]["text"] for e in phone.voice(c.sid, "voice.say")
                if e["data"]["kind"] == "ack" and start <= e["_at"] <= info["speech_end_wall"] + 0.7]
        check(not over, "no acknowledgement is said while the caller is talking again", str(over))
        await phone.call("voice.stop", {"session_id": c.sid})

        # The CLI layer's way: the intent only after its tool call, the stream
        # open 3.5 s longer for the model's turn after it. The "OK" covers that
        # wait rather than coming after it.
        SLOW_START[0] = 0.0
        c = Caller(phone, "ack-cli")
        await c.start(client={"build": "test", "device": "ack-cli", "mode": "act-slow"})
        await phone.tell("voice.ready", {"session_id": c.sid, "t_client_ms": int(time.time() * 1000)})
        await c.say(fx["long-request"])
        quiet = asyncio.create_task(c.quiet(6.0))
        ack = await phone.until(lambda e: e["event"] == "voice.say" and e["data"]["session_id"] == c.sid
                                and e["data"]["kind"] == "ack", 10, "an acknowledgement")
        d = ack["data"]
        for state in ("started", "done"):
            await phone.tell("voice.playback", {"session_id": c.sid, "turn_id": d["turn_id"], "piece": d["piece"],
                                                "state": state, "played_ms": 400, "t_client_ms": 0})
        await quiet
        says = [e for e in phone.voice(c.sid, "voice.say") if e["data"]["text"] and e["data"]["turn_id"] == d["turn_id"]]
        result = [e for e in says if e["data"]["text"] == LINES["started"].format(where="app")]
        check(len(says) == 2 and says[0] is ack and result and result[0]["_at"] - ack["_at"] >= 1.5,
              "a request the CLI layer takes its time over is acknowledged from the commit, before its result",
              str([(e["data"]["kind"], e["data"]["text"], round(e["_at"] - ack["_at"], 2)) for e in says]))
        states = [e["data"]["state"] for e in phone.voice(c.sid, "voice.state") if e["_at"] > ack["_at"]]
        check(states[:2] == ["speaking", "thinking"] or states[:1] == ["thinking"],
              "once the acknowledgement has been played the call is thinking again, not speaking", str(states))
        await phone.call("voice.stop", {"session_id": c.sid})
    finally:
        SLOW_START[0] = 0.0


# ── 5 · errors and reconnecting ──────────────────────────────────────────────
async def errors(phone: Phone, fx: dict, port, token) -> None:
    print("errors: bounded, and said")
    for mode, code, line in (("stt-fail", voice.E_STT, "unheard"), ("brain-fail", voice.E_REPLY, "no_reply")):
        c = Caller(phone, f"err-{mode}")
        await c.start(client={"build": "test", "device": f"err-{mode}", "mode": mode})
        await c.say(fx["short-greeting"])
        ev = phone.voice(c.sid)
        errs = [e["data"]["code"] for e in ev if e["event"] == "voice.error"]
        said = [e["data"]["text"] for e in ev if e["event"] == "voice.say"]
        states = [e["data"]["state"] for e in ev if e["event"] == "voice.state"]
        check(errs and set(errs) == {code} and LINES[line] in said and states[-1] == "listening",
              f"{mode}: {code}, a spoken notice and back to listening", f"{errs} {said} {states}")
        await phone.call("voice.stop", {"session_id": c.sid})

    c = Caller(phone, "late")
    await c.start(client={"build": "test", "device": "late", "mode": "late"})
    await c.say(fx["short-greeting"])
    await c.quiet(3.0)
    stop = await phone.call("voice.stop", {"session_id": c.sid})
    t = [x["after_speech_end_ms"] for x in stop["turns"] if x["text"]]
    check(len(t) == 1 and t[0]["commit"] < t[0]["first_say"] <= t[0]["final_stt_start"],
          "an answer slower than the commit is not raced by the commit's transcription", str(t))

    c = Caller(phone, "claim")
    await c.start(client={"build": "test", "device": "claim", "mode": "claim"})
    await c.say(fx["short-greeting"])
    said = [e["data"]["text"] for e in phone.voice(c.sid, "voice.say") if e["data"]["text"]]
    check(said == [SCRIPT["claim_kept"]],
          "a reply that claims an action nobody took has that sentence dropped", str(said))
    await phone.call("voice.stop", {"session_id": c.sid})

    c = Caller(phone, "promise")
    await c.start(client={"build": "test", "device": "promise", "mode": "promise"})
    await c.say(fx["short-greeting"])
    said = [e["data"]["text"] for e in phone.voice(c.sid, "voice.say") if e["data"]["text"]]
    check(said == [LINES["offer"]],
          "a reply that was only a dropped promise is not silence: the offer is said instead", str(said))
    await phone.call("voice.stop", {"session_id": c.sid})

    print("reconnecting")
    c = Caller(phone, "drop")
    await c.start(client={"build": "test", "device": "drop", "mode": "slow"})
    await c.say(fx["short-status"])
    first = await phone.until(lambda e: e["event"] == "voice.say" and e["data"]["session_id"] == c.sid, 10, "a piece")
    await phone.ws.close()
    await asyncio.sleep(0.5)
    phone2 = await connect(port, token)
    c.phone = phone2
    r = await c.start(session_id=c.sid)
    check(r.get("resumed") and r["session_id"] == c.sid and r["turn_id"] > first["data"]["turn_id"],
          "a dropped session is resumed under a newer turn id", str(r))
    await c.quiet(1.5)
    old = [e for e in phone2.voice(c.sid, "voice.say") if e["data"]["turn_id"] <= first["data"]["turn_id"]]
    check(not old, "and nothing of the interrupted turn is replayed", str([e["data"]["text"] for e in old]))
    await c.say(fx["short-greeting"])
    turns = phone2.voice(c.sid, "voice.turn")
    check(len(turns) == 1 and norm(turns[0]["data"]["committed_text"]) == norm(fx["short-greeting"]["reference"]),
          "and it goes on hearing turns", str([t["data"] for t in turns]))
    check(not any(e["data"]["text"] == LINES["unheard"] for e in phone2.voice(c.sid, "voice.say")),
          "a turn that was being answered when the line went is not asked for again")
    stop = await phone2.call("voice.stop", {"session_id": c.sid})
    check(stop["ok"] and len(stop["turns"]) >= 1, "voice.stop answers with the session's turn timings")
    try:
        await phone2.call("voice.audio", {"session_id": c.sid, "seq": 0, "pcm_b64": ""})
        check(False, "a stopped session refuses audio")
    except RuntimeError as exc:
        check(voice.E_NO_SESSION in str(exc), "a stopped session refuses audio with its code", str(exc))

    # The line goes in the middle of a sentence: those words never reach
    # anyone, so the resumed call asks for them instead of waiting in silence.
    c = Caller(phone2, "drop-mid")
    await c.start(client={"build": "test", "device": "drop-mid", "mode": "talk"})
    await c.stream(fx["long-request"]["samples"][:RATE * 2])
    await phone2.ws.close()
    await asyncio.sleep(0.5)
    phone3 = await connect(port, token)
    c.phone = phone3
    r = await c.start(session_id=c.sid)
    await c.quiet(1.0)
    said = [(e["data"]["kind"], e["data"]["text"]) for e in phone3.voice(c.sid, "voice.say") if e["data"]["text"]]
    check(r.get("resumed") and said == [("notice", LINES["unheard"])],
          "a dropped line mid-sentence is resumed with a request to say it again", str(said))
    await phone3.call("voice.stop", {"session_id": c.sid})
    phone2.reader.cancel()
    phone3.reader.cancel()
    await phone3.ws.close()


# ── 5b · progress lines while an agent works ─────────────────────────────────
async def progress(srv, port, token) -> None:
    print("progress: heard less often the longer the agent's turn runs, from the start again for the next")
    phone = await connect(port, token)
    c = Caller(phone, "progress")
    await c.start()
    await phone.tell("voice.ready", {"session_id": c.sid, "t_client_ms": int(time.time() * 1000)})
    await asyncio.sleep(0.2)
    s = srv.voice.sessions[c.sid]
    s.watch.add("chat-x")
    tools = iter(["Bash", "Read", "Edit", "Bash", "Read", "Bash", "Edit"])

    async def tool(back: float) -> int:
        """A tool call `back` seconds after the last progress line; how many lines were said by now."""
        s.last_progress = time.time() - back
        s.observe({"chat_id": "chat-x", "event": "tool.use", "data": {"tool": next(tools)}})
        await asyncio.sleep(0.1)
        return len([e for e in phone.voice(c.sid, "voice.say") if e["data"]["kind"] == "progress"])

    got = [await tool(back) for back in (1e9, 21, 21, 41, 41, 59, 61)]
    check(got == [1, 2, 2, 3, 3, 3, 4], "lines 20 s, then 40 s, then 60 s apart", str(got))
    s.observe({"chat_id": "chat-x", "event": "turn.error", "data": {}})
    check("chat-x" not in s.progress_said, "the agent's turn over: the next one starts at 20 s again")
    await phone.call("voice.stop", {"session_id": c.sid})
    phone.reader.cancel()
    await phone.ws.close()


# ── 6 · the fast layer kept warm between calls ───────────────────────────────
async def keep_warm(srv, port, token, fx: dict, projects: Path) -> None:
    print("keeping warm: the next call of the same kind reuses the hung-up call's fast layer")
    hub = srv.voice
    phones = [await connect(port, token) for _ in range(3)]       # one session per socket
    phone, phone2, phone3 = phones
    hub.keep_warm, keep = True, voice.KEEP_WARM_S
    try:
        a = Caller(phone, "warm-a")
        await a.start()
        await a.say(fx["short-greeting"])
        await phone.call("voice.stop", {"session_id": a.sid})
        first = hub.parked[hub._kind(None, False)][0]
        b = Caller(phone, "warm-b")
        await b.start()
        info = await b.say(fx["short-greeting"])
        said = [e for e in phone.voice(b.sid, "voice.say") if e["data"]["text"] and e["_at"] > info["wall0"]]
        check(hub.sessions[b.sid].brain is first and first.closes == 0 and said and len(first.asked) == 2,
              "the next general call answers on the same, still open fast layer", f"{first.closes} {len(first.asked)}")
        c = Caller(phone2, "warm-c")
        await c.start()
        check(hub.sessions[c.sid].brain is not first, "a call made while it is in use gets its own")
        chat = await phone.call("chat.create", {"provider": "claude", "cwd": str(projects / "app")})
        d = Caller(phone3, "warm-d")
        await d.start(chat_id=chat["id"])
        check(hub.sessions[d.sid].brain is not first, "a chat call never takes the general call's")
        other = hub.sessions[c.sid].brain
        for x in (b, c, d):
            await x.phone.call("voice.stop", {"session_id": x.sid})
        check(hub.parked[hub._kind(None, False)][0] is first and other.closes == 1
              and hub.parked[hub._kind(chat["id"], False)][0].closes == 0,
              "one is kept per kind of call, a second of the same kind is closed",
              f"{[k for k in hub.parked]} {other.closes}")
        voice.KEEP_WARM_S = 0.2
        await asyncio.sleep(0.4)
        hub._expire()
        await asyncio.sleep(0.1)
        check(not hub.parked and first.closes == 1, "and after the keep-warm window it is closed", str(hub.parked))
    finally:
        hub.keep_warm, voice.KEEP_WARM_S = False, keep
        for p in phones:
            p.reader.cancel()
            await p.ws.close()


# ── the measured run ─────────────────────────────────────────────────────────
MEASURED = ["short-greeting", "short-status", "long-request", "pause-500", "pause-1000", "pause-1500",
            "pause-2000", "two-pauses", "correction", "correction-pause", "tech-agents", "silence"]


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else None


async def log_line(port, token, fx: dict) -> None:
    """What a call leaves in the log: enough to tell a phone that sends nothing
    from one that plays nothing, and none of the words."""
    print("the log: one line at the start of a call and one at its end")
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda r: lines.append(r.getMessage())          # type: ignore[method-assign]
    logger = logging.getLogger("rac.voice")
    level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        phone = await connect(port, token)
        c = Caller(phone, "log-line")
        await c.start(client={"build": "9; rm", "device": "log-line"})
        await phone.tell("voice.playback", {"session_id": c.sid, "turn_id": 0, "piece": 0, "state": "started"})
        await c.say(fx["short-status"])
        await phone.until(lambda e: e["event"] == "voice.turn" and e["data"]["session_id"] == c.sid, what="turn")
        await phone.call("voice.stop", {"session_id": c.sid})
        dead = Caller(phone, "log-dead")
        await dead.start()
        odd = Caller(phone, "log-odd")
        try:
            r = await phone.call("voice.start", {"lang": LOCALE, "sample_rate": RATE, "client": "a string"})
            odd.sid = r["session_id"]
        except RuntimeError as exc:
            check(False, "a client that is not an object does not break the call", str(exc))
        else:
            check(bool(odd.sid), "a client that is not an object does not break the call")
            await phone.call("voice.stop", {"session_id": odd.sid})
            await dead.start()
        await phone.call("voice.stop", {"session_id": dead.sid})
        phone.reader.cancel()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    mine = [x for x in lines if c.sid in x]
    check(any("started for test, build 9rm, general call" in x for x in mine), "the start is logged, with the build", str(mine))
    over = next((x for x in mine if ": over: " in x), "")
    check("1 turn(s)" in over and "playback started=1" in over and " 0 audio" not in over and "0 missing" in over,
          "the end is logged, with what arrived and what was played", over)
    check(not any(norm(fx["short-status"]["reference"]) in norm(x) for x in mine), "none of the words are", str(mine))
    quiet = next((x for x in lines if dead.sid in x and ": over: " in x), "")
    check("0 audio message(s)" in quiet and "playback none" in quiet, "a call that sent nothing and played nothing says so", quiet)


async def recording(srv, port, token, fx: dict) -> None:
    """`voice_record`: nothing is kept without it, and with it a call is kept whole."""
    import stat
    import wave
    from divan.config import CONFIG_DIR, CONFIG_PATH
    print("recording a call")
    root = CONFIG_DIR / "call-recordings"
    phone = await connect(port, token)

    async def call(device: str) -> str:
        c = Caller(phone, device)
        await c.start()
        await c.say(fx["short-status"])
        await phone.until(lambda e: e["event"] == "voice.turn" and e["data"]["session_id"] == c.sid, what="turn")
        await phone.call("voice.stop", {"session_id": c.sid})
        return c.sid

    await call("rec-off")
    check(not root.exists(), "with the switch off nothing is kept")
    srv.cfg.save()
    text = CONFIG_PATH.read_text()
    CONFIG_PATH.write_text(text.replace("voice_record = false", "voice_record = true"))
    sid = await call("rec-on")
    kept = list(root.iterdir()) if root.exists() else []
    check([d.name.endswith(sid) for d in kept] == [True], "switched on in the file, the next call is kept", str(kept))
    if len(kept) == 1:
        with wave.open(str(kept[0] / "audio.wav")) as w:
            secs, rate = w.getnframes() / w.getframerate(), w.getframerate()
        lines = [json.loads(x) for x in (kept[0] / "events.jsonl").read_text().splitlines()]
        turn = next((x for x in lines if x["kind"] == "turn"), {})
        check(rate == RATE and secs > 1, "its audio plays, at the call's rate", f"{secs:.1f} s at {rate}")
        check(norm(turn.get("text", "")) == norm(fx["short-status"]["reference"]) and "fast" in turn and "intents" in turn
              and any(x["kind"] == "voice.say" for x in lines), "its turn has both transcripts, and what was said", str(turn))
        check(all(stat.S_IMODE(p.stat().st_mode) == m for p, m in ((root, 0o700), (kept[0], 0o700),
                  (kept[0] / "audio.wav", 0o600), (kept[0] / "events.jsonl", 0o600))), "only this user can read it")
    root.rename(root.with_name("call-recordings-kept"))
    root.write_text("in the way")
    await call("rec-broken")
    check(True, "a folder that cannot be made does not break the call")
    root.unlink()
    CONFIG_PATH.write_text(CONFIG_PATH.read_text().replace("voice_record = true", "voice_record = false"))
    await call("rec-off-again")
    check(not root.exists(), "switched off in the file, the next call is not kept")
    srv.cfg.voice_record = True
    good = CONFIG_PATH.read_text()
    CONFIG_PATH.write_text(good.replace("voice_record = false", "voice_record = False"))
    await call("rec-typo")
    check(not root.exists() and not srv.cfg.voice_record, "a file that cannot be read is an off, and stays one when it is saved over")
    CONFIG_PATH.write_text(good)
    phone.reader.cancel()


async def engine_hello() -> dict:
    from divan import engine_client
    return await engine_client.client().hello()


async def measured(phone: Phone, fx: dict, rounds: int, out: Path, engine: str | None = None) -> None:
    from divan import transcribe
    print(f"measured: real whisper ({voice.FAST_STT_MODEL} / {transcribe.MODEL}) and the real fast layer"
          + (f" on the shared engine ({engine})" if engine else ""))
    c = Caller(phone, "real")
    await c.start()
    await c.quiet(6.0)                         # the greeting: both models load, the CLI warms
    await c.say(fx["short-greeting"])          # one turn nobody measures, as in the proof
    await c.quiet(4.0)
    rows = []
    for r in range(rounds):
        for sid in MEASURED:
            n0 = len(phone.events)
            info = await c.say(fx[sid])
            lo, hi = info["offset_ms"], info["offset_ms"] + fx[sid]["duration_ms"]
            mine = lambda e: (e["event"] == "voice.turn" and e["data"]["session_id"] == c.sid  # noqa: E731
                              and lo <= e["data"]["t_speech_end_ms"] <= hi)
            if fx[sid]["reference"]:
                try:
                    await phone.until(mine, 15, f"the turn of {sid}")
                except TimeoutError:
                    pass
            await c.quiet(1.0)
            ev = [e for e in phone.events[n0:] if e["event"].startswith("voice.")]
            end = info["speech_end_wall"]
            rel = lambda e: None if (e is None or end is None) else int((e["_at"] - end) * 1000)  # noqa: E731
            # Attributed by where the turn's speech ended on the session's
            # timeline, not by when it arrived: a slow turn lands after the next
            # fixture has started.
            turns = [e for e in phone.events if mine(e)]
            tid = turns[-1]["data"]["turn_id"] if turns else None
            says = [e for e in phone.events if e["event"] == "voice.say" and e["data"]["session_id"] == c.sid
                    and e["data"]["turn_id"] == tid and e["data"]["text"]]
            partial = [e for e in phone.events if e["event"] == "voice.transcript" and not e["data"]["final"]
                       and e["data"]["session_id"] == c.sid and e["data"]["turn_id"] == tid]
            row = {"id": sid, "round": r, "reference": fx[sid]["reference"],
                   "turns": len(turns), "committed": turns[-1]["data"]["committed_text"] if turns else "",
                   "routed": turns[-1]["data"]["routed"] if turns else None,
                   "fast_transcript": partial[-1]["data"]["text"] if partial else "",
                   "cancels": [e["data"]["reason"] for e in ev if e["event"] == "voice.cancel"],
                   "said": " ".join(e["data"]["text"] for e in says),
                   "first_piece": says[0]["data"]["text"] if says else None,
                   "after_speech_end_ms": {"fast_transcript": rel(partial[-1] if partial else None),
                                           "first_say": rel(says[0] if says else None),
                                           "commit": rel(turns[-1] if turns else None)},
                   "errors": [e["data"] for e in ev if e["event"] == "voice.error"]}
            row["wer_committed"] = bench.wer(row["reference"], row["committed"]) if row["reference"] else None
            row["wer_fast"] = bench.wer(row["reference"], row["fast_transcript"]) if row["reference"] else None
            rows.append(row)
            s = row["after_speech_end_ms"]
            print(f"  {sid:<17} first say {s['first_say']} ms  fast stt {s['fast_transcript']}  turn {s['commit']}"
                  f"  turns {row['turns']} cancels {row['cancels']}  said: {row['said'][:50]}")
    stop = await phone.call("voice.stop", {"session_id": c.sid})
    speech = [x for x in rows if x["reference"]]
    first = [x["after_speech_end_ms"]["first_say"] for x in speech if x["after_speech_end_ms"]["first_say"] is not None]
    stage = lambda k: statistics.median([x["after_speech_end_ms"][k] for x in speech  # noqa: E731
                                         if x["after_speech_end_ms"][k] is not None])
    daemon_stages = {}
    for k in ("soft_end", "fast_stt", "first_token", "first_say", "commit", "final_stt"):
        vals = [t["after_speech_end_ms"][k] for t in stop["turns"] if t["text"] and t["after_speech_end_ms"].get(k) is not None]
        daemon_stages[k] = statistics.median(vals) if vals else None
    # The measurements are not committed (they quote the Turkish calls); a checkout without them has no baseline.
    proof_path = ROOT.parent / "docs" / "voice-bench" / "proof.json"
    proof = json.loads(proof_path.read_text())["summary"] if proof_path.exists() else None
    summary = {
        "turns": len(speech),
        "first_say_after_speech_end_ms": {"median": statistics.median(first) if first else None,
                                          "p95": pct(first, 0.95), "n": len(first)},
        "client_stage_medians_ms": {k: stage(k) for k in ("fast_transcript", "first_say", "commit")},
        "daemon_stage_medians_ms": daemon_stages,
        "pooled_wer_committed": bench.pooled_wer([(x["reference"], x["committed"]) for x in speech]),
        "pooled_wer_fast": bench.pooled_wer([(x["reference"], x["fast_transcript"]) for x in speech]),
        "segmentation_ok": sum(1 for x in speech if x["turns"] == 1),
        "silence_turns": sum(x["turns"] for x in rows if x["id"] == "silence"),
        "silence_events": sum(1 for x in rows if x["id"] == "silence" and (x["said"] or x["fast_transcript"])),
        "errors": sum(len(x["errors"]) for x in rows),
        "baseline_proof": {"first_clause_text_median_ms": proof["stage_medians_after_speech_end_ms"]["llm_first_clause"],
                           "first_audio_median_ms": proof["first_audio_after_speech_end_ms"]["median"],
                           "first_audio_p95_ms": proof["first_audio_after_speech_end_ms"]["p95"]} if proof else None,
        "models": {"fast_stt": voice.FAST_STT_MODEL, "final_stt": transcribe.MODEL,
                   "fast_layer": (f"engine {(await engine_hello())['llm']}" if engine
                                  else voice.MODEL_ALIASES.get(voice.FAST_MODEL, voice.FAST_MODEL))},
        "where": "first_say is the arrival of the first voice.say on a loopback socket; no phone, no EMA",
    }
    out.write_text(json.dumps({"generated": time.strftime("%Y-%m-%d %H:%M"), "summary": summary, "rows": rows,
                               "daemon_turns": stop["turns"]}, ensure_ascii=False, indent=1))
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    check(summary["segmentation_ok"] == len(speech), "every speech turn committed once, whole",
          str([(x["id"], x["turns"]) for x in speech if x["turns"] != 1]))
    check(summary["silence_turns"] == 0, "silence makes no turn")
    check(no_stale_audio(phone.voice(c.sid)) is None, "no piece of an old or cancelled turn",
          no_stale_audio(phone.voice(c.sid)) or "")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--account-home")
    ap.add_argument("--engine", help="with --real: the shared voice engine's socket instead of the CLI layer")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--fixtures", default="/tmp/divan-voice-bench/fixtures")
    ap.add_argument("--synthetic", action="store_true", help="level-only audio, as CI without `say` gets")
    ap.add_argument("--out", default=str(ROOT.parent / "docs" / "voice-bench" / "voice-session.json"))
    a = ap.parse_args()
    fx = fixtures(Path(a.fixtures), a.synthetic)
    print("pieces and claims")
    check(voice.cut("Right now two chats are running, one is waiting. The other", True)
          == ("Right now two chats are running,", "one is waiting. The other"),
          "the first piece is the first clause of three words or more")
    check(voice.cut("one is waiting, the other is idle. Last", False) == ("one is waiting, the other is idle.", "Last"),
          "later pieces are whole sentences")
    check(voice.cut("Total 3,5", True) == (None, "Total 3,5"), "a mark with no space after it is not an end yet")
    check(all(voice.claims_action(t) for t in ("I've sent it.", "I ran the tests.", "I'll check it."))
          and not any(voice.claims_action(t) for t in ("It is running the tests.", "Are the tests done?")),
          "the fast layer's own claims of having acted are recognised, statuses are not")
    if LANG == "tr":
        for text, first, want in TR["cut"]:
            check(voice.cut(text, first) == tuple(want), f"a Turkish piece is cut where it ends: {text}")
        check(all(voice.claims_action(t) for t in TR["claims"])
              and not any(voice.claims_action(t) for t in TR["not_claims"]),
              "the same in Turkish, and in English verbs made Turkish")
        check(all(voice.is_request(t) for t in TR["requests"])
              and not any(voice.is_request(t) for t in TR["not_requests"]),
              "on a chat call a plain Turkish request is recognised as one, a question is not")
    check(voice.HANGING == bench.HANGING and (voice.REPLY_MS, voice.UNFINISHED_MS, voice.COMMIT_MS)
          == (bench.Plan().reply_ms, bench.Plan().unfinished_ms, bench.Plan().commit_ms),
          "the daemon's turn rule is the one the bench measured")
    srv, server, task, port, token, projects = await daemon(a.real, a.account_home,
                                                            engine=a.engine if a.real else None)
    try:
        phone = await connect(port, token)
        if a.real:
            if not a.account_home and not a.engine:
                raise SystemExit("--real needs --account-home or --engine")
            if LANG != "tr":
                raise SystemExit("--real measures the Turkish calls and needs the language pack")
            await measured(phone, fx, a.rounds, Path(a.out), a.engine)
        else:
            await log_line(port, token, fx)
            await recording(srv, port, token, fx)
            await replay(port, token, fx)
            await barge(phone, fx)
            await chat_bridge(phone, fx, projects)
            await acks(phone, fx)
            await errors(phone, fx, port, token)
            await progress(srv, port, token)
            await keep_warm(srv, port, token, fx, projects)
        check(not phone.replies or all(m["type"] == "error" for m in phone.replies),
              "audio, playback and barge-in messages get no receipts", str(phone.replies[:2]))
        phone.reader.cancel()
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 15)
    if failures:
        print(f"\n{len(failures)} failed")
        sys.exit(1)
    shutil.rmtree(TMP, ignore_errors=True)
    print("\nall passed")


if __name__ == "__main__":
    asyncio.run(main())
