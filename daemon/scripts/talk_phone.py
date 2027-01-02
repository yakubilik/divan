#!/usr/bin/env python3
"""A phone that is not a phone: makes a call to a daemon from recordings.

    python scripts/talk_phone.py --port 8791 --token TOKEN --lang tr say1.wav say2.wav

It speaks `/talk` exactly as the app's native module does (docs/PROTOCOL.md):
sends 16 kHz mono recordings as 20 ms Opus frames in real time, and plays what
comes back through the same small buffer the phone has, in simulated time. So
it measures what the phone measures: for every answer, the milliseconds from
the caller's last word to the first sound out of the speaker, and every moment
the speaker would have run dry mid-sentence.

Importable: `Phone` is what the call tests drive. Nothing is played aloud;
`--save DIR` writes what the caller would have heard as WAV files.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.talk import codec, wire  # noqa: E402

PREBUFFER_MS, PREBUFFER_MAX_MS = 40, 250   # what the phone holds before it starts an answer (TalkLine.swift)


class Phone:
    def __init__(self, port: int, token: str, lang: str = "tr", kind: str = "general", chat_id: str | None = None,
                 host: str = "127.0.0.1", codec_name: str = "opus", resume: str | None = None, quiet: bool = True):
        self.url = f"ws://{host}:{port}/talk?token={token}"
        if codec_name == "opus" and not codec.available():
            codec_name = "pcm16"                   # this end has no libopus: offer what it can speak
        # Offered as the app offers them: Opus first, PCM always. The daemon
        # picks (PCM where it has no libopus) and `ready` says which.
        self.hello = {"t": "hello", "v": 1, "kind": kind, "chat_id": chat_id, "lang": lang,
                      "codecs": [codec_name] if codec_name == "pcm16" else ["opus", "pcm16"], "resume": resume}
        self.codec_name, self.quiet = codec_name, quiet
        self.enc = codec.encoder(codec_name, wire.UP_RATE)
        self.dec = codec.decoder(codec_name, wire.DOWN_RATE)
        self.t0 = time.monotonic()
        self.sent_ms = 0                       # the capture clock: audio sent so far
        self.seq = 0
        self.ws = None
        self.call_id: str | None = None
        self.events: list[dict] = []
        self._activity = 0
        self.captions: list[dict] = []
        self.utts: dict[int, dict] = {}        # utt -> {eos_t, frames, first_at, ...}
        self.latencies: list[int] = []
        self.underruns_ms = 0
        self.flushed: set[int] = set()
        self.held: int | None = None
        self.pending: dict | None = None
        self.opened: list[dict] = []
        self.ended: str | None = None
        self.error: str | None = None
        self.audio: dict[int, list[np.ndarray]] = {}
        self.rtts: list[int] = []
        self.bump_ms = 0
        self._pings: dict[int, float] = {}
        self._waiters: list[tuple] = []
        self._reader: asyncio.Task | None = None
        self._players: dict[int, asyncio.Task] = {}

    def now_ms(self) -> int:
        """The phone's clock, in the terms of the audio it has sent."""
        return int((time.monotonic() - self.t0) * 1000)

    async def connect(self, timeout: float = 240.0) -> dict:
        import websockets
        self.ws = await websockets.connect(self.url, max_size=None, compression=None, ping_interval=None)
        await self.ws.send(json.dumps(self.hello))
        self._reader = asyncio.ensure_future(self._read())
        ready = await self.wait("ready", timeout)
        self.call_id = ready["call"]
        if ready.get("codec") and ready["codec"] != self.codec_name:
            self.codec_name = ready["codec"]
            self.enc = codec.encoder(self.codec_name, wire.UP_RATE)
            self.dec = codec.decoder(self.codec_name, wire.DOWN_RATE)
        self._pinger = asyncio.ensure_future(self._ping())
        return ready

    async def _ping(self) -> None:
        """Round trips, as the phone measures them: often at first, then every two seconds."""
        n, began = 0, time.monotonic()
        while not self.ended:
            n += 1
            self._pings[n] = time.monotonic()
            await self.send(t="ping", n=n)
            await asyncio.sleep(0.3 if time.monotonic() - began < 4 else 2.0)

    def prebuffer_ms(self) -> int:
        # the spread of the recent round trips, the two worst left out: one lost packet is not the line
        r = sorted(self.rtts)
        spread = r[max(0, len(r) - 3)] - r[0] if r else 0
        return max(PREBUFFER_MS, min(PREBUFFER_MAX_MS, PREBUFFER_MS + spread + self.bump_ms))

    async def _read(self) -> None:
        try:
            async for msg in self.ws:
                if isinstance(msg, bytes):
                    self._audio(msg)
                    continue
                m = json.loads(msg)
                m["_at"] = self.now_ms()
                self.events.append(m)
                t = m.get("t")
                if t != "pong":
                    self._activity += 1
                if not self.quiet:
                    print(f"{m['_at']:7d} {json.dumps({k: v for k, v in m.items() if k != '_at'}, ensure_ascii=False)[:200]}",
                          flush=True)
                if t == "caption":
                    self.captions.append(m)
                elif t == "utt":
                    self.utts.setdefault(m["utt"], {"frames": 0}).update(eos_t=m.get("eos_t"), opened=m["_at"])
                elif t == "utt_end":
                    self.utts.setdefault(m["utt"], {"frames": 0})["ended"] = True
                elif t == "flush":
                    self.flushed.add(m["utt"])
                elif t == "hold":
                    self.held = m["utt"]
                elif t == "resume":
                    self.held = None
                elif t == "pending":
                    self.pending = m if m.get("verb") else None
                elif t == "open":
                    self.opened.append(m)
                elif t == "pong":
                    at = self._pings.pop(m.get("n"), None)
                    if at is not None:
                        self.rtts = (self.rtts + [int((time.monotonic() - at) * 1000)])[-8:]
                elif t == "bye":
                    self.ended = m.get("reason")
                elif t == "error":
                    self.error = m.get("message")
                for w in list(self._waiters):
                    if w[0](m):
                        self._waiters.remove(w)
                        if not w[1].done():
                            w[1].set_result(m)
        except Exception:
            pass
        self.ended = self.ended or "closed"
        for w in self._waiters:
            if not w[1].done():
                w[1].set_exception(ConnectionError("the call ended"))

    def _audio(self, frame: bytes) -> None:
        down = wire.unpack_down(frame)
        if not down:
            return
        _, utt, packet = down
        u = self.utts.setdefault(utt, {"frames": 0})
        u["frames"] += 1
        self.audio.setdefault(utt, []).append(self.dec.decode(packet))
        if "first_at" not in u:
            u["first_at"] = self.now_ms()
            self._players[utt] = asyncio.ensure_future(self._play(utt))

    async def _play(self, utt: int) -> None:
        """Play as the phone does: wait for the buffer, then 20 ms per frame;
        an empty buffer mid-sentence is silence the caller hears."""
        u = self.utts[utt]
        need = self.prebuffer_ms() // wire.FRAME_MS
        while u["frames"] < need and not u.get("ended"):
            await asyncio.sleep(0.005)
        start = self.now_ms()
        if u.get("eos_t") is not None:
            ms = start - u["eos_t"]
            u["latency"] = ms
            self.latencies.append(ms)
            await self.send(t="first", utt=utt, ms=ms)
        played = 0
        while True:
            if utt in self.flushed:
                return
            if self.held == utt:
                await asyncio.sleep(0.02)
                continue
            if played < u["frames"]:
                played += 1
                await asyncio.sleep(wire.FRAME_MS / 1000)
            elif u.get("ended"):
                break
            else:
                # ran dry mid-sentence: hold on for a buffer's worth, and hold more next time
                self.bump_ms = min(180, self.bump_ms + 60)
                need = played + self.prebuffer_ms() // wire.FRAME_MS
                while u["frames"] < need and not u.get("ended") and utt not in self.flushed:
                    self.underruns_ms += 10
                    u["underrun_ms"] = u.get("underrun_ms", 0) + 10
                    await asyncio.sleep(0.01)
        self.bump_ms = max(0, self.bump_ms - 10)
        u["played_at"] = self.now_ms()
        await self.send(t="played", utt=utt, t_ms=self.now_ms())

    async def send(self, **m) -> None:
        try:
            await self.ws.send(json.dumps(m))
        except Exception:
            pass

    async def wait(self, what, timeout: float = 30.0) -> dict:
        """The next event of kind `what` (or matching the predicate `what`)."""
        pred = what if callable(what) else (lambda m: m.get("t") == what)
        fut = asyncio.get_running_loop().create_future()
        self._waiters.append((pred, fut))
        return await asyncio.wait_for(fut, timeout)

    async def speak(self, pcm: np.ndarray, pace: float = 1.0) -> int:
        """Send int16 16 kHz audio in real time. Returns the clock at its end."""
        n = wire.UP_RATE * wire.FRAME_MS // 1000
        for i in range(0, len(pcm) - n + 1, n):
            for packet in self.enc.encode(pcm[i:i + n]):
                self.seq += 1
                try:
                    await self.ws.send(wire.pack_up(self.seq, self.sent_ms, packet))
                except Exception:
                    return self.sent_ms
            self.sent_ms += wire.FRAME_MS
            ahead = self.sent_ms / 1000 * pace - (time.monotonic() - self.t0)
            if ahead > 0:
                await asyncio.sleep(ahead)
        return self.sent_ms

    async def silence(self, seconds: float) -> None:
        if self.sent_ms < self.now_ms():
            self.sent_ms = self.now_ms() // wire.FRAME_MS * wire.FRAME_MS
        await self.speak(np.zeros(int(seconds * wire.UP_RATE), np.int16))

    async def say(self, pcm: np.ndarray, then: float = 0.0) -> None:
        if self.sent_ms < self.now_ms():
            self.sent_ms = self.now_ms() // wire.FRAME_MS * wire.FRAME_MS
        await self.speak(pcm)
        if then:
            await self.silence(then)

    async def listen(self, seconds: float = 12.0, quiet_for: float = 1.2) -> None:
        """Keep the line open (sending silence) until the daemon has finished
        speaking and has been quiet for a moment, or `seconds` pass."""
        end, last = time.monotonic() + seconds, time.monotonic()
        seen = self._activity
        while time.monotonic() < end and not self.ended:
            await self.silence(0.2)
            busy = any(not t.done() for t in self._players.values())
            if busy or self._activity != seen:
                last, seen = time.monotonic(), self._activity
            elif time.monotonic() - last > quiet_for:
                return

    def heard(self) -> list[str]:
        return [c["text"] for c in self.captions if c.get("who") == "you" and c.get("final")]

    def spoken(self) -> list[str]:
        return [c["text"] for c in self.captions if c.get("who") == "divan" and c.get("final")]

    async def hangup(self) -> None:
        await self.send(t="stats", underruns_ms=self.underruns_ms, turns=len(self.latencies),
                        ms_median=round(statistics.median(self.latencies)) if self.latencies else None)
        await self.send(t="bye")
        await asyncio.sleep(0.2)
        await self.close()

    async def close(self) -> None:
        for t in [*self._players.values(), getattr(self, "_pinger", None)]:
            if t is not None:
                t.cancel()
        try:
            await self.ws.close()
        except Exception:
            pass

    def save(self, folder: Path) -> None:
        import soundfile as sf
        folder.mkdir(parents=True, exist_ok=True)
        for utt, parts in self.audio.items():
            sf.write(folder / f"utt-{utt:03d}.wav", np.concatenate(parts), wire.DOWN_RATE, subtype="PCM_16")

    def report(self) -> dict:
        lat = sorted(self.latencies)
        return {"turns": len(lat), "ms_median": round(statistics.median(lat)) if lat else None,
                "ms_p90": lat[int(len(lat) * 0.9)] if lat else None, "ms_max": lat[-1] if lat else None,
                "underruns_ms": self.underruns_ms, "ended": self.ended, "error": self.error, "codec": self.codec_name}


def load_wav(path: str) -> np.ndarray:
    import soundfile as sf
    a, sr = sf.read(path, dtype="int16")
    if a.ndim > 1:
        a = a.mean(1).astype(np.int16)
    if sr != wire.UP_RATE:
        raise SystemExit(f"{path}: {sr} Hz; 16000 is needed")
    return a


async def _main(args) -> None:
    phone = Phone(args.port, args.token, args.lang, "chat" if args.chat else "general", args.chat,
                  codec_name=args.codec, quiet=False)
    await phone.connect()
    await phone.listen(6)
    for path in args.wav:
        await phone.say(load_wav(path))
        await phone.listen(15)
    await phone.hangup()
    if args.save:
        phone.save(Path(args.save))
    print(json.dumps({**phone.report(), "heard": phone.heard(), "spoken": phone.spoken()}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--lang", default="tr")
    ap.add_argument("--chat")
    ap.add_argument("--codec", default="opus", choices=["opus", "pcm16"])
    ap.add_argument("--save")
    ap.add_argument("wav", nargs="*")
    asyncio.run(_main(ap.parse_args()))
