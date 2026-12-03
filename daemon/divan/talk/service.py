"""The call as the daemon sees it: the phone's socket on one side, the engine on the other.

`/talk` is authenticated exactly as `/ws` is (same token, same doors, same
tunnel rules) and then speaks the protocol in `docs/PROTOCOL.md`: JSON for
control, binary for audio. Audio passes through untouched in both directions;
what the daemon adds is the state the engine answers from, the policy in
`policy.py`, and the numbers of every call in `<home>/logs/talk.jsonl`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import platform
import re
import statistics
import sys
import time
import uuid
from pathlib import Path

from starlette.websockets import WebSocket, WebSocketDisconnect

from . import codec as codecs
from . import policy, wire
from .enginelink import EngineCall, EngineLink
from .phrases import RULES, Phrases, faithful

log = logging.getLogger("divan.talk")

DETACHED_S = 25.0          # how long a call outlives a dropped socket
MAX_CHATS = 12
BUSY = ("running", "awaiting_approval", "queued", "starting")


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def can_run(talk_engine: str = "") -> bool:
    """Whether a call can be held on this computer at all: the models need
    Apple silicon, unless somebody else's engine does the work, and either
    way the engine is reached over a unix socket."""
    if not hasattr(asyncio, "open_unix_connection") or sys.platform == "win32":
        return False
    if talk_engine:
        return True
    return sys.platform == "darwin" and platform.machine() == "arm64"


_FENCE = re.compile(r"```.*?```", re.S)
_NOISE = re.compile(r"`[^`]*`|https?://\S+|^\s*\|.*\|\s*$|^#+\s*|[*_>]+", re.M)


def spoken_reply(text: str, limit: int = 260) -> str:
    """What a call says of a chat's answer: its first sentences, as prose.
    Code, tables, links and markup are left for the screen."""
    prose = _NOISE.sub(" ", _FENCE.sub(" ", text or ""))
    prose = " ".join(prose.split())
    if len(prose) <= limit:
        return prose
    cut = max(prose.rfind(". ", 0, limit), prose.rfind("? ", 0, limit), prose.rfind("! ", 0, limit))
    return prose[: cut + 1] if cut > 60 else prose[:limit].rsplit(" ", 1)[0] + "…"


class Snapshot:
    """What the answering model is told about the computer, and the short ids
    (c1, c2, ...) it names chats by. An id keeps meaning the same chat for the
    whole call."""

    def __init__(self, server, kind: str, chat_id: str | None):
        self.server, self.kind, self.chat_id = server, kind, chat_id
        self.alias: dict[str, str] = {}      # chat id -> c<n>
        self.chats: dict[str, dict] = {}     # c<n> -> chat row
        self.approvals: dict[str, dict] = {}  # chat id -> the request waiting there
        self.projects: list[dict] = []

    def _approval(self, chat: dict) -> dict | None:
        s = self.server.sessions.peek(chat["id"])
        if not s or not s.pending:
            return None
        waiting = set(s.pending)
        for ev in self.server.db.tail_events(chat["id"], ("approval.request",), limit=8):
            d = ev.get("data") or {}
            if d.get("request_id") in waiting:
                tool, tool_input = d.get("tool") or "", d.get("input") or {}
                refusal = policy.voice_refusal(tool, tool_input, bool(d.get("danger")), d.get("reason"),
                                               chat.get("cwd"), d["hazard"] if "hazard" in d else policy.UNKNOWN)
                return {"request_id": d["request_id"], "tool": tool, "refusal": refusal,
                        "what": policy.spoken(tool, tool_input, chat.get("cwd")) or _clip(d.get("preview") or tool, 90)}
        return None

    def build(self) -> tuple[str, str]:
        """The STATE text and the recogniser's hint (names it should expect)."""
        srv = self.server
        rows = [c for c in srv.db.list_chats() if not c.get("archived")]
        if self.kind == "chat":
            rows = [c for c in rows if c["id"] == self.chat_id]
        rows.sort(key=lambda c: (c.get("status") not in BUSY, -(c.get("updated_at") or 0)))
        rows = rows[:MAX_CHATS]
        try:
            self.projects = srv.policy.list_projects()[:40]
        except Exception:
            self.projects = []
        names = [p["name"] for p in self.projects]
        lines = ["STATE", "projects: " + (", ".join(names) or "none")]
        self.chats, self.approvals = {}, {}
        for c in rows:
            a = self.alias.setdefault(c["id"], f"c{len(self.alias) + 1}")
            self.chats[a] = c
            project = srv.policy.project_for(c.get("cwd") or "") or Path(c.get("cwd") or "").name
            line = f'{a} "{_clip(c.get("title"), 60)}" project={project} status={c.get("status") or "idle"}'
            doing = _clip(c.get("last_preview") or c.get("task") or "", 160 if self.kind == "general" else 500)
            if doing:
                line += f' doing="{doing}"'
            ap = self._approval(c) if c.get("status") == "awaiting_approval" else None
            if ap:
                self.approvals[c["id"]] = ap
                line += f' approval="{ap["what"]}"' + (" (app-only)" if ap["refusal"] else "")
            lines.append(line)
        if not rows:
            lines.append("(no chats)")
        if self.kind == "chat" and rows:
            lines.append("This call is about that one chat: every DO is for it.")
            for ev in reversed(srv.db.tail_events(self.chat_id, ("message.user", "message.assistant"), limit=4)):
                who = "caller wrote" if ev.get("event") == "message.user" else "it answered"
                lines.append(f'{who}: "{_clip((ev.get("data") or {}).get("text"), 400)}"')
        hint = ", ".join(names[:12] + [_clip(c.get("title"), 40) for c in rows[:8]])
        return "\n".join(lines), _clip(hint, 300)

    def chat(self, target: str) -> dict | None:
        if self.kind == "chat":
            return next(iter(self.chats.values()), None)
        return self.chats.get(target.strip().lower())

    def project(self, name: str) -> dict | None:
        want = name.strip().casefold()
        if not want:
            return None
        for p in self.projects:
            if p["name"].casefold() == want:
                return p
        hits = [p for p in self.projects if want in p["name"].casefold() or p["name"].casefold() in want]
        return hits[0] if len(hits) == 1 else None


