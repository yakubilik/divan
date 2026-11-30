#!/usr/bin/env python3
"""What the local voice model says: right, short and natural, or not.

    export TMPDIR=$(mktemp -d) DIVAN_HOME=$(mktemp -d) DIVAN_LANG_DIR=~/.divan/lang
    daemon/.venv/bin/python daemon/scripts/voice_bench/answer_quality.py --out DIR \
        [--engine SOCKET] [--only SCENARIO] [--set tune|holdout|all] [--runs 1] [--manner hermes|house]
    daemon/.venv/bin/python daemon/scripts/voice_bench/answer_quality.py --score DIR/answers.json JUDGED.json

Drives `voice.LocalBrain` itself, multi-turn, against the shared engine (the
one real calls use; nothing is restarted). Each state is built from a small
description into the exact text `call.snapshot` (a general call) or
`voice.chat_state` (a call from inside one chat) produces, through stand-in
database and session objects. Before each turn the look ahead runs (`prepare`,
what the call does at the onset of speech), then the turn; what is spoken is
cut, filtered and capped the way `VoiceSession._speak_reply` does it. Turns the
language pack's patterns route to the CLI layer reach a stand-in that only
records what it was handed: no Claude turn, no paid API.

The cases are the pack's (`tests/daemon/voice_bench/answer_quality`), since
they are in the caller's language; without the pack there is nothing to run.
Each turn carries a note on the answer expected; the judge is a person (or an
agent) reading `transcript.txt` and writing, per turn key, either "ok" or the
failed criteria. `--score` sums such a file:

    {"done-status/0": "ok", "busy-overview/2": "C: says the tests passed"}

Criteria, by letter: C correct for the state (and "don't know" when the state
does not say), S short (one or two spoken sentences), N natural spoken
language, E no English beyond developer words, A no claim or promise of an
action and no first-person sentence of a session taken as its own, T no title
fragment read out.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from divan import call as callmod  # noqa: E402
from divan import engine_client, lang, voice  # noqa: E402
from divan.session import plain  # noqa: E402

CRITERIA = {"C": "correct", "S": "short", "N": "natural", "E": "no English", "A": "no action claim",
            "T": "no title fragment"}


# ── the state, from its description ──────────────────────────────────────────
class _Live:
    def __init__(self, pending: set[str], turn_started: float | None):
        self.pending = pending
        self.turn_started = turn_started


class StandInDB:
    """The three reads `call.snapshot` and `voice.chat_state` make."""

    def __init__(self, chats: list[dict], now: float):
        self.chats: list[dict] = []
        self.events: dict[str, list[dict]] = {}
        self.live: dict[str, _Live] = {}
        for c in chats:
            cid = c["id"]
            self.chats.append({"id": cid, "title": c.get("title"), "cwd": c.get("cwd"), "model": c.get("model"),
                               "provider": "claude", "status": c.get("status") or "idle", "archived": False,
                               "updated_at": now - float(c.get("updated_ago") or 0),
                               "total_cost_usd": float(c.get("cost") or 0)})
            ev: list[dict] = []            # newest first, as db.tail_events returns them
            pending: set[str] = set()
            if c.get("approval"):
                ev.append({"event": "approval.request", "data": {"request_id": "r1", "preview": c["approval"]}})
                pending.add("r1")
            if c.get("doing"):
                ev.append({"event": "tool.use", "data": {"id": "t1", **c["doing"]}})
            if c.get("said"):
                ev.append({"event": "message.assistant", "data": {"text": c["said"]}})
            self.events[cid] = ev
            turn = c.get("turn_ago")
            self.live[cid] = _Live(pending, now - float(turn) if turn is not None else None)

    def list_chats(self) -> list[dict]:
        return [dict(c) for c in self.chats]

    def get_chat(self, cid: str) -> dict | None:
        return next((dict(c) for c in self.chats if c["id"] == cid), None)

    def tail_events(self, cid: str, kinds: tuple, limit: int = 12) -> list[dict]:
        return [e for e in self.events.get(cid, []) if e["event"] in kinds][:limit]


class StandInSessions:
    def __init__(self, db: StandInDB):
        self.db = db

    def peek(self, cid: str):
        return self.db.live.get(cid)


def state_fn(spec: dict):
    """A snapshot function like the daemon's, and the chat id of a chat call.
    Ages are kept relative to the moment the scenario started, as they would
    be on a call, so the clock moves the way it does on one."""
    born = time.time()
    if spec.get("kind") == "chat":
        chat = spec["chat"]

        def chat_snap():
            db = StandInDB([chat], born)
            return voice.chat_state(db, StandInSessions(db), chat["id"])
        return chat_snap, chat["id"]

    def general():
        db = StandInDB(spec.get("chats") or [], born)
        queue = spec.get("queue")
        if queue:
            queue = {**queue, "tickets": [
                {**t, **({"round_started_at": born - float(t["started_ago"])} if t.get("started_ago") else {})}
                for t in queue.get("tickets") or []]}
        return callmod.snapshot(db, StandInSessions(db), spec.get("host") or "this computer", queue)
    return general, None


# ── the CLI layer, stood in ──────────────────────────────────────────────────
HANDED = "[handed to the CLI layer]"


class StandInCLI:
    def __init__(self):
        self.handed: list[str] = []

    async def warm(self) -> None:
        pass

    async def reply(self, text: str, lang_: str, intend):
        self.handed.append(text)
        yield HANDED

    async def cancel(self) -> None:
        pass

    async def close(self) -> None:
        pass


# ── one turn, spoken the way the call speaks it ──────────────────────────────
async def speak(brain: voice.LocalBrain, text: str, lang_: str) -> dict:
    """`VoiceSession._speak_reply` without the audio: clause cuts, the output
    filters, dropped claims and the spoken word cap."""
    raw: list[str] = []
    spoken: list[str] = []
    dropped: list[str] = []
    buf, words, first = "", 0, True

    def keep(piece: str) -> bool:
        said = callmod.speakable(plain(piece), brain._hermes)
        if not re.search(r"\w", said):
            return False
        if voice.claims_action(said):
            dropped.append(said)
            return False
        spoken.append(said)
        return True

    stream = brain.reply(text, lang_, lambda verb, args: None)
    capped = False
    try:
        async for delta in stream:
            raw.append(delta)
            buf += delta
            while True:
                piece, buf = voice.cut(buf, first)
                if piece is None:
                    break
                if not keep(piece):
                    continue
                first = False
                words += len(piece.split())
                if words >= voice.SPOKEN_WORDS:
                    capped = True
                    break
            if capped:
                break
    finally:
        await stream.aclose()
    if not capped and buf.strip():
        keep(buf.strip())
    if not spoken and dropped:
        spoken.append(voice.LINES[lang_]["offer"])
    return {"raw": "".join(raw).strip(), "spoken": " ".join(spoken), "dropped": dropped, "capped": capped}


def _home(manner: str) -> str:
    """An account folder with Hermes in it or not, and no profile note: the
    note is the caller's own and stays out of a bench."""
    home = Path(tempfile.mkdtemp(prefix="answer-quality-"))
    if manner == "hermes":
        (home / "agents").mkdir()
        (home / "agents" / "hermes.md").write_text("bench\n")
    return str(home)


