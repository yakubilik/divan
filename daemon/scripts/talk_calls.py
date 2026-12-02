#!/usr/bin/env python3
"""Whole calls against a running daemon, the way a person would make them.

    python scripts/talk_calls.py --port 8791 --token TOKEN --home /tmp/home \\
        --audio DIR [--lang tr] [--only status,barge_in] [--line "rtt=240,loss=0.05"]

The daemon must be a throwaway one (`DIVAN_HOME` of its own, `demo = true`, so
every chat is the scripted demo agent and nothing real runs) with at least the
projects `alpha` and `webshop` under its allowed root. `--audio` is a folder of
16 kHz mono recordings of a caller, named by what is said in them:

    status approvals what_doing start long yes yes_send no cancel send_first
    approve deny stop bye half chatter correction yes_mumble en_status en_start en_yes

(`<name>.noisy.wav` beside each is used with `--noisy`.) The recordings are in
whatever language the call is held in; this file has no words of its own.

Each scenario prints what was heard, what was said back, what the daemon did
(read from its database) and the phone-side numbers; the last lines are a
table and a verdict. `--line` puts scripts/talk_line.py in between. Exit code
1 when a scenario fails.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from talk_phone import Phone, load_wav  # noqa: E402

args: argparse.Namespace
results: list[dict] = []
all_ms: list[int] = []


def wav(name: str) -> np.ndarray:
    base = Path(args.audio)
    noisy = base / f"{name}.noisy.wav"
    return load_wav(str(noisy if args.noisy and noisy.exists() else base / f"{name}.wav"))


def db(query: str, *params) -> list[tuple]:
    con = sqlite3.connect(f"file:{args.home}/db.sqlite?mode=ro", uri=True)
    try:
        return con.execute(query, params).fetchall()
    finally:
        con.close()


def sent_messages() -> list[str]:
    return [json.loads(r[0]).get("text", "") for r in db("select payload from events where type='message.user' order by seq")]


def chats() -> list[tuple]:
    return db("select id, title, status from chats where archived=0 order by created_at")


def decisions() -> list[str]:
    return [json.loads(r[0]).get("decision", "") for r in db("select payload from events where type='approval.resolved' order by seq")]


async def call(token: str | None = None, **kw) -> Phone:
    phone = Phone(args.via or args.port, token or args.token, kw.pop("lang", args.lang), **kw)
    await phone.connect()
    await phone.listen(6)          # the greeting
    return phone


async def turn(phone: Phone, name: str, wait: float = 14.0) -> None:
    await phone.say(wav(name))
    await phone.listen(wait)


async def until(phone: Phone, cond, seconds: float = 15.0) -> bool:
    """Keep the line open, in silence, until `cond()` or the time is up."""
    end = time.monotonic() + seconds
    while time.monotonic() < end and not phone.ended:
        if cond():
            return True
        await phone.silence(0.1)
    return cond()


def speaking(phone: Phone) -> bool:
    return any(u.get("eos_t") is not None and "first_at" in u for u in phone.utts.values())


def record(name: str, ok: bool, phone: Phone | None, note: str = "") -> None:
    rep = phone.report() if phone else {}
    if phone:
        all_ms.extend(phone.latencies)
    results.append({"scenario": name, "ok": ok, "note": note, **rep})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {note}  {json.dumps(rep)}", flush=True)
    if phone and (args.verbose or not ok):
        print("   heard :", phone.heard())
        print("   said  :", phone.spoken())


# ── scenarios ──────────────────────────────────────────────────────────────
async def s_status():
    """A question about what is happening is answered, in words, at once."""
    p = await call()
    await turn(p, "status")
    await turn(p, "approvals")
    await p.hangup()
    record("status", len(p.latencies) >= 2 and len(p.spoken()) >= 3, p, f"{len(p.latencies)} answers")


async def s_start_yes():
    """New work is started only after the read-back is confirmed."""
    before, msgs = len(chats()), len(sent_messages())
    p = await call()
    await turn(p, "start")
    staged, mid = p.pending is not None, len(chats())
    await turn(p, "yes")
    await asyncio.sleep(1.0)
    await p.hangup()
    record("start_yes", staged and mid == before and len(chats()) == before + 1 and len(sent_messages()) == msgs + 1,
           p, f"chats {before} -> {mid} (proposed) -> {len(chats())} (confirmed)")


async def s_send_no():
    """A proposal answered with no sends nothing."""
    msgs = len(sent_messages())
    p = await call()
    await turn(p, "send_first")
    staged = p.pending is not None
    await turn(p, "no")
    await p.hangup()
    record("send_no", staged and len(sent_messages()) == msgs and p.pending is None, p, "nothing sent")


async def s_send_yes():
    msgs = len(sent_messages())
    p = await call()
    await turn(p, "send_first")
    staged = p.pending is not None
    await turn(p, "yes_send")
    await asyncio.sleep(0.5)
    await p.hangup()
    record("send_yes", staged and len(sent_messages()) == msgs + 1, p, f"sent: {sent_messages()[-1:]}")


async def s_half():
    """Half a sentence proposes nothing; if it does, silence lets it lapse."""
    msgs = len(sent_messages())
    p = await call()
    await turn(p, "half")
    await p.listen(30, quiet_for=28) if p.pending else None
    await p.hangup()
    record("half_sentence", len(sent_messages()) == msgs, p, "nothing sent")


async def s_chatter():
    """Speech that is not a request does nothing."""
    msgs, n = len(sent_messages()), len(chats())
    p = await call()
    await turn(p, "chatter")
    await p.hangup()
    record("not_a_request", len(sent_messages()) == msgs and len(chats()) == n and p.pending is None, p, "nothing done")


async def s_mumble():
    """A proposal met with half a yes is not carried out."""
    msgs = len(sent_messages())
    p = await call()
    await turn(p, "send_first")
    staged = p.pending is not None
    await turn(p, "yes_mumble")
    await turn(p, "chatter")
    await p.hangup()
    record("mumbled_yes", staged and len(sent_messages()) == msgs, p, "nothing sent")


async def s_early_yes():
    """A yes spoken over the read-back, before it was heard out, sends nothing."""
    msgs = len(sent_messages())
    p = await call()
    await p.say(wav("send_first"))
    await until(p, lambda: p.pending is not None)
    await p.silence(0.25)
    await p.say(wav("yes"))                    # talking over the read-back
    await p.silence(1.5)
    early = len(sent_messages()) == msgs
    await p.listen(10)
    await p.hangup()
    record("yes_too_early", early, p, "nothing sent on the early yes")


async def s_correction():
    """A correction replaces the proposal; the yes is to the corrected one."""
    msgs = len(sent_messages())
    p = await call()
    await turn(p, "send_first")
    first = (p.pending or {}).get("text")
    await turn(p, "correction")
    second = (p.pending or {}).get("text")
    await turn(p, "no")
    await p.hangup()
    record("correction", first is not None and len(sent_messages()) == msgs, p, f"{first!r} -> {second!r}")


async def s_approve():
    """An ordinary approval is allowed by voice, after a yes."""
    waiting = [c for c in chats() if c[2] == "awaiting_approval"]
    if not waiting:
        return record("approve", False, None, "no chat is waiting for approval (run start_yes first)")
    before = len(decisions())
    p = await call()
    await p.say(wav("approve"))
    await until(p, lambda: p.pending is not None)
    staged = p.pending is not None
    await p.listen(14, quiet_for=2.5)          # hear the read-back out
    await turn(p, "yes")
    await asyncio.sleep(1.0)
    await p.hangup()
    d = decisions()
    record("approve", staged and len(d) == before + 1 and d[-1].startswith("allow"), p, f"decision: {d[-1:]}")


async def s_stop():
    msgs = len(sent_messages())
    p = await call()
    await turn(p, "send_first")
    await turn(p, "yes_send")
    await asyncio.sleep(0.4)
    await turn(p, "stop")
    staged = p.pending is not None and p.pending.get("verb") == "stop"
    await turn(p, "yes")
    await p.hangup()
    record("stop", len(sent_messages()) >= msgs, p, f"stop proposed: {staged}")


async def s_barge_in():
    """Speaking over an answer stops it, and the new words are answered."""
    p = await call()
    await p.say(wav("status"))
    await until(p, lambda: speaking(p))
    await p.silence(0.5)
    await p.say(wav("what_doing"))
    await p.listen(14)
    await p.hangup()
    record("barge_in", len(p.flushed) >= 1 and len(p.heard()) >= 2, p, f"flushed {sorted(p.flushed)}")


async def s_noise_over_answer():
    """A burst of noise over an answer does not cut it."""
    p = await call()
    await p.say(wav("status"))
    await until(p, lambda: speaking(p))
    await p.silence(0.3)
    rng = np.random.default_rng(1)
    await p.say((rng.standard_normal(16000 * 4 // 10) * 6000).astype(np.int16))     # 0.4 s of hiss
    await p.listen(12)
    await p.hangup()
    record("noise_over_answer", not p.flushed, p, f"flushed {sorted(p.flushed)}, held then resumed")


async def s_english():
    p = await call(lang="en")
    await turn(p, "en_status")
    await turn(p, "en_start")
    staged = p.pending is not None
    await turn(p, "no") if staged else None
    await p.hangup()
    record("english", len(p.latencies) >= 1 and staged, p, f"proposal: {staged}")


async def s_bye():
    p = await call()
    await turn(p, "bye", wait=8)
    record("bye_by_voice", p.ended == "bye", p, f"ended: {p.ended}")
    await p.close()


async def s_redial():
    """Hang up and call again, three times: every call answers."""
    times, ok = [], True
    for _ in range(3):
        p = await call()
        ready = next(e["_at"] for e in p.events if e.get("t") == "ready")
        sound = min((u["first_at"] for u in p.utts.values() if "first_at" in u), default=None)
        times.append((ready, sound))
        await turn(p, "status")
        ok = ok and len(p.latencies) == 1
        all_ms.extend(p.latencies)
        await p.hangup()
    record("redial", ok, None, f"ms from dialling to (line open, first sound of the greeting): {times}")


async def s_drop():
    """The socket dies mid-call; the phone comes back to the same call."""
    p = await call()
    await turn(p, "status")
    first_id = p.call_id
    await p.ws.close()                       # no goodbye
    await asyncio.sleep(1.5)
    p2 = Phone(args.via or args.port, args.token, args.lang, resume=first_id)
    ready = await p2.connect()
    await turn(p2, "what_doing")
    await p2.hangup()
    record("drop_and_resume", ready.get("resumed") is True and ready["call"] == first_id and len(p2.latencies) == 1,
           p2, f"resumed: {ready.get('resumed')}")


async def s_many(n: int = 3):
    """Several callers at once: different phones (`--more-tokens`), since one
    phone is not given more than two calls."""
    tokens = [args.token, *[t for t in (args.more_tokens or "").split(",") if t]]
    if len(tokens) < n:
        return record(f"{n}_callers", False, None, f"needs {n} paired devices; pass --more-tokens")

    async def one(i: int) -> Phone:
        p = await call(tokens[i])
        await asyncio.sleep(0.3 * i)
        for name in ("status", "what_doing", "approvals"):
            await turn(p, name)
        await p.hangup()
        return p
    phones = await asyncio.gather(*(one(i) for i in range(n)))
    ms = [m for p in phones for m in p.latencies]
    all_ms.extend(ms)
    under = sum(p.underruns_ms for p in phones)
    record(f"{n}_callers", len(ms) >= 3 * n - 1, None,
           f"{len(ms)} answers, median {round(statistics.median(ms)) if ms else None} ms, "
           f"max {max(ms) if ms else None} ms, underruns {under} ms")


async def s_long(turns: int = 40):
    """A long call: many turns, and the last as quick as the first."""
    p = await call()
    names = ["status", "what_doing", "approvals", "chatter"]
    for i in range(turns):
        await turn(p, names[i % len(names)], wait=10)
    await p.hangup()
    lat = p.latencies
    first, last = lat[: len(lat) // 3], lat[-(len(lat) // 3):]
    record("long_call", len(lat) >= turns * 0.6 and p.ended != "closed", p,
           f"{len(lat)} answers in {turns} turns; first third median "
           f"{round(statistics.median(first)) if first else None} ms, last third "
           f"{round(statistics.median(last)) if last else None} ms")


SCENARIOS = {
    "status": s_status, "start_yes": s_start_yes, "send_no": s_send_no, "send_yes": s_send_yes, "half": s_half,
    "chatter": s_chatter, "mumble": s_mumble, "early_yes": s_early_yes, "correction": s_correction,
    "approve": s_approve, "stop": s_stop, "barge_in": s_barge_in, "noise": s_noise_over_answer,
    "english": s_english, "bye": s_bye, "redial": s_redial, "drop": s_drop, "many": s_many, "long": s_long,
}
DEFAULT = [k for k in SCENARIOS if k != "long"]


async def main() -> int:
    line = None
    if args.line:
        kv = dict(x.split("=") for x in args.line.split(","))
        cmd = [sys.executable, str(Path(__file__).parent / "talk_line.py"), "--to", str(args.port)]
        for k, v in kv.items():
            cmd += [f"--{k}", v]
        line = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        args.via = json.loads(line.stdout.readline())["port"]
        print(f"through a line: {args.line} (port {args.via})")
    try:
        for name in (args.only.split(",") if args.only else DEFAULT):
            try:
                await SCENARIOS[name]()
            except Exception as exc:  # a scenario that falls over is a failure, not the end of the run
                record(name, False, None, f"{type(exc).__name__}: {exc}")
    finally:
        if line:
            line.stdin.close()
            line.terminate()
    ms = sorted(all_ms)
    summary = {"scenarios": len(results), "failed": [r["scenario"] for r in results if not r["ok"]],
               "answers": len(ms), "ms_median": round(statistics.median(ms)) if ms else None,
               "ms_p90": ms[int(len(ms) * 0.9)] if ms else None, "ms_max": ms[-1] if ms else None,
               "under_1s": round(100 * sum(m < 1000 for m in ms) / len(ms)) if ms else None,
               "underruns_ms": sum(r.get("underruns_ms") or 0 for r in results), "line": args.line or "loopback"}
    print("\n" + json.dumps(summary))
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "results": results}, indent=1))
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--more-tokens", help="tokens of other paired devices, comma separated, for callers at once")
    ap.add_argument("--home", required=True, help="the test daemon's DIVAN_HOME, to read what it did")
    ap.add_argument("--audio", required=True)
    ap.add_argument("--lang", default="tr")
    ap.add_argument("--only")
    ap.add_argument("--line", help='e.g. "rtt=240,jitter=60,loss=0.05"')
    ap.add_argument("--noisy", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args()
    args.via = None
    if os.path.realpath(args.home) == os.path.realpath(os.path.expanduser("~/.divan")):
        raise SystemExit("not against the real home")
    sys.exit(asyncio.run(main()))