class TalkCall:
    def __init__(self, service: "TalkService", dev, hello: dict):
        self.svc, self.server, self.dev = service, service.server, dev
        self.id = uuid.uuid4().hex[:12]
        self.kind = "chat" if hello.get("kind") == "chat" and hello.get("chat_id") else "general"
        self.chat_id = hello.get("chat_id") if self.kind == "chat" else None
        lang = str(hello.get("lang") or "en")[:2].lower()
        self.langs = tuple(dict.fromkeys([lang, "en"]))
        self.phrases = Phrases(self.langs)
        self.lang = lang if self.phrases.has(lang) else "en"
        self.codec = codecs.pick(hello.get("codecs"))
        self.snap = Snapshot(self.server, self.kind, self.chat_id)
        self.engine: EngineCall | None = None
        self.ws: WebSocket | None = None
        self.pending: policy.Pending | None = None
        self.out_seq = 0
        self.last_audio_t = 0
        self.started = time.time()
        self.turns: list[dict] = []
        self.by_utt: dict[int, dict] = {}
        self.dropped: dict[str, int] = {}
        self.counts = {"reconnects": 0, "barge_ins": 0, "false_holds": 0, "actions": 0, "refused": 0,
                       "cancelled": 0}
        self.phone_stats: dict = {}
        self.pump: asyncio.Task | None = None
        self.timer: asyncio.Task | None = None
        self.closing: str | None = None
        self.bye_utt: int | None = None
        self.last_state = ""
        self.unclear_run = 0
        self.cut: set[int] = set()           # utterances the caller spoke over: never "played"
        self.whole: set[int] = set()         # utterances the engine sent to their end
        self.touched: set[str] = set()       # chats this call sent to or started
        self.notices: list[tuple] = []       # what to say once nothing is pending
        self.said: list[dict] | None = [] if self.server.cfg.talk_transcript else None

    # ── to the phone ──────────────────────────────────────────────────────
    async def tell(self, t: str, **data) -> None:
        if t == "caption" and self.said is not None and (data.get("final") or data.get("dropped")):
            self.said.append({"s": round(time.time() - self.started, 1), **data})
        ws = self.ws
        if ws is None:
            return
        try:
            await ws.send_text(json.dumps({"t": t, **data}, ensure_ascii=False))
        except Exception:
            pass

    async def state(self, s: str) -> None:
        if s != self.last_state:
            self.last_state = s
            await self.tell("state", s=s)

    def say(self, key: str, tag: str | None = None, **kw) -> None:
        text = self.phrases.t(self.lang, key, **kw)
        self.engine.op("say", text=text, lang=self.lang if self.phrases.has(self.lang) else "en", tag=tag or key)

    # ── life ──────────────────────────────────────────────────────────────
    async def start(self) -> None:
        state, names = self.snap.build()
        cfg = {"call": self.id, "lang": self.lang, "langs": list(self.langs), "codec": self.codec,
               "system": RULES, "shots": self.phrases.shots(), "state": state, "hints": self._hints(names),
               "noise": self.phrases.noise(), "trailing": self.phrases.trailing(),
               "pronunciations": self.phrases.pronunciations(),
               "voices": {"tr": self.server.cfg.talk_voice_tr, "en": self.server.cfg.talk_voice_en}}
        self.engine = await self.svc.link.open(cfg)
        self.pump = asyncio.ensure_future(self._from_engine())
        chat = next(iter(self.snap.chats.values()), None) if self.kind == "chat" else None
        if chat:
            self.say("greeting_chat", tag="greeting", title=_clip(chat.get("title"), 50))
        else:
            self.say("greeting")

    def _hints(self, names: str) -> dict:
        return {code: self.phrases.t(code, "hint", names=names) for code in self.langs}

    def refresh(self) -> None:
        state, names = self.snap.build()
        self.engine.op("state", text=state, hints=self._hints(names))

    async def end(self, reason: str) -> None:
        if self.closing:
            return
        self.closing = reason
        self.svc.calls.pop(self.id, None)
        for t in (self.pump, self.timer):
            if t and t is not asyncio.current_task():
                t.cancel()
        if self.engine:
            self.engine.close()
            self.svc.link.done()
        await self.tell("bye", reason=reason)
        ws, self.ws = self.ws, None
        if ws is not None:
            try:
                await ws.close(code=4401 if reason == "revoked" else 1000)
            except Exception:
                pass
        self._record(reason)

    def _record(self, reason: str) -> None:
        phone = [t["phone_ms"] for t in self.turns if t.get("phone_ms")]
        out = [t["out_ms"] for t in self.turns if t.get("out_ms")]
        row = {"call": self.id, "at": round(self.started), "s": round(time.time() - self.started, 1),
               "kind": self.kind, "lang": self.lang, "codec": self.codec, "device": getattr(self.dev, "id", None),
               "ended": reason, "turns": len(self.turns),
               "phone_ms_median": round(statistics.median(phone)) if phone else None,
               "phone_ms_p90": round(sorted(phone)[int(len(phone) * 0.9)]) if phone else None,
               "engine_ms_median": round(statistics.median(out)) if out else None,
               "dropped": self.dropped, **self.counts, "phone": self.phone_stats, "turn_log": self.turns[-200:]}
        if self.said is not None:
            row["said"] = self.said[-400:]
        log.info("call %s ended (%s): %.0f s, %d turns, end of speech to first sound: phone median %s ms, "
                 "engine median %s ms, dropped %s, %s", self.id, reason, row["s"], row["turns"],
                 row["phone_ms_median"], row["engine_ms_median"], self.dropped or "none", self.counts)
        try:
            path = self.svc.log_path
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("could not write the call log: %s", exc)

    # ── from the phone ────────────────────────────────────────────────────
    async def attach(self, ws: WebSocket, resumed: bool) -> None:
        old, self.ws = self.ws, ws
        if old is not None and old is not ws:
            try:
                await old.close()
            except Exception:
                pass
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if resumed:
            self.counts["reconnects"] += 1
        await self.tell("ready", call=self.id, codec=self.codec, up_rate=wire.UP_RATE, down_rate=wire.DOWN_RATE,
                        frame_ms=wire.FRAME_MS, lang=self.lang, resumed=resumed, v=wire.VERSION)
        if self.pending:
            await self._show_pending()

    def detach(self, ws: WebSocket) -> None:
        if self.ws is not ws or self.closing:
            return
        self.ws = None

        async def lapse():
            await asyncio.sleep(DETACHED_S)
            await self.end("lost")
        self.timer = asyncio.ensure_future(lapse())

    async def from_phone(self, ws: WebSocket) -> None:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(msg.get("code") or 1000)
            data = msg.get("bytes")
            if data is not None:
                up = wire.unpack_up(data)
                if up and self.engine:
                    self.last_audio_t = up[1] + wire.FRAME_MS
                    self.engine.audio(up[1], up[2])
                continue
            try:
                m = json.loads(msg.get("text") or "{}")
            except ValueError:
                continue
            if await self.from_phone_message(m):
                return

    async def from_phone_message(self, m: dict) -> bool:
        """One control message. True when it ended the call."""
        t = m.get("t")
        if t == "ping":
            await self.tell("pong", n=m.get("n"))
        elif t == "first":
            row = self.by_utt.get(m.get("utt"))
            if row is not None and isinstance(m.get("ms"), (int, float)) and 0 < m["ms"] < 60000:
                row["phone_ms"] = int(m["ms"])
        elif t == "played":
            self.engine.op("played", utt=m.get("utt"))
            # Only an utterance that was sent whole and not cut can have been
            # heard out; a phone reports a dropped one as finished too.
            if (self.pending and self.pending.readback_utt == m.get("utt") and m.get("utt") in self.whole
                    and m.get("utt") not in self.cut):
                self.pending.played = True
                stamp = m.get("t_ms")
                # Older phones do not report the playback clock. Leave a
                # conservative capture margin; a fresh spoken answer still works.
                self.pending.played_t = (float(stamp) if isinstance(stamp, (int, float)) and stamp >= 0
                                         else self.last_audio_t + 500)
            if self.bye_utt is not None and m.get("utt") == self.bye_utt:
                await self.end("bye")
                return True
        elif t == "confirm" and self.pending:
            # A tap on the screen: as explicit as an answer gets, for the
            # proposal that was on the screen. A tap that names another one
            # (or none) arrived late, for something that is no longer there.
            if m.get("id") != self.pending.id:
                return False
            if not await self._paired():
                return True
            if m.get("yes") is True:
                await self._run()
            else:
                await self._cancel("cancelled")
        elif t == "stats":
            self.phone_stats = {k: v for k, v in m.items() if k != "t"}
        elif t == "bye":
            await self.end("hangup")
            return True
        return False

    # ── from the engine ───────────────────────────────────────────────────
    async def _from_engine(self) -> None:
        try:
            async for kind, v in self.engine.events():
                if kind == "audio":
                    ws = self.ws
                    if ws is not None:
                        self.out_seq += 1
                        try:
                            await ws.send_bytes(wire.pack_down(self.out_seq, v[0], v[1]))
                        except Exception:
                            pass
                    continue
                await self._event(v)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("call %s: engine pump failed", self.id)
        if not self.closing:
            await self.tell("error", message="the talk engine stopped")
            await self.end("engine")

    async def _event(self, ev: dict) -> None:
        name = ev.get("ev")
        if name == "speech":
            await self.state("hearing" if ev.get("on") else "thinking")
        elif name in ("hold", "resume", "flush"):
            if name == "flush":
                self.counts["barge_ins"] += 1
                self._was_cut(ev.get("utt"), through=True)
            elif name == "resume":
                self.counts["false_holds"] += 1
            await self.tell(name, utt=ev.get("utt"))
        elif name == "heard":
            await self._heard(ev)
        elif name == "line":
            await self._line(ev)
        elif name == "utt":
            turn = ev.get("turn")
            if turn:
                row = {"utt": ev["utt"], **turn}
                self.turns.append(row)
                self.by_utt[ev["utt"]] = row
            if self.pending and ev.get("tag") == "readback":
                self.pending.readback_utt = ev["utt"]
            await self.tell("utt", utt=ev["utt"], eos_t=ev.get("eos_t"))
            await self.tell("caption", who="divan", text=ev.get("text") or "")
            await self.state("speaking")
        elif name == "utt_end":
            if ev.get("text"):
                await self.tell("caption", who="divan", text=ev["text"], final=True)
            if ev.get("cut"):
                self._was_cut(ev.get("utt"))
            elif ev.get("utt") not in self.cut:
                self.whole.add(ev.get("utt"))
            await self.tell("utt_end", utt=ev.get("utt"), cut=bool(ev.get("cut")))
            if ev.get("tag") == "bye":
                self.bye_utt = ev.get("utt")
                # the phone says when it has played it; do not wait for ever
                asyncio.get_running_loop().call_later(4.0, lambda: asyncio.ensure_future(self.end("bye")))
            await self.state("listening")

    def _was_cut(self, utt, through: bool = False) -> None:
        """Utterance `utt` was cut. A flush drops everything up to the one it
        names (`through`), so a read-back that came before its question goes
        with it, even if the engine had finished sending it."""
        self.cut.add(utt)
        self.whole.discard(utt)
        p = self.pending
        if p is None or p.readback_utt is None or p.played:
            return
        if p.readback_utt == utt or (through and isinstance(utt, int) and 0 <= utt - p.readback_utt < 64):
            self.cut.add(p.readback_utt)
            self.whole.discard(p.readback_utt)
            p.cut, p.played = True, False

    async def _paired(self) -> bool:
        """Whether this phone is still paired, as the file says now. A call
        opened before a revoke must not go on acting for a device that is gone."""
        if self.server._still_paired(self.dev.id):
            return True
        log.warning("call %s: its device was revoked; closing", self.id)
        self.pending = None
        await self.end("revoked")
        return False

    async def _heard(self, ev: dict) -> None:
        drop = ev.get("dropped")
        if drop == "lost":
            # The engine could not recognise what was said (it failed, or the
            # clip ran to the cap and its turn was taken): say so, rather than
            # leave somebody waiting for an answer to words nobody has.
            self.dropped[drop] = self.dropped.get(drop, 0) + 1
            self.say("lost_words")
            await self.state("listening")
            return
        if drop:
            self.dropped[drop] = self.dropped.get(drop, 0) + 1
            await self.tell("caption", who="you", text=ev.get("text") or "", dropped=drop)
            await self.state("listening")
        else:
            await self.tell("caption", who="you", text=ev.get("text") or "", final=True)
        p = self.pending
        if p is None or ev.get("mode") != "confirm":
            return
        if ev.get("proposal") != p.id:
            return
        if p.expired():
            await self._cancel("lapsed")
            return
        onset = ev.get("speech_t")
        after = (ev.get("proposal") == p.id and p.played_t is not None
                 and isinstance(onset, (int, float)) and onset > p.played_t)
        what = policy.decide(p, self.phrases.answer(ev.get("text") or ""), ev.get("conf") or {}, drop,
                             after_readback=after)
        log.info("call %s: %s pending, heard an answer -> %s (played=%s conf=%s dropped=%s)", self.id, p.verb, what,
                 p.played, ev.get("conf"), drop)
        if what == "run":
            if await self._paired():
                await self._run()
        elif what == "cancel":
            await self._cancel("cancelled")
        elif what == "again":
            p.asked_again += 1
            if p.cut and p.readback:
                # The read-back was spoken over, so it was not heard: say it again.
                p.cut, p.readback_utt = False, None
                key, ask, kw = p.readback
                self.say(key, tag="readback", **kw)
                if ask:
                    self.say(ask, tag="ask")
            else:
                self.say("yes_or_no")
        elif what == "other":
            # Not an answer: the proposal is gone, and what was said is heard afresh.
            self.pending = None
            self.engine.op("mode", mode="talk")
            self.engine.op("note", said="(the caller did not confirm; nothing was done)", reply="SAY ?")
            await self._show_pending()
            self.engine.op("respond", text=ev.get("text") or "", lang=ev.get("lang") or self.lang,
                           eos_t=ev.get("eos_t") or 0)

    async def _line(self, ev: dict) -> None:
        self.lang = ev.get("lang") if ev.get("lang") in self.langs else self.lang
        kind = ev.get("kind")
        if kind == "say":
            self.unclear_run = 0
            return
        if kind == "unclear" and self.phrases.farewell(ev.get("said") or "") and len((ev.get("said") or "").split()) <= 6:
            # A short sentence with a farewell in it is a goodbye, whatever the model made of it.
            return self.say("bye", tag="bye")
        if kind == "unclear":
            self.unclear_run += 1
            # Say so once; after that silence is kinder than a refrain.
            if self.unclear_run == 1 and len((ev.get("said") or "").split()) >= 2:
                self.say("unclear")
            else:
                await self.state("listening")
            return
        self.unclear_run = 0
        said = ev.get("said") or ""
        if ev.get("verb") == "bye" and not self.phrases.farewell(said):
            # A model's guess that the caller is leaving does not end a call.
            log.info("call %s: no farewell was heard; staying", self.id)
            await self.state("listening")
            return
        text = ev.get("text") or ""
        if ev.get("verb") != "bye" and self.phrases.answer(said) != "other":
            # A bare yes or no with nothing to answer is not an instruction.
            await self.state("listening")
            return
        if ev.get("verb") in ("send", "start") and text:
            text = faithful(text, said)
        await self._propose(ev.get("verb") or "", ev.get("target") or "", text)

    # ── proposing, confirming, doing ──────────────────────────────────────
    async def _propose(self, verb: str, target: str, text: str) -> None:
        self.refresh()
        if verb == "bye":
            self.say("bye", tag="bye")
            return
        p = policy.Pending(verb=verb, lang=self.lang, text=_clip(text, 600))
        if verb == "start":
            p.project = self.snap.project(target)
            if not p.project:
                return self.say("no_project")
            if not p.text:
                return self.say("empty")
            self._stage(p, "readback_start", "ask_start", project=p.project["name"], text=p.text)
        elif verb in ("send", "approve", "deny", "stop"):
            chat = self.snap.chat(target)
            if not chat:
                return self.say("no_chat")
            p.chat_id, p.title = chat["id"], _clip(chat.get("title"), 50)
            if verb == "send":
                if not p.text:
                    return self.say("empty")
                self._stage(p, "readback_send", "ask_send", title=p.title, text=p.text)
            elif verb == "stop":
                if chat.get("status") not in BUSY:
                    return self.say("not_running", title=p.title)
                self._stage(p, "readback_stop", None, title=p.title)
            else:
                ap = self.snap.approvals.get(chat["id"])
                if not ap:
                    return self.say("no_approval", title=p.title)
                if ap["refusal"]:
                    self.counts["refused"] += 1
                    log.info("call %s: approval in %s is not for a voice (%s)", self.id, chat["id"], ap["refusal"])
                    await self.tell("open", chat_id=chat["id"], request_id=ap["request_id"])
                    return self.say("app_only")
                p.request_id, p.text = ap["request_id"], ap["what"]
                self._stage(p, f"readback_{verb}", None, title=p.title, what=ap["what"])
        else:
            self.say("unclear")
            return
        await self._show_pending()

    def _stage(self, p: policy.Pending, readback: str, ask: str | None, **kw) -> None:
        self.pending = p
        p.readback = (readback, ask, kw)
        self.engine.op("mode", mode="confirm", proposal=p.id)
        self.say(readback, tag="readback", **kw)
        if ask:
            self.say(ask, tag="ask")

        async def lapse() -> None:
            # A proposal does not wait for ever: a "yes" a minute later would
            # be a yes to something the caller has stopped thinking about.
            await asyncio.sleep(policy.PENDING_S)
            if self.pending is p and not self.closing:
                await self._cancel("lapsed")
        asyncio.ensure_future(lapse())

    async def _show_pending(self) -> None:
        p = self.pending
        if p is None:
            await self.tell("pending", verb=None)
        else:
            await self.tell("pending", verb=p.verb, title=p.title or (p.project or {}).get("name") or "",
                            text=p.text, chat_id=p.chat_id, id=p.id)

    async def _cancel(self, key: str) -> None:
        self.pending = None
        self.counts["cancelled"] += 1
        self.engine.op("mode", mode="talk")
        self.engine.op("note", said="(the caller did not confirm; nothing was done)", reply="SAY ?")
        self.say(key)
        await self._show_pending()
        self._tell_notices()

    async def _run(self) -> None:
        p, self.pending = self.pending, None
        self.engine.op("mode", mode="talk")
        await self._show_pending()
        srv, dev = self.server, self.dev
        try:
            if p.verb == "send":
                await srv.h_chat_send(dev, {"chat_id": p.chat_id, "text": p.text})
                self.touched.add(p.chat_id)
            elif p.verb == "start":
                chat = await srv.h_chat_create(dev, {"cwd": p.project["path"]})
                await srv.h_chat_send(dev, {"chat_id": chat["id"], "text": p.text})
                self.touched.add(chat["id"])
            elif p.verb == "stop":
                await srv.h_chat_interrupt(dev, {"chat_id": p.chat_id})
            elif p.verb in ("approve", "deny"):
                # Looked at again now: what waits there may have changed since it was read out.
                self.snap.build()
                ap = self.snap.approvals.get(p.chat_id)
                if not ap or ap["request_id"] != p.request_id:
                    return self.say("no_approval", title=p.title)
                if ap["refusal"]:
                    self.counts["refused"] += 1
                    await self.tell("open", chat_id=p.chat_id, request_id=ap["request_id"])
                    return self.say("app_only")
                await srv.h_approval_respond(dev, {"chat_id": p.chat_id, "request_id": p.request_id,
                                                   "decision": "allow" if p.verb == "approve" else "deny"})
        except Exception as exc:
            log.warning("call %s: %s failed: %s", self.id, p.verb, exc)
            self.engine.op("note", said=f"(the {p.verb} failed)", reply="SAY ?")
            return self.say("failed")
        self.counts["actions"] += 1
        log.info("call %s: %s done by voice (chat %s)", self.id, p.verb, p.chat_id or "new")
        self.engine.op("note", said=f"(the caller confirmed; the {p.verb} was done)", reply="SAY ?")
        self.say(f"done_{p.verb}")
        self.refresh()
        self._tell_notices()

    # ── what happens in the chats while the call is up ────────────────────
    def notice(self, event: dict) -> None:
        """A chat this call cares about finished a turn or wants an approval:
        say so, briefly. In a chat's own call, that is the chat's answer."""
        chat_id, kind = event.get("chat_id"), event.get("event")
        mine = chat_id == self.chat_id if self.kind == "chat" else chat_id in self.touched
        if not mine or self.closing or self.engine is None:
            return
        chat = self.server.db.get_chat(chat_id) or {}
        title = _clip(chat.get("title"), 50)
        if kind == "turn.done":
            said = ""
            if self.kind == "chat":
                for ev in self.server.db.tail_events(chat_id, ("message.user", "message.assistant"), limit=6):
                    if ev.get("event") == "message.user":
                        break
                    said = spoken_reply((ev.get("data") or {}).get("text") or "")
                    if said:
                        break
            self.notices.append(("note_reply", {"title": title, "text": said}) if said
                                else ("note_done", {"title": title}))
        elif kind == "approval.request":
            d = event.get("data") or {}
            what = policy.spoken(d.get("tool") or "", d.get("input") or {}, chat.get("cwd"))
            self.notices.append(("note_approval", {"title": title, "what": what or d.get("tool") or ""}))
        else:
            return
        self._tell_notices()

    def _tell_notices(self) -> None:
        if self.pending is not None or not self.notices:
            return                      # never over a question that is waiting for its yes
        self.refresh()
        for key, kw in self.notices[-2:]:
            self.say(key, tag="notice", **kw)
        self.notices.clear()