async def run_scenario(sc: dict, spec: dict, eng: engine_client.EngineClient, home: str, lang_: str) -> dict:
    snap_fn, chat_id = state_fn(spec)
    cli = StandInCLI()
    brain = voice.LocalBrain(snap_fn, lambda: home, lambda: cli, chat_id=chat_id, engine=eng)
    await brain.warm()
    out = {"id": sc["id"], "state": sc["state"], "set": sc.get("set") or "tune", "state_text": snap_fn()[0],
           "turns": []}
    try:
        for i, t in enumerate(sc["turns"]):
            await brain.prepare(lang_)
            t0 = time.monotonic()
            said = await speak(brain, t["say"], lang_)
            handed = bool(brain.timing.get("handed"))
            out["turns"].append({
                "key": f"{sc['id']}/{i}", "say": t["say"], "expect": t.get("expect", ""),
                "route_expected": t.get("route", "local"), "route": "cli" if handed else "local",
                **said, "total_ms": int((time.monotonic() - t0) * 1000),
                "timing": {k: v for k, v in brain.timing.items() if k != "local"}})
    finally:
        await brain.close()
    return out


def _sentences(text: str) -> int:
    return len([p for p in re.split(r"(?<=[.!?…])\s+", text.strip()) if p])


def write_transcript(runs: list[dict], path: Path) -> None:
    lines: list[str] = []
    for sc in runs:
        lines += [f"=== {sc['id']} ({sc['state']})", sc["state_text"], ""]
        for t in sc["turns"]:
            lines.append(f"[{t['key']}] caller: {t['say']}")
            if t["route"] == "cli" or t["route_expected"] == "cli":
                lines.append(f"    route: {t['route']} (expected {t['route_expected']})")
            if t["route"] == "local":
                lines.append(f"    spoken: {t['spoken']}")
                if t["raw"] != t["spoken"]:
                    lines.append(f"    raw:    {t['raw']}")
                ft = t["timing"].get("first_token_ms")
                lines.append(f"    {_sentences(t['spoken'])} sentence(s), {len(t['spoken'].split())} words, "
                             f"first token {ft} ms, prefill {t['timing'].get('prefill_tokens')} tokens"
                             f" ({t['timing'].get('cached_tokens')} cached)")
            lines.append(f"    expect: {t['expect']}")
            lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def summary(runs: list[dict]) -> dict:
    turns = [t for sc in runs for t in sc["turns"]]
    local = [t for t in turns if t["route"] == "local"]
    first = [t["timing"]["first_token_ms"] for t in local if t["timing"].get("first_token_ms") is not None]
    prefill = [t["timing"]["prefill_tokens"] for t in local if t["timing"].get("prefill_tokens") is not None]
    return {
        "turns": len(turns), "local": len(local),
        "routing_right": sum(t["route"] == t["route_expected"] for t in turns),
        "first_token_ms_median": statistics.median(first) if first else None,
        "first_token_ms_max": max(first) if first else None,
        "prefill_tokens_median": statistics.median(prefill) if prefill else None,
        "words_median": statistics.median([len(t["spoken"].split()) for t in local]) if local else None,
        "over_two_sentences": sum(_sentences(t["spoken"]) > 2 for t in local),
        "claims_dropped": sum(bool(t["dropped"]) for t in local),
    }


