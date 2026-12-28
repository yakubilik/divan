#!/usr/bin/env python3
"""Dictation timed the way the phone feels it, from a recording.

    python scripts/dictate_phone.py --port 8791 --token TOKEN --lang tr phrase.wav
    python scripts/dictate_phone.py --port 8791 --token TOKEN --lang tr --before phrase.wav

It speaks `/talk` in `mode: "dictate"` exactly as the app's native module does
(docs/PROTOCOL.md, "Dictation"), with a 16 kHz mono recording in the
microphone's place, sent as 20 ms Opus frames in real time: the same thing the
app's development `audioFile` path does. What it reports:

* `open_ms`: from the tap (the socket being dialled) to `ready`, when the
  phone starts sending what the microphone hears;
* `first_words_ms`: from the first speech in the recording to the first words
  on screen, which is how long somebody talks before the box starts filling;
* `final_ms`: from the last word in the recording to the moment its final
  text arrives, on the phone's capture clock.

`--before` also times the way the app dictated before this mode existed: the
whole recording uploaded as an m4a voice note (`POST /upload`) and transcribed
by the daemon's own whisper. The person's stop tap is taken as the moment of
the last word, which is generous to it.

The daemon should be a throwaway one (its own `DIVAN_HOME`, `talk = true`).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
import uuid
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.talk import codec, wire  # noqa: E402


def read_wav(path: str) -> np.ndarray:
    with wave.open(path, "rb") as w:
        if w.getframerate() != wire.UP_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise SystemExit(f"{path}: needs 16 kHz mono 16-bit PCM (afconvert -f WAVE -d LEI16@16000 -c 1)")
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def speech_span(pcm: np.ndarray) -> tuple[int, int]:
    """First and last loud 20 ms of the recording, in ms: where the words are."""
    n = wire.UP_RATE // 50
    frames = len(pcm) // n
    loud = [i for i in range(frames) if np.abs(pcm[i * n:(i + 1) * n].astype(np.int32)).max() > 1200]
    if not loud:
        return 0, 0
    return loud[0] * 20, (loud[-1] + 1) * 20


async def dictate(port: int, token: str, lang: str, pcm: np.ndarray, tail_s: float = 1.5,
                  host: str = "127.0.0.1") -> dict:
    import websockets
    name = "opus" if codec.available() else "pcm16"
    enc = codec.encoder(name, wire.UP_RATE)
    t_tap = time.monotonic()
    ws = await websockets.connect(f"ws://{host}:{port}/talk?token={token}", max_size=None, compression=None)
    await ws.send(json.dumps({"t": "hello", "v": 1, "mode": "dictate", "lang": lang,
                              "codecs": ["opus", "pcm16"] if name == "opus" else ["pcm16"]}))
    while (first := json.loads(await ws.recv())).get("t") == "preparing":
        pass
    if first.get("t") != "ready":
        raise SystemExit(f"the daemon said {first}")
    open_ms = int((time.monotonic() - t_tap) * 1000)
    t0 = time.monotonic()                     # capture sample 0
    events: list[dict] = []
    done = asyncio.Event()

    async def read():
        async for raw in ws:
            if isinstance(raw, bytes):
                continue
            m = json.loads(raw)
            m["_at"] = int((time.monotonic() - t0) * 1000)
            events.append(m)
            if m.get("t") in ("done", "error", "bye"):
                done.set()
                return
    reader = asyncio.ensure_future(read())
    n = wire.UP_RATE // 50
    audio = np.concatenate([pcm, np.zeros(int(tail_s * wire.UP_RATE), np.int16)])
    seq = 0
    for i in range(0, len(audio) - n + 1, n):
        frame = audio[i:i + n]
        packets = enc.encode(frame) if name == "opus" else [frame.tobytes()]
        for p in packets:
            seq += 1
            await ws.send(wire.pack_up(seq, i * 1000 // wire.UP_RATE, p))
        # real time, on the clock the audio started on
        ahead = t0 + (i + n) / wire.UP_RATE - time.monotonic()
        if ahead > 0:
            await asyncio.sleep(ahead)
    t_end = int((time.monotonic() - t0) * 1000)
    await ws.send(json.dumps({"t": "end"}))
    try:
        await asyncio.wait_for(done.wait(), 15)
    finally:
        reader.cancel()
        await ws.close()
    begin, last = speech_span(pcm)
    words = [e for e in events if e.get("t") == "words"]
    finals = [e for e in words if e.get("final") and e.get("text")]
    interims = [e for e in words if not e.get("final")]
    shown = [e for e in words if e.get("text")]
    return {
        "open_ms": open_ms, "server_open_ms": first.get("open_ms"), "codec": first.get("codec"),
        "speech_ms": [begin, last], "sent_until_ms": t_end,
        "first_words_ms": shown[0]["_at"] - begin if shown else None,
        "interims_while_speaking": sum(1 for e in interims if e["_at"] <= last),
        "final_ms": finals[-1]["_at"] - last if finals else None,
        "final_ms_by_eos": finals[-1]["_at"] - finals[-1]["eos_t"] if finals else None,
        "text": " ".join(e["text"] for e in finals),
        "timeline": [(e["_at"], "final" if e.get("final") else "interim", e.get("text")) for e in words],
    }


def before(port: int, token: str, pcm: np.ndarray, host: str = "127.0.0.1") -> dict:
    """The old way: the whole recording as an m4a voice note, uploaded and transcribed."""
    import urllib.request
    with tempfile.TemporaryDirectory() as d:
        wav, m4a = Path(d) / "voice.wav", Path(d) / f"voice-{int(time.time())}.m4a"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(wire.UP_RATE)
            w.writeframes(pcm.tobytes())
        # What expo-audio's HIGH_QUALITY preset records: AAC in an m4a.
        subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(wav), str(m4a)], check=True)
        body_id = uuid.uuid4().hex
        data = m4a.read_bytes()
        body = (f"--{body_id}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\nmeasure\r\n"
                f"--{body_id}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{m4a.name}\"\r\n"
                f"Content-Type: audio/mp4\r\n\r\n").encode() + data + f"\r\n--{body_id}--\r\n".encode()
        req = urllib.request.Request(f"http://{host}:{port}/upload", data=body, method="POST", headers={
            "Authorization": f"Bearer {token}", "Content-Type": f"multipart/form-data; boundary={body_id}"})
        t = time.monotonic()
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read())
        ms = int((time.monotonic() - t) * 1000)
        try:
            Path(out.get("path") or "").unlink()
        except OSError:
            pass
        return {"stop_to_text_ms": ms, "text": out.get("transcript")}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("wav")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--lang", default="tr")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--before", action="store_true", help="also time the old upload-and-transcribe way")
    args = ap.parse_args()
    pcm = read_wav(args.wav)
    print(f"recording: {len(pcm) / wire.UP_RATE:.1f} s, speech at {speech_span(pcm)} ms")
    if args.before:
        for i in range(args.runs):
            print("before", i + 1, json.dumps(before(args.port, args.token, pcm), ensure_ascii=False))
    for i in range(args.runs):
        r = asyncio.run(dictate(args.port, args.token, args.lang, pcm))
        line = {k: v for k, v in r.items() if k != "timeline"}
        print("after", i + 1, json.dumps(line, ensure_ascii=False))
        if i == 0:
            for at, kind, text in r["timeline"]:
                print(f"    {at:6d} ms  {kind:7s}  {text}")


if __name__ == "__main__":
    main()