class TalkService:
    def __init__(self, server, home: Path):
        self.server, self.home = server, home
        self._link: EngineLink | None = None
        self.calls: dict[str, TalkCall] = {}
        self.log_path = home / "logs" / "talk.jsonl"

    @property
    def link(self) -> EngineLink:
        if self._link is None:
            self._link = EngineLink(self.home, getattr(self.server.cfg, "talk_engine", "") or "")
        return self._link

    PER_DEVICE = 2          # a call and one being redialled; more is a phone gone wrong

    def room_for(self, dev) -> bool:
        return sum(1 for c in self.calls.values() if c.dev.id == dev.id and not c.closing) < self.PER_DEVICE

    async def close_revoked(self) -> int:
        """End every call whose device is no longer paired (`server.close_revoked`)."""
        gone = 0
        for call in list(self.calls.values()):
            if call.dev.id not in self.server.cfg.devices:
                await call.end("revoked")
                gone += 1
        return gone

    def observe(self, event: dict) -> None:
        """Every event the daemon broadcasts passes here; a call is told of the
        two that matter to somebody on the phone."""
        if self.calls and event.get("event") in ("turn.done", "approval.request"):
            for call in list(self.calls.values()):
                try:
                    call.notice(event)
                except Exception:
                    log.exception("call %s: notice failed", call.id)

    async def endpoint(self, ws: WebSocket) -> None:
        srv = self.server
        dev, why = srv._auth(ws)
        if why == "forged_tunnel":
            await ws.close(code=1008)
            return
        await ws.accept()
        if dev is None:
            await ws.close(code=4401, reason=why)
            return
        if not getattr(srv.cfg, "talk", False) or not can_run(getattr(srv.cfg, "talk_engine", "") or ""):
            await ws.send_text(json.dumps({"t": "error", "message": "calls are switched off on this computer"}))
            await ws.close(code=4403)
            return
        call: TalkCall | None = None
        try:
            hello = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
            if hello.get("t") != "hello":
                raise ValueError("no hello")
            call = self.calls.get(str(hello.get("resume") or ""))
            if call is not None and (call.closing or call.dev.id != dev.id):
                call = None
            if call is None:
                # A new call from a phone whose earlier call lost its socket
                # and was not taken up again: that one is over.
                for old in [c for c in self.calls.values() if c.dev.id == dev.id and c.ws is None and not c.closing]:
                    await old.end("lost")
                if not self.room_for(dev):
                    await ws.send_text(json.dumps({"t": "error", "message": "this phone already has calls open"}))
                    await ws.close(code=4429)
                    return
                call = TalkCall(self, dev, hello)
                self.calls[call.id] = call
                call.ws = ws
                await call.tell("preparing")
                try:
                    await call.start()
                except RuntimeError as exc:
                    log.warning("call refused: %s", exc)
                    await call.tell("error", message=str(exc))
                    await call.end("engine")
                    return
                await call.attach(ws, False)
            else:
                await call.attach(ws, True)
            log.info("call %s %s: %s, %s, %s", call.id, "resumed" if call.counts["reconnects"] else "opened",
                     call.kind, call.lang, call.codec)
            await call.from_phone(ws)
        except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, RuntimeError):
            pass
        except Exception:
            log.exception("talk socket failed")
        finally:
            if call is not None:
                call.detach(ws)

    async def stop(self) -> None:
        for call in list(self.calls.values()):
            await call.end("shutdown")
        if self._link is not None:
            await self._link.stop()