def score(answers: Path, judged: Path) -> None:
    runs = json.loads(answers.read_text(encoding="utf-8"))["scenarios"]
    verdicts = json.loads(judged.read_text(encoding="utf-8"))
    local = [t for sc in runs for t in sc["turns"] if t["route"] == "local"]
    missing = [t["key"] for t in local if t["key"] not in verdicts]
    if missing:
        sys.exit(f"not judged: {', '.join(missing)}")
    for name in sorted({sc.get("set") or "tune" for sc in runs}):
        turns = [t for sc in runs if (sc.get("set") or "tune") == name
                 for t in sc["turns"] if t["route"] == "local"]
        fails = {c: 0 for c in CRITERIA}
        clean = 0
        for t in turns:
            v = verdicts[t["key"]].strip()
            letters = set() if v == "ok" else set(v.split(":", 1)[0].replace(",", " ").split())
            for c in letters & set(CRITERIA):
                fails[c] += 1
            clean += not letters
        n = len(turns)
        print(f"{name}: {clean}/{n} answers pass every criterion ({100 * clean / max(n, 1):.0f} %)")
        for c, label in CRITERIA.items():
            print(f"  {c} {label:<18} {n - fails[c]}/{n}")


async def _run_all(a, cases: dict, eng, home: str, runs: list[dict]) -> None:
    for r in range(a.runs):
        for sc in cases["scenarios"]:
            if a.only and sc["id"] not in a.only:
                continue
            if a.set != "all" and (sc.get("set") or "tune") != a.set:
                continue
            res = await run_scenario(sc, cases["states"][sc["state"]], eng, home, a.lang)
            if a.runs > 1:
                res["id"] = f"{res['id']}#{r + 1}"
                for t in res["turns"]:
                    t["key"] = f"{res['id']}/{t['key'].rsplit('/', 1)[1]}"
            runs.append(res)
            print(f"{res['id']}: {len(res['turns'])} turn(s)", flush=True)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--engine", default=os.environ.get("DIVAN_VOICE_ENGINE", "").strip() or None)
    ap.add_argument("--lang", default="tr")
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--set", choices=("tune", "holdout", "all"), default="all",
                    help="the scenarios tuned on, the held-out ones (\"set\": \"holdout\"), or both")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--manner", choices=("hermes", "house"), default="hermes")
    ap.add_argument("--score", nargs=2, type=Path, metavar=("ANSWERS", "JUDGED"))
    a = ap.parse_args()
    if a.score:
        score(*a.score)
        return
    if not a.out:
        ap.error("--out is required")
    cases = lang.load(a.lang, "tests/daemon/voice_bench/answer_quality")
    if not cases.get("scenarios"):
        sys.exit("no cases: the language pack has no tests/daemon/voice_bench/answer_quality")
    eng = engine_client.EngineClient(a.engine) if a.engine else engine_client.client()
    home = _home(a.manner)
    runs: list[dict] = []
    try:
        await _run_all(a, cases, eng, home, runs)
    finally:
        await eng.close()
        shutil.rmtree(home, ignore_errors=True)       # the folder _home made, nothing else
    a.out.mkdir(parents=True, exist_ok=True)
    result = {"summary": summary(runs), "settings": {
        "max_tokens": voice.LOCAL_MAX_TOKENS, "temperature": voice.LOCAL_TEMPERATURE, "manner": a.manner},
        "scenarios": runs}
    (a.out / "answers.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    write_transcript(runs, a.out / "transcript.txt")
    print(json.dumps(result["summary"], indent=1))


if __name__ == "__main__":
    asyncio.run(main())
