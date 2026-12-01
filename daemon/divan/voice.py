"""The live voice session: a phone call that streams both ways.

The old call (`call.*`, see call.py) is half duplex: the phone decides the
caller has finished after 800 ms of quiet, sends text, waits for a whole answer
and reads it out. The measurements in docs/voice-quality-baseline.md show what
that costs: thinking pauses cut in half, a chat call silent for the length of
an agent's turn. This module is the replacement the plan
(docs/voice-quality-plan.md) chose, option B:

- The phone streams microphone PCM (`voice.audio`). **The daemon owns turns**:
  it runs the level detector and the turn rule measured as `bench.Plan`
  (reply after 700 ms of quiet, 1800 ms when the words trail off on a joining
  word, commit after 2500 ms) and it alone hands out turn ids.
- Recognition is eager. A short pause starts a transcription of what has been
  said so far on the small model, so by the time the 700 ms soft end arrives
  the words are usually already there; the default (turbo) model writes the
  words an agent will receive, inside the commit window.
- The answer is speculative: it starts at the soft end and streams out of a
  fast conversational layer (Haiku, thinking off) one clause at a time as
  `voice.say`. Speech that resumes before the commit cancels it, and the turn
  grows under a new id.
- **Commit is the only gate to execution.** The fast layer's tools only record
  an intent; nothing reaches a chat, starts work or answers an approval until
  the turn is committed, and then it goes through the server's own
  `_concierge_actions` — the same path the phone's buttons use, with the same
  accounts, permission modes and approvals. What is said about it is a fixed
  line built from what the action returned, never the model's own claim.
- Progress while an agent works comes from that agent's real events only.

Everything that needs a model is behind two small interfaces, `Recognizer`
and `Brain`, so `scripts/test_voice.py` can replay the bench fixtures through
a real socket with stand-ins and `scripts/voice_bench/voice_session.py` with
the real ones.

This module holds Turkish words for the same reason call.py does: what the
daemon says aloud is data in the language of the call.
"""
from __future__ import annotations

import array
import asyncio
import base64
import itertools
import json
import logging
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, AsyncIterator, Awaitable, Callable, Protocol

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    create_sdk_mcp_server,
    tool,
)

from . import call as callmod
from . import engine_client
from . import lang
from .call import Concierge, NoRoom, _is_limit, _Limited, no_room, spoken_reply, last_reply
from .call_record import CallRecorder
from .config import CONFIG_DIR
from .errors import Err
from .providers.claude import ACCOUNT_ENV, MODEL_ALIASES

log = logging.getLogger("rac.voice")

# The Turkish words and lines of the session (tr/daemon/voice.json); {} without
# the pack, and then a call is held in English.
_TR = lang.load("tr", "daemon/voice")
# Dotted capital I and dotless small i, for Turkish case folding.
_CAP_DOTTED_I, _SMALL_DOTLESS_I = "\u0130", "\u0131"

# ── audio and the turn rule ──────────────────────────────────────────────────
RATE = 16000
FRAME_MS = 20
FRAME = RATE * FRAME_MS // 1000          # samples per detector frame

SPEECH_DB = -45.0       # a frame this loud is speech while nothing is playing
MIN_SPEECH_MS = 60      # ... once there have been this many milliseconds of it
BARGE_DB = -35.0        # while the phone plays: above the echo its canceller lets through
BARGE_MIN_MS = 120      # ... and this long, so a click is not a caller

PRE_STT_MS = 300        # quiet after which the words so far are transcribed, before anyone needs them
REPLY_MS = 700          # bench.Plan.reply_ms
UNFINISHED_MS = 1800    # bench.Plan.unfinished_ms
COMMIT_MS = 2500        # bench.Plan.commit_ms
FINAL_STT_MS = 1200     # quiet after which the commit's (slower, better) transcription starts
PREROLL_MS = 300        # audio kept before the first loud frame: a soft onset is still a word
PAD_MS = 200            # audio kept after the last loud frame, for the same reason at the end
MAX_TURN_MS = 60_000    # an utterance longer than this is committed where it stands
LOST_SPEECH_MS = 400    # speech cut off by a dropped socket that is worth asking for again

# With the shared engine's turn model (voice_engine.py, Smart Turn v3): the
# audio itself says whether a sentence is finished. Checked after this much
# quiet; a finished one is answered at once and committed sooner, an
# unfinished one gets the longer wait. Without the engine the fixed rule above
# stands unchanged.
TURN_CHECK_MS = 200
TURN_AUDIO_S = 8                 # all the turn model looks at
COMPLETE_P = 0.5
COMMIT_COMPLETE_MS = 1500
INCOMPLETE_REPLY_MS = 1200

READY_CAP_S = 3.0       # the daemon says nothing on its own until the phone's player is live, or this long
RESUME_S = 30.0         # a dropped session can be picked up again for this long
PROGRESS_GAP_S = 20.0   # at most one progress line this often...
PROGRESS_GAP_MAX_S = 60.0   # ... the gap doubling after each line of the same agent turn, up to this
ACK_AFTER_S = 0.5       # an action not answered this long after the commit gets an "OK" first
STT_TIMEOUT_S = 15.0
ENGINE_STT_TIMEOUT_S = 5.0
FIRST_TOKEN_TIMEOUT_S = 12.0
REPLY_TIMEOUT_S = 30.0
RETRIES = 1             # one more try for a recogniser or a reply that failed
KEEP_WARM_S = 300.0     # a hung-up call's fast layer is kept this long for the next call
SPOKEN_WORDS = callmod.SPOKEN_WORDS

# Small for the reply, the default model for what an agent receives (§5.4 of
# the plan): 7.0% and 3.9% WER on the fixtures with the vocabulary prompt.
FAST_STT_MODEL = os.environ.get("DIVAN_VOICE_STT_MODEL", "").strip() or "mlx-community/whisper-small-mlx"
VOCAB = "Claude, Codex, daemon, commit, build, deploy, branch, merge, TestFlight, Xcode, Expo, ticket."

# The fast layer: Haiku with thinking off, first sentence 1.17 s median against
# Sonnet's 3 s (docs/voice-bench/llm.json).
FAST_MODEL = os.environ.get("DIVAN_VOICE_MODEL", "").strip() or "haiku"



def frame_db(samples) -> float:
    if not samples:
        return -100.0
    ms = sum(s * s for s in samples) / len(samples)
    return 10 * math.log10(ms / (32768.0 ** 2)) if ms > 0 else -100.0


# The same words `bench.HANGING` holds (test_voice.py checks they agree): a pause
# after one of these is a breath in the middle of a Turkish sentence. From the
# pack; without it only a trailing clause mark keeps the turn open.
HANGING = set(_TR.get("hanging") or ())


def fold_tr(text: str) -> str:
    """Lower case the Turkish way: `str.lower()` turns the plain capital I into
    a dotted i and the dotted capital into i plus a combining dot."""
    return text.replace("I", _SMALL_DOTLESS_I).replace(_CAP_DOTTED_I, "i").lower()


def _words_tr(text: str) -> list[str]:
    text = fold_tr(text)
    text = re.sub(r"[’'`]", "", text)
    return re.sub(r"[^\w\s]", " ", text).split()


def sounds_unfinished(text: str) -> bool:
    stripped = text.rstrip()
    if not stripped:
        return False
    if stripped.endswith((",", ";", ":", "-", "…")):
        return True
    words = _words_tr(stripped)
    return bool(words) and words[-1] in HANGING


# ── what is said, and how it is cut ─────────────────────────────────────────
# A piece ends at a clause mark followed by a space: at the end of the text so
# far nobody knows yet whether "3," is "3,5". The first piece may be a clause
# of three words or more, which is what gets the first sound out early; later
# ones are whole sentences, which is what keeps the voice from sounding chopped.
_CLAUSE = re.compile(r"[,;:.!?…—]\s")
_SENTENCE_MARK = re.compile(r"[.!?…]\s")


def cut(buf: str, first: bool) -> tuple[str | None, str]:
    for m in (_CLAUSE if first else _SENTENCE_MARK).finditer(buf):
        head = buf[:m.start() + 1].strip()
        if not first or len(head.split()) >= 3 or buf[m.start()] in ".!?…":
            return head, buf[m.end():]
    return None, buf


# The fast layer may not claim an action (plan §5): with thinking off, the
# concierge once said it had sent a message with no tool call behind it. Its
# tools only record intents, and what is said about them is built from the
# result below — so any first-person claim of having done something in its own
# text is false by construction, and is dropped rather than spoken.
# English: an action verb in the first person, in the forms a model uses for
# it. The pack adds the Turkish forms (a first-person verb done, doing or about
# to do, and an English verb made Turkish the way the model mixes them, seen in
# the #149 and #151 runs) in front.
_CLAIM_EN = (r"\bi(?:'ve| have|'ll| will|'m| am)? (?:sent|started|stopped|approved|denied|told|asked|fixed|ran|"
             r"forwarded|send|start|stop|forward|tell|ask|check|look|sending|starting|stopping|forwarding|"
             r"checking|looking|running)\b")
_CLAIM = re.compile("|".join(p for p in (_TR.get("claim"), _CLAIM_EN) if p), re.I)


def claims_action(text: str) -> bool:
    return bool(_CLAIM.search(text))


# On a chat call a request goes to that chat (plan §5). Haiku with thinking off
# usually calls forward_to_chat for one, but in the #151 end-to-end run it took
# a spoken self-correction (run the tests, no wait, finish the build first) for
# a status and answered it, three runs out of three, and the chat never heard
# it. So a plain Turkish request is forwarded by rule, without asking the
# model: an action verb as a command or as a polite question. The pattern is
# the pack's; without it nothing is forwarded by rule. It only decides *where*
# the caller's own words go; the chat's agent still runs them under its own
# permission mode.
_REQUEST = re.compile(_TR["request"], re.I) if _TR.get("request") else None


def is_request(text: str) -> bool:
    return bool(_REQUEST is not None and _REQUEST.search(fold_tr(text)))


LINES = {
    "en": {
        "ack": ["OK.", "Right, one moment.", "Got it, passing it on."],
        "sent": "Sent to the chat.",
        "queued": "Sent; it will get to it after what it is doing.",
        "started": "Started a new chat in {where}.",
        "allowed": "Allowed.",
        "denied": "Denied.",
        "stopped": "Stopped it.",
        "danger": "That one is destructive; it has to be approved in the app.",
        "failed": "I couldn't do that.",
        "no_chat_running": "That chat is not running right now.",
        "tool": {"Bash": "It is running a command.", "Edit": "It is changing files.",
                 "Write": "It is changing files.", "Read": "It is reading the code.",
                 "Grep": "It is reading the code.", "Glob": "It is reading the code.",
                 "*": "Still working."},
        "approval": "The chat is waiting for approval to {what}. Shall I allow it?",
        "approval_danger": "The chat is waiting for approval of something destructive; that one is approved in the app.",
        "approval_what": {"Bash": "run a command", "Edit": "change a file", "Write": "write a file",
                          "*": "take a step"},
        "turn_error": "The chat stopped with an error.",
        "unheard": "I couldn't make that out, could you say it again?",
        "offer": "Shall I hand that to a chat?",
        "no_reply": "I can't answer right now, try again in a moment.",
    },
}

if isinstance(_TR.get("lines"), dict):
    LINES["tr"] = _TR["lines"]

# Error codes a voice session can report (`voice.error`); the phone looks them
# up like any other code (errors.py).
E_STT = "voice_stt_failed"
E_REPLY = "voice_reply_failed"
E_NO_SESSION = "voice_no_session"
E_BAD_AUDIO = "voice_bad_audio"
E_NO_STT = "voice_no_transcriber"


# ── the two things that need a model ─────────────────────────────────────────
@dataclass
class Clip:
    """A stretch of the session's audio, and where it sits on its timeline."""
    pcm: bytes
    start_ms: int
    end_ms: int
    final: bool          # the commit's transcription, not the reply's


class Recognizer(Protocol):
    async def __call__(self, clip: Clip) -> str: ...


class Brain(Protocol):
    """The fast conversational layer.

    `reply` streams text deltas for one utterance and records an intent through
    `intend(verb, args)` for anything it wants done; it never acts. `cancel`
    stops a reply in flight; the next `reply` waits for its tail to drain."""

    def reply(self, text: str, lang: str, intend: Callable[[str, dict], None]) -> AsyncIterator[str]: ...

    async def cancel(self) -> None: ...

    async def warm(self) -> None: ...

    async def close(self) -> None: ...


class Whisper:
    """The daemon's own whisper (transcribe.py), on the small model for the
    reply and the default one for the commit."""

    def __init__(self, lang: str, engine: bool = False):
        self.lang = lang
        self.engine = engine       # the shared engine has whisper loaded

    async def __call__(self, clip: Clip) -> str:
        from . import transcribe
        if self.engine:
            try:
                text = await engine_client.client().stt(clip.pcm, clip.final, self.lang, VOCAB, ENGINE_STT_TIMEOUT_S)
                return text.strip() if text and transcribe.said(text) else ""
            except engine_client.EngineDown as exc:
                # For the rest of this call: an engine that failed once is not
                # waited on again, and the models here start loading now.
                if not transcribe.known():
                    raise           # no whisper here: the engine is all this call has
                log.info("voice: engine transcription failed (%s); transcribing here from now on", exc)
                self.engine = False
                transcribe.warm()
        model = None if clip.final else FAST_STT_MODEL
        r = await asyncio.wait_for(
            asyncio.to_thread(transcribe.pcm, clip.pcm, VOCAB, self.lang, model), STT_TIMEOUT_S)
        return ((r or {}).get("text") or "").strip()


VOICE_SYSTEM = """\
You are the voice of this computer on a live phone call. What you write is \
spoken aloud by a speech synthesizer clause by clause while you are still \
writing it, so the first few words have to be the answer.

Every question is preceded by a <state> block: a live snapshot of the coding \
sessions on this computer. Answer from it and nothing else; if it does not say, \
say you do not know. Never say a session is doing something the state does not \
show, and never mention the state block itself.

When the caller asks for something to be done — an instruction for a session, \
new work, an answer to an approval, stopping something — call the tool and \
write nothing at all. The system speaks the result itself, after the action has \
really happened. Never say that you sent, started, stopped or approved anything, \
and never promise to.

How to speak:
- One or two short sentences. One is usually better.
- No file paths, URLs, commands, code, markdown, lists or emoji. Round numbers.
- A session's title is a fragment of what somebody typed: say what it is about \
in a few words of your own, never read it out.
- Reply in the language you are told to, as it is spoken, not as it is written."""

CHAT_SYSTEM_EXTRA = """\
This call was made from inside one chat, whose state is in the <state> block. \
A request for that chat to do something goes to it with forward_to_chat: the \
caller's own words are sent, not yours. A question about how it is doing is \
answered from the state, without forwarding."""

# Repeated with every question on a chat call. With thinking off and the rule
# only in the system prompt, Haiku answered a spoken self-correction (run the
# tests, no wait, finish the build first) in the #151 end-to-end run with a
# status line about an idle chat instead of forwarding it.
CHAT_TURN_RULE = ("If this asks the chat to do anything, call forward_to_chat and write nothing. "
                  "Otherwise answer only from the state.")


def voice_system(home: str | None, chat_call: bool) -> tuple[str, bool]:
    """The fast layer's system prompt, and whether Hermes speaks."""
    hermes = callmod.hermes_installed(home)
    extra = "\n\n" + CHAT_SYSTEM_EXTRA if chat_call else ""
    system = f"{VOICE_SYSTEM}{extra}\n\n{callmod.manner(hermes)}"
    prof = callmod.profile(home)
    if prof:
        system += "\n\n" + prof
    return system, hermes


def turn_prompt(snap: str, text: str, lang: str, chat_call: bool) -> str:
    """One question as the fast layer receives it: the live state, the words,
    and the reminder of language (and, on a chat call, of routing)."""
    want = {"tr": "Answer in Turkish.", "en": "Answer in English."}.get(lang, "")
    if chat_call:
        want = f"{CHAT_TURN_RULE} {want}"
    return f"<state>\n{snap}\n</state>\n\n{text}\n\n({want})"


def _ok(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def chat_tools(intend_ref: Callable[[], Callable[[str, dict], None]]):
    """The chat call's three verbs, as intents."""

    @tool("forward_to_chat", "Send what the caller just said to this chat, as an instruction.", {})
    async def forward(_args: dict) -> dict:
        intend_ref()("forward", {})
        return _ok("noted; it is sent once the caller has finished speaking")

    @tool("answer_approval", "Answer the approval this chat is waiting on.",
          {"allow": Annotated[bool, "true to allow, false to deny"]})
    async def approve(args: dict) -> dict:
        intend_ref()("approve_chat", {"allow": bool(args.get("allow"))})
        return _ok("noted")

    @tool("stop_chat", "Stop what this chat is doing right now.", {})
    async def stop(_args: dict) -> dict:
        intend_ref()("stop_chat", {})
        return _ok("noted")

    return [forward, approve, stop]


CHAT_TOOL_NAMES = ["mcp__rac__forward_to_chat", "mcp__rac__answer_approval", "mcp__rac__stop_chat"]


def deferred_actions(intend_ref: Callable[[], Callable[[str, dict], None]]) -> callmod.Actions:
    """The general call's four verbs (`call.build_tools`), as intents. The tool
    resolves the session number to a chat id before this is reached."""

    async def send(chat_id: str, text: str) -> bool:
        intend_ref()("send", {"chat_id": chat_id, "text": text})
        return False

    async def start(project: str, instruction: str) -> str:
        intend_ref()("start", {"project": project, "instruction": instruction})
        return project

    async def approve(chat_id: str, allow: bool) -> None:
        intend_ref()("approve", {"chat_id": chat_id, "allow": allow})

    async def stop(chat_id: str) -> None:
        intend_ref()("stop", {"chat_id": chat_id})

    return {"send": send, "start": start, "approve": approve, "stop": stop}


class FastLayer(Concierge):
    """A warm Claude session per call that streams (plan §5).

    The concierge's machinery — account choice, plan fallback, the snapshot as
    `<state>`, recycling — with Haiku, thinking off and partial messages on.
    Its tools record intents (see `deferred_actions`); the session executes
    them, and only once the turn is committed."""

    def __init__(self, snapshot_fn, resolve_account, chat_id: str | None = None, **kw):
        super().__init__(snapshot_fn, resolve_account, actions=None, **kw)
        self.chat_id = chat_id
        self._intend: Callable[[str, dict], None] = lambda verb, args: None
        self._drain: asyncio.Task | None = None
        self._inflight = False

    def _options(self) -> ClaudeAgentOptions:
        env = {k: v for k, v in os.environ.items() if k not in ACCOUNT_ENV}
        home, account_env = self._resolve()
        env.update({k: v for k, v in (account_env or {}).items()
                    if k in ACCOUNT_ENV})
        if home:
            env["CLAUDE_CONFIG_DIR"] = home
        system, self._hermes = voice_system(home, bool(self.chat_id))
        ref = lambda: self._intend  # noqa: E731
        if self.chat_id:
            tools, names = chat_tools(ref), CHAT_TOOL_NAMES
        else:
            tools = callmod.build_tools(lambda: self._index, deferred_actions(ref))
            names = callmod.TOOL_NAMES
        return ClaudeAgentOptions(
            env=env, cwd=str(Path.home()), model=MODEL_ALIASES.get(FAST_MODEL, FAST_MODEL),
            system_prompt=system, tools=[],
            mcp_servers={"rac": create_sdk_mcp_server("rac", tools=tools)},
            allowed_tools=names, setting_sources=None, permission_mode="bypassPermissions",
            include_partial_messages=True, thinking={"type": "disabled"})

    async def cancel(self) -> None:
        """Interrupt the answer in flight. The CLI still sends that turn's tail,
        which must be read off before the next question or it would be taken as
        the next answer; it is drained in the background and the next reply
        waits for it (measured in the proof: this is part of the latency)."""
        if not self._inflight or self._client is None or (self._drain and not self._drain.done()):
            return
        client = self._client

        async def drain() -> None:
            try:
                async def tail():
                    await client.interrupt()
                    async for m in client.receive_response():
                        if isinstance(m, ResultMessage):
                            break
                await asyncio.wait_for(tail(), 10)
            except Exception as exc:
                log.info("voice: draining a cancelled reply failed (%s); reconnecting next time", exc)
                await self.close()
            self._inflight = False
        self._drain = asyncio.create_task(drain())

    async def reply(self, text: str, lang: str, intend: Callable[[str, dict], None]) -> AsyncIterator[str]:
        t0 = time.monotonic()
        self.timing = timing = {}
        if self._drain is not None:
            await self._drain
            self._drain = None
        timing["drain_ms"] = int((time.monotonic() - t0) * 1000)
        async with self._lock:
            timing["lock_ms"] = int((time.monotonic() - t0) * 1000)
            for _ in range(3):              # the account, and at most two that replace it
                try:
                    client = await self._ensure()
                    timing["ready_ms"] = int((time.monotonic() - t0) * 1000)
                except NoRoom as exc:
                    yield no_room(exc.until, lang)
                    return
                snap, self._index = self._snapshot()
                self._intend = intend
                self._inflight = True
                refused, failed, said = False, None, False
                try:
                    await client.query(turn_prompt(snap, text, lang, bool(self.chat_id)))
                    async for msg in client.receive_response():
                        if isinstance(msg, StreamEvent):
                            ev = msg.event
                            d = ev.get("delta") or {}
                            if ev.get("type") == "content_block_delta" and d.get("type") == "text_delta":
                                if not said:
                                    timing["first_token_ms"] = int((time.monotonic() - t0) * 1000)
                                said = True
                                yield d.get("text", "")
                            elif (ev.get("type") == "content_block_start" and said
                                  and (ev.get("content_block") or {}).get("type") == "text"):
                                yield " "           # two text blocks are two sentences
                        elif isinstance(msg, RateLimitEvent):
                            self._heard(msg.rate_limit_info)
                            refused = refused or msg.rate_limit_info.status == "rejected"
                        elif isinstance(msg, AssistantMessage):
                            refused = refused or msg.error == "rate_limit"
                        elif isinstance(msg, ResultMessage):
                            self._inflight = False
                            if msg.is_error:
                                failed = msg.result or "error"
                            break
                except (asyncio.CancelledError, GeneratorExit):
                    await self.cancel()
                    raise
                except Exception as exc:
                    self._inflight = False
                    await self.close()
                    if _is_limit(str(exc)) and self._on_limited is not None:
                        self._on_limited()
                        continue
                    raise
                finally:
                    self._intend = lambda verb, args: None
                if failed and (refused or _is_limit(failed)) and not said and self._on_limited is not None:
                    await self.close()
                    self._on_limited()
                    continue
                if failed:
                    raise RuntimeError(failed)
                self._turns += 1
                self._last = time.monotonic()
                return
            yield no_room(None, lang)


# ── the local fast layer ─────────────────────────────────────────────────────
# Conversation on the shared engine's local model; action on the CLI layer.
#
# The local model answers questions about the state: no CLI start-up, no
# network, and the state is computed while the caller is still talking
# (`prepare`), so the turn only adds their words. It is given no tools at all,
# so it cannot act, and nothing it says is taken for an action.
#
# Anything to be done goes to FastLayer, the CLI path the call has always used,
# with its tools and the same commit gate. A 9B local model with thinking off
# was measured choosing actions (bench of 2026-11-30, Qwen3.5 9B, 20 requests):
# told in prose it said "I allowed it" with no call behind it; made to decide
# first it acted on questions ("is anything left on Plane?" became a message to
# a session) and approved an approval nobody had mentioned. Actions wait for
# the commit anyway (1.5-2.5 s), so the CLI's slower first token is not what
# the caller waits on there, while every question is answered locally.
#
# Which way a turn goes is decided by the pack's patterns (`is_action`), not by
# the model: asked to open its answer with Answer or Task, it scored the two
# alike for questions and requests (Task ahead by 0.4-2.9 nats for both). A
# short reply right after a turn the CLI layer handled ("yes", "the second
# one") goes back to it, since that is where the question it answers was asked.
# A wrong guess costs time, never a wrong action: a question passed on is
# answered by the CLI, a request kept is only talked about (and a claim of
# having acted is dropped, as before).
FOLLOW_UP_WORDS = 4
# After the engine let a turn wait past its first-token limit (another job
# holding the GPU, say: an image being generated beside it made every step six
# times slower), turns go straight to the CLI layer for this long instead of
# each one waiting out the limit in silence first.
ENGINE_SLOW_S = 60.0
HISTORY_MAX = 20                  # messages
HISTORY_KEEP = 8
PREPARED_FOR_S = 20.0             # a state computed at the onset is used for this long
LOCAL_MAX_TOKENS = 160            # speech is cut at SPOKEN_WORDS anyway
# Greedy. At 0.3 the same question on the same state came back right on one
# call and wrong on the next (a count, a "no" to something the state does not
# show); scripts/voice_bench/answer_quality.py measured the two.
LOCAL_TEMPERATURE = 0.0

# The general call's own action pattern, wider than the chat call's `request`
# (telling, stopping, allowing). From the pack; without it only the chat call's
# `request` sends a turn on.
_ACT = re.compile(_TR["act"], re.I) if _TR.get("act") else None


def is_action(text: str) -> bool:
    return is_request(text) or bool(_ACT is not None and _ACT.search(fold_tr(text)))


UNCHANGED = "<state>unchanged since the last question</state>"


def local_head(snap: str | None, lang: str, chat_call: bool) -> str:
    """The question's message without the caller's words, which are appended
    after it: everything before them can be computed while they are spoken.
    `snap` None: the state is the one the previous question carried."""
    want = {"tr": "Turkish", "en": "English"}.get(lang, "")
    want = f"Answer in spoken {want}, in one or two short sentences." if want else ""
    state = UNCHANGED if snap is None else f"<state>\n{snap}\n</state>"
    return f"{state}\n\n({want})\n\nThe caller says:"


# The snapshot counts a running turn in seconds and the clock in minutes, so it
# is never the same twice. Rounded to the minute, most questions of a call find
# it unchanged and do not send it again: a turn then costs a few dozen tokens
# instead of five hundred, which is what lets two callers share one model.
_SECONDS = re.compile(r"\b(\d+)m \d+s\b")
_ONLY_SECONDS = re.compile(r"\b\d+s into this turn\b")


def steady(snap: str) -> str:
    return _ONLY_SECONDS.sub("under a minute into this turn", _SECONDS.sub(r"\1 minutes", snap))


# The snapshot is written for the CLI layer, which acts by number; the local
# model cannot act, and the line telling it how to only invites a promise.
# A 9B model also read "idle" as "waiting", and repeated a session's own
# first-person sentence as if it were the speaker's ("I archived 42 cards"), so
# those two are said in words it does not misread.
_ACT_BY_NUMBER = "Sessions are numbered; use the number when you act on one.\n"
_IDLE = re.compile(r" is idle, last active ")
# Idle is not success: a turn that crashed or was stopped is idle too.
_IDLE_WORDS = ((re.compile(r"\b(\d+) idle recently"), r"\1 not working now"),
               (re.compile(r"^IDLE, MOST RECENT FIRST$", re.M), "NOT WORKING NOW, MOST RECENT FIRST"),
               (re.compile(r", status idle\."), ", not working now (finished or stopped)."))
_SAID = re.compile(r"\b(?:It finished saying|Last thing it said): \"")
# A session's own spend: asked "how long has it been at it", the model read
# the dollars out. The lifetime total stays, said to be for all of them.
_SPENT = re.compile(r", \$\d+\.\d\d so far")
# "Queued" next to "waiting on the user" was read as one group: "three
# tickets queued, one of them waiting on you".
_QUEUED = re.compile(r"(\d+) ticket\(s\) queued, not started yet\.")
# Said once in the prompt, a calendar question still got "no meeting
# tomorrow"; said next to the facts, it holds better.
_NOT_HERE = ("Not known here: calendar, mail, messages, weather, usage limits, what one session cost, "
             "anything older than these sessions, and any result a session has not reported.")


def local_view(snap: str) -> str:
    """The state as the local model reads it: steady, without the CLI's
    instructions, and with idle and quoted words said plainly."""
    out = snap.replace(_ACT_BY_NUMBER, "")
    out = _IDLE.sub(" is not working now (finished or stopped), last active ", out)
    for rx, words in _IDLE_WORDS:
        out = rx.sub(words, out)
    out = _SAID.sub('Its last message, in which "I" is that session itself: "', out)
    out = _SPENT.sub("", out)
    out = _QUEUED.sub(r"\1 more ticket(s) lined up, not started yet.", out)
    return steady(out) + "\n\n" + _NOT_HERE


LOCAL_SYSTEM = """\
You are the voice of this computer on a live phone call with its owner. What \
you write is spoken aloud by a speech synthesizer while you write it, so the \
first words have to be the answer.

Every question comes after a <state> block: a live snapshot of the coding \
sessions and the ticket queue on this computer. It is all you know.
- Answer exactly what was asked, from the state. Take numbers and counts from \
the state as written; never work one out or guess one.
- If the state does not say (results, files, mail, calendar, weather, limits, \
what happened before it), say in a few words that you can't see that from \
here. Never fill the gap, and never answer no to something you cannot see.
- A quoted message is a session's own words: its "I" is that session and its \
"you" is the caller. Retell it in the third person, as what the session did.
- Asked how things are, say first what is waiting on the user.
- Asked whether something is risky or safe, say plainly what it would do and \
leave the judgement to the caller.
- Never mention the state block.

You cannot act yourself. If the caller tells you to do something, or answers a \
question a session or a ticket asked, reply with only the offer question given \
at the end of these instructions, word for word: if they say yes, the system \
passes it on. Never say you did, are doing or will do anything, and never say \
something was chosen, sent, allowed or started.

How to speak:
- One or two short sentences, the way a person says them on the phone. Give \
the fact, not a bare yes or no.
- A greeting or a thank-you gets a short, natural reply in kind; a greeting \
may add the one fact that matters most.
- Never repeat the caller's question back.
- No file paths, commands, code, markdown, lists or emoji: say what a command \
does instead. Round numbers.
- A session's or a ticket's title is a fragment of what somebody typed: say \
what it is about in a few words of your own, never read it out.
- Speak the caller's language as it is spoken, with correct grammar. Translate \
the state's English words (session, idle, running, queue); only developer \
words like commit, branch, build, deploy, merge, PR, test and ticket stay \
English. A session is a session or a chat, never a process.

Examples, in English here; you answer in the caller's language:
- "What's going on?" with a session waiting for permission to delete a folder \
and one working: "One is waiting for your permission to delete a folder; the \
other is working."
- A session said "I fixed the login bug and opened a PR": "It fixed the login \
bug and opened a PR."
- "How long has the build been going?": "About twenty minutes."
- "Did anyone call me?": "I can't see that from here."
- "Is the deploy done?" while it is still running: "Not yet, it's still \
running."
- "Use the blue one.": the offer question.
- "Thanks.": "You're welcome." "How are you?": "Fine, thanks."
"""


def offer_line(lang: str) -> str:
    """The one question the local model asks when it is told to act: the
    session's own offer line, so a yes to it can be recognised (`LocalBrain`)."""
    return LINES.get(lang, LINES["en"])["offer"]


def _offers(answer: str, lang: str) -> bool:
    words = lambda t: " ".join(_words_tr(t))  # noqa: E731
    return bool(answer) and words(offer_line(lang)) in words(answer)


def local_system(home: str | None, chat_call: bool, lang: str = "tr") -> tuple[str, bool]:
    hermes = callmod.hermes_installed(home)
    extra = ("\n\nThis call was made from inside one chat, whose state is in the <state> block. "
             "Speak of that chat in the third person; the caller is not the chat, and neither are you."
             if chat_call else "")
    system = f"{LOCAL_SYSTEM}{extra}\n\nThe offer question: {offer_line(lang)}\n\n{callmod.manner(hermes)}"
    prof = callmod.profile(home)
    if prof:
        system += "\n\n" + prof
    return system, hermes


class LocalBrain:
    """A Brain that talks on the shared engine and hands requests to the CLI
    layer (`cli_factory`), and the whole turn to it whenever the engine fails."""

    slow_until = 0.0              # shared by every call of this daemon (see ENGINE_SLOW_S)

    def __init__(self, snapshot_fn, home_fn, cli_factory: Callable[[], Brain], chat_id: str | None = None,
                 engine: "engine_client.EngineClient | None" = None, lang: str = "tr"):
        self._engine = engine
        self.lang = lang
        self._snapshot = snapshot_fn
        self._home = home_fn
        self._cli_factory = cli_factory
        self._cli: Brain | None = None
        self.chat_id = chat_id
        self.session = uuid.uuid4().hex[:12]
        self.history: list[dict] = []
        self._system: str | None = None
        self._hermes = False
        self._prepared: tuple[float, str] | None = None
        self._sent: str | None = None          # the state the last answered question carried
        self._cli_last = False                 # the last turn was the CLI layer's
        self._offered: str | None = None       # the question a local claim was about (see `reply`)
        self.timing: dict = {}

    @property
    def engine(self) -> "engine_client.EngineClient":
        return self._engine or engine_client.client()

    def _sys(self) -> str:
        if self._system is None:
            try:
                home = self._home()
            except Exception:
                home = None
            self._system, self._hermes = local_system(home, bool(self.chat_id), self.lang)
        return self._system

    def _head(self, snap: str, lang: str) -> str:
        return local_head(None if snap == self._sent else snap, lang, bool(self.chat_id))

    def _messages(self, content: str) -> list[dict]:
        return [{"role": "system", "content": self._sys()}, *self.history, {"role": "user", "content": content}]

    def cli(self) -> Brain:
        if self._cli is None:
            self._cli = self._cli_factory()
        return self._cli

    async def warm(self) -> None:
        """The system prompt into the engine, and the CLI layer started too:
        a request on the first turn should not wait for the CLI's start."""
        try:
            await self.engine.prefill(self.session, [{"role": "system", "content": self._sys()}, *self.history],
                                      None)
        except engine_client.EngineDown as exc:
            log.info("voice: engine warm-up failed (%s)", exc)
        try:
            await self.cli().warm()
        except Exception as exc:
            log.info("voice: CLI layer warm-up failed (%s)", exc)

    async def prepare(self, lang: str) -> None:
        """The caller has started to speak: compute the state they will ask
        about now, so their words are all that is left when they stop."""
        try:
            snap = local_view(self._snapshot()[0])
            self._prepared = (time.monotonic(), snap)
            await self.engine.prefill(self.session, self._messages(self._head(snap, lang)), None, open_end=True)
        except engine_client.EngineDown as exc:
            log.info("voice: engine prefill failed (%s)", exc)
        except Exception as exc:
            log.warning("voice: preparing the state failed: %s", exc)

    def _state(self) -> str:
        p = self._prepared
        if p is not None and time.monotonic() - p[0] < PREPARED_FOR_S:
            return p[1]
        return local_view(self._snapshot()[0])

    def _remember(self, user: str, said: str) -> None:
        self.history += [{"role": "user", "content": user}, {"role": "assistant", "content": said}]
        if len(self.history) > HISTORY_MAX:
            self.history = self.history[-HISTORY_KEEP:]
            self._sent = None      # the state it carried may be gone with the cut

    async def _handed(self, text: str, lang: str, intend: Callable[[str, dict], None], why: str,
                      user: str | None) -> AsyncIterator[str]:
        """The turn on the CLI layer; remembered here so the next question
        knows it happened."""
        self.timing["handed"] = why
        said: list[str] = []
        async for delta in self.cli().reply(text, lang, intend):
            said.append(delta)
            yield delta
        if user is not None:
            self._remember(user, "".join(said).strip() or "(passed on)")

    async def reply(self, text: str, lang: str, intend: Callable[[str, dict], None]) -> AsyncIterator[str]:
        t0 = time.monotonic()
        self.timing = {}
        snap = self._state()
        self._prepared = None
        user = f"{self._head(snap, lang)} {text}"
        follow_up = self._cli_last and len(text.split()) <= FOLLOW_UP_WORDS
        if time.monotonic() < LocalBrain.slow_until and not (is_action(text) or follow_up):
            self._cli_last, self._offered = True, None
            async for delta in self._handed(text, lang, intend, "engine slow", user):
                yield delta
            self._sent = snap
            return
        if is_action(text) or follow_up:
            # A yes to the offer made after a local answer: the CLI layer never
            # heard what it is a yes to, so it is given the question as well.
            asked = f"{self._offered} {text}" if follow_up and self._offered else text
            self._cli_last, self._offered = True, None
            async for delta in self._handed(asked, lang, intend, "follow-up" if follow_up else "pattern", user):
                yield delta
            self._sent = snap
            return
        said: list[str] = []
        failed = False
        stream = self.engine.chat(self.session, self._messages(user), None, max_tokens=LOCAL_MAX_TOKENS,
                                  temperature=LOCAL_TEMPERATURE)
        try:
            try:
                async for ev in stream:
                    kind = ev.get("ev")
                    if kind == "delta":
                        if not said:
                            self.timing["first_token_ms"] = int((time.monotonic() - t0) * 1000)
                        said.append(ev.get("text") or "")
                        yield ev.get("text") or ""
                    elif kind == "done":
                        self.timing.update({k: ev.get(k) for k in ("prefill_tokens", "cached_tokens", "generated")})
                        self.timing["engine_first_token_ms"] = ev.get("first_token_ms")
            except asyncio.CancelledError:
                failed = True            # withdrawn or barged: not an answer anybody got
                raise
            except engine_client.EngineDown as exc:
                failed = True
                if said:
                    raise RuntimeError(f"engine: {exc}") from exc
                log.info("voice: engine could not answer (%s); asking the CLI layer", exc)
                if "stalled" in str(exc):
                    LocalBrain.slow_until = time.monotonic() + ENGINE_SLOW_S
                self._cli_last, self._offered = True, None
                async for delta in self._handed(text, lang, intend, f"engine: {exc}"[:80], None):
                    yield delta
                return
        finally:
            # Closing the engine's stream is what tells it to stop: on a
            # cancelled turn, a hang-up, or an answer cut at its word limit.
            try:
                await stream.aclose()
            except Exception:
                pass
            # Kept here, not after the loop: an answer cut at the spoken word
            # limit leaves through this `finally` and was still heard.
            if said and not failed:
                answer = "".join(said).strip()
                self._sent = snap
                self.timing["local"] = True
                # An answer that only claimed to act is dropped by the session
                # and replaced with an offer; the caller's yes to it is for the
                # CLI layer, with this question.
                # Or it asked the offer question itself, as it is told to when
                # asked to act: either way a yes is for the CLI layer.
                passing = claims_action(answer) or _offers(answer, lang)
                self._cli_last, self._offered = passing, (text if passing else None)
                self._remember(user, answer)

    async def cancel(self) -> None:
        # The engine's half of a cancel is the stream's own `finally` (the
        # reply task is cancelled or closed first); the CLI layer, if this turn
        # went to it, needs its usual interrupt.
        if self._cli is not None:
            await self._cli.cancel()

    async def close(self) -> None:
        await self.engine.drop(self.session)
        if self._cli is not None:
            await self._cli.close()


# ── the session ──────────────────────────────────────────────────────────────
@dataclass
class Turn:
    """One generation of output. A caller's utterance gets one; so does speech
    that resumes after its reply had started (the turn grows, under a new id);
    so does each announcement the daemon makes on its own."""
    id: int
    start: int = 0                       # first sample of the utterance (session timeline)
    kind: str = "user"                   # "user" | "note"
    end: int | None = None               # last speech sample when the reply started
    wait_ms: int = REPLY_MS
    text: str = ""                       # the reply's transcript
    final: str = ""                      # the commit's transcript
    reply: asyncio.Task | None = None
    commit: asyncio.Task | None = None
    committed: bool = False
    asked: bool = False                  # the fast layer has been asked for a reply
    withdrawn: bool = False              # cancelled before its commit: its intents are void
    intents: list[tuple[str, dict]] = field(default_factory=list)
    pieces: int = 0
    closed: bool = False                 # the last piece is out, or it was cancelled
    cancelled: bool = False
    marks: dict = field(default_factory=dict)


class VoiceSession:
    def __init__(self, hub: "Hub", dev_id: str, ws, data: dict):
        self.hub = hub
        self.id = uuid.uuid4().hex[:16]
        self.dev_id = dev_id
        self.ws = ws
        self.chat_id: str | None = data.get("chat_id") or None
        self.lang = (str(data.get("lang") or "tr-TR").split("-")[0].lower() or "tr")
        if self.lang not in LINES:
            self.lang = "en"
        self.client = data.get("client") if isinstance(data.get("client"), dict) else {}
        self.recognize: Recognizer = hub.recognizer_factory(self, data)
        self.brain: Brain = hub.brain_for(self, data)
        # The audio timeline: every sample since voice.start, in order.
        self.audio = bytearray()
        self.base = 0                    # sample index of audio[0]
        self.total = 0                   # samples received
        self.seq: int | None = None      # next expected voice.audio seq
        self.gaps = 0
        # What reached this computer and what the phone says it played, for the
        # one line the call leaves in the log (`summary`): a call nobody hears
        # looks the same from here whichever side of it is dead, without it.
        self.messages = 0
        self.loudest = -120.0
        self.plays: dict[str, int] = {}
        self.run = 0                     # consecutive loud frames
        self.utt: int | None = None      # first sample of the open utterance
        self.last_speech = 0             # end sample of the last loud frame
        self.speech_wall = 0.0           # wall clock when that frame arrived
        self.turn: Turn | None = None
        self.ids = itertools.count(1)
        self.turn_id = 0
        self.playing = False             # the phone says it is playing the current turn
        self.state = ""
        self.watch: set[str] = {self.chat_id} if self.chat_id else set()
        self.notes: list[tuple[str, str]] = []      # (kind, text) waiting for a quiet moment
        self.last_progress = 0.0
        self.progress_said: dict[str, int] = {}   # chat -> progress lines since its turn began
        self.last_line = ""
        self.acks = itertools.cycle(LINES[self.lang]["ack"])
        self.engine_turn = bool(data.get("_engine_turn"))   # the engine's turn model is there
        self.turn_p: dict[int, float | None] = {}          # end sample -> P(sentence finished)
        self.partials: dict[int, asyncio.Task] = {}  # end sample -> fast transcription
        self.finals: dict[int, asyncio.Task] = {}    # end sample -> commit transcription
        self.deadlines: list[tuple[int, asyncio.Future]] = []
        self.detached_at: float | None = None
        self.lost = False                # the socket dropped while the caller's words were uncommitted
        self.metrics: list[dict] = []
        self.tasks: set[asyncio.Task] = set()
        self.closed = False
        # Only with `voice_record` set by hand (call_record.py).
        cfg = getattr(hub.server, "cfg", None)
        self.rec: CallRecorder | None = None
        if cfg is not None and cfg.recording_calls():
            self.rec = CallRecorder(CONFIG_DIR / "call-recordings", self.id, RATE, {
                "chat_id": self.chat_id, "lang": self.lang, "client": self.client,
                "engine_stt": bool(data.get("_engine_stt")), "engine_llm": bool(data.get("_engine_llm"))})
        # medkit's `client_ready`: a line produced before the phone's player is
        # running is heard late or squeezed. Announcements wait for `voice.ready`.
        self.ready_at = time.time() + READY_CAP_S

    def ready(self) -> None:
        self.ready_at = min(self.ready_at, time.time())
        self.flush_notes()

    # ── wire ─────────────────────────────────────────────────────────────────
    def emit(self, event: str, data: dict, turn_id: int | None = None) -> None:
        if self.rec is not None:
            self.rec.note(event, {"turn_id": self.turn_id if turn_id is None else turn_id, "data": data,
                                  "sent": self.ws is not None}, self.ms(self.total))
        if self.ws is None:
            return                       # reconnecting: nothing of a turn is replayed
        payload = {"session_id": self.id, "turn_id": self.turn_id if turn_id is None else turn_id,
                   **data}
        msg = json.dumps({"type": "event", "event": event, "chat_id": self.chat_id, "seq": None,
                          "data": payload, "ts": time.time()}, ensure_ascii=False)
        self.hub.server._enqueue(self.ws, msg, label=f"event {event}")

    def set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.emit("voice.state", {"state": state, "t_server_ms": int(time.time() * 1000)})

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    def ms(self, sample: int) -> int:
        return sample * 1000 // RATE

    def clip(self, start: int, end: int, final: bool) -> Clip:
        a = max(start, self.base)
        b = min(end + RATE * PAD_MS // 1000, self.total)
        pcm = bytes(self.audio[(a - self.base) * 2:(b - self.base) * 2])
        return Clip(pcm, self.ms(a), self.ms(b), final)

    # ── turns ────────────────────────────────────────────────────────────────
    def new_turn(self, start: int, kind: str = "user") -> Turn:
        self.turn_id = next(self.ids)
        self.turn = Turn(self.turn_id, start=start, kind=kind)
        return self.turn

    def live(self, turn: Turn) -> bool:
        return turn is self.turn and not turn.cancelled and not self.closed

    def cancel(self, turn: Turn | None, reason: str) -> None:
        """Stop a turn's words for good.

        Before its commit the turn is withdrawn as well: the reply is stopped
        and whatever it meant to do never happens. After the commit the turn is
        final, so its reply runs on in silence — what the caller asked for still
        reaches the agent; only what would have been said about it is dropped."""
        if turn is None or turn.cancelled:
            return
        if turn.closed and not self.playing and reason != "barge":
            return
        turn.cancelled = True
        turn.closed = True
        streaming = turn.reply is not None and not turn.reply.done()
        if not turn.committed:
            turn.withdrawn = True
            if streaming:
                turn.reply.cancel()
                self._spawn(self.brain.cancel())
        elif streaming and turn.marks.get("local") and not turn.intents:
            # A local answer acts on nothing, so after the commit there is
            # nothing to let run on for: stop it, and free the shared model.
            turn.reply.cancel()
        # A reply still waiting for its words, or for the longer quiet after a
        # joining word, was never visible to the phone: nothing to cancel there.
        if turn.asked or turn.pieces or reason == "barge":
            self.emit("voice.cancel", {"reason": reason}, turn.id)
        self.playing = False
        turn.marks["cancelled"] = reason

    def say(self, turn: Turn, text: str, kind: str, last: bool) -> bool:
        if not self.live(turn) or turn.closed:
            return False
        if turn.pieces == 0:
            turn.marks.setdefault("first_say_wall", time.time())
        # Every piece, not only the first: after an "OK" the screen went back to
        # thinking, and the result read out after it is speaking again.
        if self.state not in ("hearing", "speaking"):
            self.set_state("speaking")
        self.emit("voice.say", {"piece": turn.pieces, "text": text, "last": last, "kind": kind}, turn.id)
        turn.pieces += 1
        if last:
            turn.closed = True
        if text:
            self.last_line = text
        return True

    def close_turn(self, turn: Turn) -> None:
        """A turn that has said everything it is going to. An empty last piece
        only closes it; a turn that said nothing at all says nothing now."""
        if turn.pieces and not turn.closed:
            self.say(turn, "", "reply", True)
        turn.closed = True

    # ── audio in ─────────────────────────────────────────────────────────────
    def feed(self, seq: int | None, pcm: bytes) -> None:
        self.messages += 1
        if seq is not None:
            if self.seq is not None and seq < self.seq:
                return                   # a duplicate, or late after a gap was filled
            if self.seq is not None and seq > self.seq:
                # Lost messages: their time still passed, so they are silence.
                missing = min(seq - self.seq, 10)
                self.gaps += seq - self.seq
                log.info("voice %s: %d audio message(s) missing", self.id, seq - self.seq)
                self._frames(bytes(len(pcm) * missing))
            self.seq = seq + 1
        self._frames(pcm)

    def _frames(self, pcm: bytes) -> None:
        start = self.total
        self.audio += pcm[:len(pcm) // 2 * 2]
        if self.rec is not None:
            self.rec.audio(pcm[:len(pcm) // 2 * 2])
        self.total = self.base + len(self.audio) // 2
        # Frames are cut on the session timeline, not per message, so a phone
        # that sends 64 ms or 100 ms at a time is judged the same way.
        first = (start // FRAME) * FRAME
        for f0 in range(first, self.total - FRAME + 1, FRAME):
            if f0 + FRAME <= start:
                continue
            a = (f0 - self.base) * 2
            if a < 0:
                continue
            frame = array.array("h", bytes(self.audio[a:a + FRAME * 2]))
            self._frame(f0 + FRAME, frame_db(frame))
        self._trim()

    def _trim(self) -> None:
        keep = RATE * PREROLL_MS // 1000 + FRAME
        if self.utt is None and not self._audio_needed():
            drop = len(self.audio) // 2 - keep
            if drop > RATE:              # trim in whole seconds, not every message
                del self.audio[:drop * 2]
                self.base += drop

    def _audio_needed(self) -> bool:
        t = self.turn
        return t is not None and t.kind == "user" and not t.committed

    def _frame(self, t: int, db: float) -> None:
        self.loudest = max(self.loudest, db)
        threshold, need = (BARGE_DB, BARGE_MIN_MS) if self.playing else (SPEECH_DB, MIN_SPEECH_MS)
        loud = db >= threshold
        for at, fut in [d for d in self.deadlines if d[0] <= t]:
            self.deadlines.remove((at, fut))
            if not fut.done():
                fut.set_result(None)
        if loud:
            self.run += 1
            if self.run * FRAME_MS >= need:
                self._speech(t)
            return
        self.run = 0
        if self.utt is None:
            return
        quiet = self.ms(t - self.last_speech)
        turn = self.turn
        p = None
        if self.engine_turn and quiet >= TURN_CHECK_MS:
            p = self._turn_check(self.last_speech)
        if quiet >= PRE_STT_MS:
            self._partial(self.last_speech)
        # When to answer: at once when the turn model hears a finished sentence,
        # later when it hears an unfinished one, and by the fixed rule when it
        # has not answered (no engine, or still thinking).
        finished = p is not None and p >= COMPLETE_P
        reply_at = TURN_CHECK_MS if finished else INCOMPLETE_REPLY_MS if p is not None else REPLY_MS
        if turn.reply is None and quiet >= reply_at:
            turn.end = self.last_speech
            turn.marks["speech_end_wall"] = self.speech_wall
            turn.marks["soft_end_wall"] = time.time()
            if p is not None:
                turn.marks["turn_p"] = round(p, 3)
            turn.reply = self._spawn(self._reply(turn))
        # The commit's transcription waits until the reply has its first words
        # out: whisper's decoding loop is Python, and run next to the reply it
        # slowed the event loop that reads the model's stream by about a second.
        if quiet >= FINAL_STT_MS and (turn.reply is None or turn.reply.done() or turn.pieces):
            self._final(self.last_speech)
        commit_at = max(turn.wait_ms, COMMIT_COMPLETE_MS if finished and turn.wait_ms <= REPLY_MS else COMMIT_MS)
        if quiet >= commit_at or self.ms(t - self.utt) > MAX_TURN_MS:
            self._commit(turn)

    def _speech(self, t: int) -> None:
        turn = self.turn
        if self.utt is None:
            # A new utterance. Whatever the daemon was saying is over: if the
            # phone was playing it this is a barge-in the phone has not reported
            # yet; otherwise the caller simply spoke over the end of it.
            if turn is not None and not turn.closed:
                self.cancel(turn, "barge" if self.playing else "superseded")
            onset = t - self.run * FRAME - RATE * PREROLL_MS // 1000
            self.utt = max(self.base, onset)
            self.new_turn(self.utt)
            self.set_state("hearing")
            prepare = getattr(self.brain, "prepare", None)
            if prepare is not None:
                self._spawn(prepare(self.lang))
        elif turn.reply is not None:
            # Speech resumed after a reply had started but before the commit:
            # the reply in flight is stale and the turn grows under a new id.
            self.cancel(turn, "resumed")
            self.new_turn(self.utt)
            self.set_state("hearing")
        elif self.state != "hearing":
            self.set_state("hearing")
        self.last_speech = t
        self.speech_wall = time.time()

    # ── recognition ──────────────────────────────────────────────────────────
    async def _recognize(self, clip: Clip) -> str | None:
        """Words, "" for none, None when the recogniser failed twice."""
        for attempt in range(RETRIES + 1):
            try:
                return await self.recognize(clip)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("voice %s: recognition failed (%r, try %d)", self.id, exc, attempt + 1)
        self.emit("voice.error", {"code": E_STT, "message": "speech recognition failed"})
        return None

    def _turn_check(self, end: int) -> float | None:
        """The turn model's verdict on the pause ending at `end`: None until
        it is in (or when it failed), and asked once per pause."""
        if end in self.turn_p:
            return self.turn_p[end]
        self.turn_p = {k: v for k, v in self.turn_p.items() if self.utt is not None and k >= self.utt}
        self.turn_p[end] = None
        clip = self.clip(max(self.utt, end - RATE * TURN_AUDIO_S), end, False)

        async def ask() -> None:
            try:
                self.turn_p[end] = await engine_client.client().turn(clip.pcm)
            except engine_client.EngineDown as exc:
                log.info("voice %s: turn model unavailable (%s)", self.id, exc)
        self._spawn(ask())
        return None

    def _partial(self, end: int) -> None:
        # Queued even behind one still running (the recogniser takes them in
        # turn): at the soft end this one is then already started.
        if end in self.partials or sum(not t.done() for t in self.partials.values()) >= 2:
            return
        self.partials = {k: v for k, v in self.partials.items() if k >= self.utt}
        self.partials[end] = self._spawn(self._recognize(self.clip(self.utt, end, False)))

    def _final(self, end: int) -> None:
        if end not in self.finals:
            self.finals = {end: self._spawn(self._recognize(self.clip(self.utt, end, True)))}

    async def _fast_text(self, start: int, end: int) -> str | None:
        task = self.partials.get(end)
        if task is None:
            running = [t for t in self.partials.values() if not t.done()]
            if running:
                await asyncio.wait(running)
            task = self.partials.get(end)
            if task is None:
                task = self.partials[end] = self._spawn(self._recognize(self.clip(start, end, False)))
        return await task

    def until(self, sample: int) -> Awaitable[None]:
        fut = asyncio.get_running_loop().create_future()
        if sample <= self.total:
            fut.set_result(None)
        else:
            self.deadlines.append((sample, fut))
        return fut

    # ── the speculative reply ────────────────────────────────────────────────
    async def _reply(self, turn: Turn, text: str | None = None) -> None:
        if text is None:
            text = await self._fast_text(turn.start, turn.end)
            turn.marks["fast_stt_wall"] = time.time()
            if turn.withdrawn:
                return
            if not text:
                return                   # nothing was said; the commit decides what to do
            turn.text = text
            self.emit("voice.transcript", {"text": text, "final": False}, turn.id)
            if sounds_unfinished(text):
                # Mid-sentence: wait for the longer quiet before saying anything.
                turn.wait_ms = UNFINISHED_MS
                await self.until(turn.end + RATE * UNFINISHED_MS // 1000)
                if turn.withdrawn:
                    return
        if self.live(turn):
            self.set_state("thinking")
        if self.chat_id and is_request(text):
            turn.asked = True
            turn.intents.append(("forward", {}))
            turn.marks["routed_by_rule"] = True
            return
        await self._speak_reply(turn, text)

    async def _speak_reply(self, turn: Turn, text: str) -> None:
        def intend(verb: str, args: dict) -> None:
            if not turn.withdrawn:
                turn.intents.append((verb, args))
        buf, words, first = "", 0, True
        turn.asked = True
        stream = self.brain.reply(text, self.lang, intend)
        try:
            for attempt in range(RETRIES + 1):
                try:
                    timeout = FIRST_TOKEN_TIMEOUT_S
                    while True:
                        try:
                            delta = await asyncio.wait_for(stream.__anext__(), timeout)
                        except StopAsyncIteration:
                            break
                        timeout = REPLY_TIMEOUT_S
                        turn.marks.setdefault("first_token_wall", time.time())
                        if isinstance(self.brain, LocalBrain) and not self.brain.timing.get("handed"):
                            turn.marks["local"] = True   # this turn's words come from the local model
                        if turn.withdrawn:
                            return
                        if turn.intents or not self.live(turn):
                            continue     # an action turn: its words are discarded
                        buf += delta
                        while True:
                            piece, buf = cut(buf, first)
                            if piece is None:
                                break
                            if not self._speak_piece(turn, piece):
                                continue
                            first = False
                            words += len(piece.split())
                            if words >= SPOKEN_WORDS:
                                # Long enough for a phone; the rest stays unsaid.
                                await stream.aclose()
                                self.close_turn(turn)
                                return
                    break
                except Exception as exc:
                    log.warning("voice %s: reply failed (%r, try %d)", self.id, exc, attempt + 1)
                    await stream.aclose()
                    await self.brain.cancel()
                    if turn.intents and not turn.withdrawn:
                        return       # the action is recorded: the commit runs it and says its result
                    if attempt >= RETRIES or turn.pieces or turn.withdrawn:
                        self.emit("voice.error", {"code": E_REPLY, "message": str(exc)[:200],
                                                  "retry_in_ms": 0}, turn.id)
                        if not turn.pieces:
                            self.say(turn, LINES[self.lang]["no_reply"], "notice", True)
                        else:
                            self.close_turn(turn)
                        return
                    buf, first = "", True
                    stream = self.brain.reply(text, self.lang, intend)
            if not turn.intents and buf.strip():
                self._speak_piece(turn, buf.strip())
            if not turn.intents and not turn.pieces and turn.marks.get("claims_dropped"):
                # Everything it said was a promise nobody will keep ("let me look"):
                # an answer that is only dropped sentences would be silence.
                self.say(turn, LINES[self.lang]["offer"], "reply", False)
            if not turn.intents:
                self.close_turn(turn)
        finally:
            turn.marks["reply_done_wall"] = time.time()
            turn.marks["brain"] = dict(getattr(self.brain, "timing", None) or {})

    def _speak_piece(self, turn: Turn, piece: str) -> bool:
        from .session import plain
        text = callmod.speakable(plain(piece), getattr(self.brain, "_hermes", False))
        if not re.search(r"\w", text):
            return False
        if claims_action(text):
            log.info("voice %s: dropped a claimed action: %r", self.id, text)
            turn.marks["claims_dropped"] = turn.marks.get("claims_dropped", 0) + 1
            return False
        return self.say(turn, text, "reply", False)

    # ── commit: the only gate to execution ───────────────────────────────────
    def _commit(self, turn: Turn) -> None:
        if turn.committed:
            return
        turn.committed = True
        end = self.last_speech
        turn.marks.setdefault("speech_end_wall", self.speech_wall)
        turn.marks["commit_wall"] = time.time()
        task = self.finals.get(end)
        if task is None:
            task = self._spawn(self._final_after_reply(turn, self.clip(turn.start, end, True)))
        self.finals = {}
        self.partials = {}
        self.utt = None
        turn.commit = self._spawn(self._finish(turn, task, end))
        self._spawn(self._ack_when_slow(turn))

    async def _ack_when_slow(self, turn: Turn) -> None:
        """An action the caller is waiting on gets an acknowledgement when its
        result is not out ACK_AFTER_S after the commit.

        Counted from the commit, not from the start of the action: on the
        general call a request goes to the CLI layer, whose tool call and the
        model turn after it take 1.5-3 s, and the action only starts after
        that. Timed from the action, the "OK" came after all of that silence,
        or never. Only a turn that has an intent is acknowledged (a question
        is answered, not acknowledged), only once, and never once anything of
        the turn has been said or the caller is talking again."""
        due = time.monotonic() + ACK_AFTER_S
        while not (turn.commit is not None and turn.commit.done()):
            if not self.live(turn) or turn.pieces or turn.closed or turn.withdrawn:
                return
            # Only once the commit's own words are in: an "OK" for an action
            # whose words then come back empty would be a promise nobody keeps.
            if (turn.intents and turn.final and time.monotonic() >= due
                    and "executed_wall" not in turn.marks):
                turn.marks["ack_piece"] = turn.pieces
                self.say(turn, next(self.acks), "ack", False)
                return
            await asyncio.sleep(0.05)

    async def _final_after_reply(self, turn: Turn, clip: Clip) -> str | None:
        """The commit's transcription, held while the reply is still waiting
        for its first words — the rule `_frame` keeps before the commit, now
        kept after it too. In the end-to-end run (#151) every answer slower
        than the 2.5 s commit had the large model decoding beside it, and the
        slow ones got slower. An action turn has no words to wait for: its
        intent is enough. The clip is cut now, before the audio is trimmed."""
        deadline = time.monotonic() + FIRST_TOKEN_TIMEOUT_S
        while (turn.reply is not None and not turn.reply.done() and not turn.pieces
               and not turn.intents and not turn.withdrawn and time.monotonic() < deadline):
            await asyncio.sleep(0.05)
        turn.marks["final_stt_start_wall"] = time.time()
        return await self._recognize(clip)

    async def _finish(self, turn: Turn, final_task: asyncio.Task, end: int) -> None:
        final = await final_task
        turn.marks["final_stt_wall"] = time.time()
        if final is None:
            # The recogniser failed: say so rather than go quiet.
            if self.live(turn) and not turn.pieces:
                self.say(turn, LINES[self.lang]["unheard"], "notice", True)
            self.close_turn(turn)
            self._settle()
            return
        if not final:
            # Silence, or noise the recogniser had nothing for: no transcript is
            # made up, and anything that was started on a guess is withdrawn.
            if turn.pieces:
                self.cancel(turn, "error")
            turn.closed = True
            turn.marks["empty"] = True
            self._record(turn, end, "")
            self._settle()
            return
        turn.final = final
        self.emit("voice.transcript", {"text": final, "final": True}, turn.id)
        if turn.reply is None or (turn.reply.done() and not turn.text and self.live(turn)):
            # The fast transcription heard nothing but the commit's did: answer now.
            turn.text = final
            turn.reply = self._spawn(self._reply(turn, final))
        if turn.reply is not None:
            try:
                await asyncio.wait_for(asyncio.shield(turn.reply), REPLY_TIMEOUT_S + FIRST_TOKEN_TIMEOUT_S)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        routed = "conversation"
        if turn.intents and not turn.withdrawn:
            routed = await self._execute(turn)
        self.emit("voice.turn", {"committed_text": final, "routed": routed,
                                 "t_speech_end_ms": self.ms(end)}, turn.id)
        self._record(turn, end, routed)
        self._settle()

    async def _execute(self, turn: Turn) -> str:
        """Run what the turn asked for, through the server's own actions, once."""
        actions = self.hub.actions()
        lines = LINES[self.lang]
        routed = "conversation"
        said: list[str] = []
        # A slow action is acknowledged by `_ack_when_slow`, which has been
        # watching since the commit.
        try:
            for verb, args in turn.intents[:3]:
                try:
                    if verb in ("forward", "send"):
                        cid = self.chat_id if verb == "forward" else args["chat_id"]
                        text = turn.final if verb == "forward" else args["text"]
                        queued = await actions["send"](cid, text)
                        said.append(lines["queued" if queued else "sent"])
                        routed = f"chat:{cid}"
                        self.watch.add(cid)
                    elif verb == "start":
                        where, cid = await self.hub.start_work(args["project"], args["instruction"])
                        said.append(lines["started"].format(where=where))
                        routed = f"new:{cid}" if cid else "new"
                        if cid:
                            self.watch.add(cid)
                    elif verb in ("approve", "approve_chat"):
                        cid = self.chat_id if verb == "approve_chat" else args["chat_id"]
                        await actions["approve"](cid, bool(args["allow"]))
                        said.append(lines["allowed" if args["allow"] else "denied"])
                        routed = f"chat:{cid}"
                    elif verb in ("stop", "stop_chat"):
                        cid = self.chat_id if verb == "stop_chat" else args["chat_id"]
                        await actions["stop"](cid)
                        said.append(lines["stopped"])
                        routed = f"chat:{cid}"
                except PermissionError:
                    said.append(lines["danger"])
                except Err as exc:
                    said.append(lines["no_chat_running"] if exc.code == "no_pending_approval" else lines["failed"])
                except Exception as exc:
                    log.warning("voice %s: %s failed: %s", self.id, verb, exc)
                    said.append(lines["failed"])
        finally:
            turn.marks["executed_wall"] = time.time()
        for i, line in enumerate(said):
            self.say(turn, line, "reply", i == len(said) - 1)
        self.close_turn(turn)
        return routed

    def _settle(self) -> None:
        """After a turn: back to listening, and say whatever was held back."""
        if self.utt is not None:
            return
        self.flush_notes()
        if self.turn is not None and self.turn.pieces and not self.turn.cancelled and self.playing:
            return
        self.set_state(self._resting())

    def _resting(self) -> str:
        if self.ws is None:
            return "reconnecting"
        sessions = self.hub.server.sessions
        for cid in self.watch:
            s = sessions.peek(cid)
            if s is not None and getattr(s, "running", None) is not None and not s.running.done():
                return "working"
        return "listening"

    def _record(self, turn: Turn, end: int, routed: str) -> None:
        m = turn.marks
        # The wall clock when the frame holding the last speech arrived: the
        # daemon's own view of "speech ended", a network hop after the phone's.
        base = m["speech_end_wall"]
        rel = lambda k: None if k not in m else int((m[k] - base) * 1000)  # noqa: E731
        self.metrics.append({
            "turn_id": turn.id, "t_speech_end_ms": self.ms(end), "text": turn.final, "routed": routed,
            "cancelled": m.get("cancelled"), "empty": bool(m.get("empty")), "brain": m.get("brain"),
            "after_speech_end_ms": {k[:-5]: rel(k) for k in ("soft_end_wall", "fast_stt_wall",
                                    "first_token_wall", "first_say_wall", "commit_wall",
                                    "final_stt_start_wall", "final_stt_wall", "executed_wall")}})
        if self.rec is not None:
            self.rec.note("turn", {**self.metrics[-1], "turn_start_ms": self.ms(turn.start), "fast": turn.text,
                                   "intents": turn.intents, "by_rule": bool(m.get("routed_by_rule"))},
                          self.ms(self.total))

    # ── what the agents are doing ────────────────────────────────────────────
    def observe(self, event: dict) -> None:
        cid = event.get("chat_id")
        if cid not in self.watch:
            return
        name = event.get("event")
        data = event.get("data") or {}
        lines = LINES[self.lang]
        if name == "tool.use":
            now = time.time()
            line = lines["tool"].get(data.get("tool"), lines["tool"]["*"])
            # A long turn is heard about less and less often: 20 s after the
            # first line, 40 s after the second, then once a minute, rather
            # than a line every 20 s for its whole length.
            said = self.progress_said.get(cid, 0)
            gap = min(PROGRESS_GAP_S * 2 ** max(0, said - 1), PROGRESS_GAP_MAX_S)
            if now - self.last_progress < gap or line == self.last_line:
                return
            self.last_progress = now
            self.progress_said[cid] = said + 1
            self.note("progress", line)
        elif name == "approval.request":
            what = lines["approval_what"].get(data.get("tool"), lines["approval_what"]["*"])
            self.note("question", lines["approval_danger"] if data.get("danger")
                      else lines["approval"].format(what=what))
        elif name == "turn.done":
            self.progress_said.pop(cid, None)
            said = spoken_reply(last_reply(self.hub.server.db, cid), self.lang)
            if said:
                self.note("reply", said)
        elif name == "turn.error":
            self.progress_said.pop(cid, None)
            self.note("progress", lines["turn_error"])
        elif name == "chat.updated" and self.utt is None and self.turn_quiet():
            self.set_state(self._resting())

    def turn_quiet(self) -> bool:
        t = self.turn
        return t is None or (t.closed and (t.commit is None or t.commit.done()))

    def note(self, kind: str, text: str) -> None:
        # A progress line that is out of date by the time it could be said is
        # not worth saying; the newer one replaces it.
        if kind == "progress":
            self.notes = [n for n in self.notes if n[0] != "progress"]
        self.notes.append((kind, text))
        self.flush_notes()

    def flush_notes(self) -> None:
        """Say what is waiting, unless the caller is talking or a turn of
        theirs is still being answered."""
        if not self.notes or self.utt is not None or not self.turn_quiet() or self.ws is None:
            return
        wait = self.ready_at - time.time()
        if wait > 0:
            asyncio.get_running_loop().call_later(wait + 0.01, self.flush_notes)
            return
        notes, self.notes = self.notes, []
        turn = self.new_turn(self.total, kind="note")
        turn.committed = True
        for i, (kind, text) in enumerate(notes):
            self.say(turn, text, kind, i == len(notes) - 1)

    # ── phone reports ────────────────────────────────────────────────────────
    def playback(self, d: dict) -> None:
        if self.rec is not None:
            self.rec.note("phone.playback", {"data": d}, self.ms(self.total))
        if d.get("state") in ("started", "done", "stopped"):
            self.plays[d["state"]] = self.plays.get(d["state"], 0) + 1
        tid = d.get("turn_id")
        if int(-1 if tid is None else tid) != self.turn_id:
            return
        state = d.get("state")
        if state == "started":
            self.playing = True
        elif state in ("done", "stopped"):
            t = self.turn
            # A line of the phone's own before any turn (its greeting, turn 0) ends with its done.
            if state == "stopped" or t is None or (t.closed and d.get("piece") == t.pieces - 1):
                self.playing = False
                if self.utt is None and self.turn_quiet():
                    self.set_state(self._resting())
            elif (state == "done" and not t.closed and d.get("piece") == t.marks.get("ack_piece")
                  and t.pieces == t.marks["ack_piece"] + 1 and self.utt is None):
                # The "OK" is over and the action's result is not out yet: the
                # call is waiting on it, not speaking.
                self.playing = False
                self.set_state("thinking")

    def barge(self, d: dict) -> None:
        """The phone heard the caller over playback and has stopped its player."""
        turn = self.turn
        if self.rec is not None:
            self.rec.note("phone.barge", {"data": d}, self.ms(self.total))
        if turn is None or int(d.get("turn_id") or -1) != turn.id:
            return
        self.cancel(turn, "barge")
        turn.closed = True
        self.playing = False
        self.set_state("hearing")

    def summary(self) -> str:
        """Numbers only: nothing of what was said."""
        committed = sum(not m["empty"] for m in self.metrics)
        plays = " ".join(f"{k}={self.plays[k]}" for k in ("started", "done", "stopped") if k in self.plays)
        return (f"{self.messages} audio message(s), {self.gaps} missing, loudest {self.loudest:.0f} dB, "
                f"{committed} turn(s), playback {plays or 'none'}")

    async def close(self) -> None:
        if not self.closed:
            log.info("voice %s: over: %s", self.id, self.summary())
        self.closed = True
        for t in list(self.tasks):
            t.cancel()
        if self.rec is not None:
            self.rec.close()
        await self.hub.park(self)


class Hub:
    """Every voice session on this daemon, and the doors into the server."""

    def __init__(self, server, recognizer_factory=None, brain_factory=None):
        self.server = server
        self.sessions: dict[str, VoiceSession] = {}
        self._whisper = recognizer_factory is None
        self.recognizer_factory = recognizer_factory or (lambda s, d: Whisper(s.lang, bool(d.get("_engine_stt"))))
        self.brain_factory = brain_factory or self._fast_layer
        # The first answer of a call waits for the CLI to start (6.9 s in #151's
        # run). So a call's fast layer is not closed at hang-up: it is kept
        # warm, one per kind of call (the general one, or one per chat), and
        # the next call of that kind picks it up. Nothing is asked to keep it
        # warm, so no usage is spent on it; the CLI session recycles itself
        # after its own idle limit and turn count (call.Concierge._ensure).
        self.keep_warm = brain_factory is None
        self.parked: dict[str, tuple[Brain, float]] = {}
        self.engine_turn = False         # tests: stand-in recogniser, real turn model

    @staticmethod
    def _kind(chat_id: str | None, local: bool, lang: str = "") -> str:
        # The local layer's prompt is in the call's language (its offer
        # line): a Turkish call must not take over an English call's.
        return f"{'local' if local else 'cli'}:{lang if local else ''}:{chat_id or ''}"

    def brain_for(self, s: "VoiceSession", d: dict) -> Brain:
        self._expire()
        key = self._kind(s.chat_id, bool(d.get("_engine_llm")), s.lang)
        parked = self.parked.pop(key, None) if self.keep_warm else None
        if parked is not None:
            log.info("voice %s: reusing a warm fast layer", s.id)
            return parked[0]
        return self.brain_factory(s, d)

    async def park(self, s: "VoiceSession") -> None:
        """A session is over: keep its fast layer for the next call of its
        kind, or close it when one is already kept or keeping is off."""
        key = self._kind(s.chat_id, isinstance(s.brain, LocalBrain), s.lang)
        if self.keep_warm and key not in self.parked:
            # A reply cut off by the hang-up still has its tail on the CLI's
            # stream; it is drained before the next call's first question
            # (FastLayer.cancel), never read as that question's answer.
            try:
                await s.brain.cancel()
            except Exception:
                await self._close_brain(s.brain)
                return
            self.parked[key] = (s.brain, time.monotonic())
            asyncio.get_running_loop().call_later(KEEP_WARM_S + 1, self._expire)
            return
        await self._close_brain(s.brain)

    def _expire(self) -> None:
        now = time.monotonic()
        for key, (brain, at) in list(self.parked.items()):
            if now - at > KEEP_WARM_S:
                del self.parked[key]
                asyncio.get_running_loop().create_task(self._close_brain(brain))

    @staticmethod
    async def _close_brain(brain: Brain) -> None:
        try:
            await brain.close()
        except Exception:
            pass

    def _fast_layer(self, s: VoiceSession, d: dict) -> Brain:
        srv = self.server
        chat_id = s.chat_id
        snap = (lambda: chat_state(srv.db, srv.sessions, chat_id)) if chat_id else srv.call_snapshot

        def cli() -> Brain:
            return FastLayer(snap, srv._concierge_account, chat_id=chat_id,
                             on_limits=srv._concierge_limits, on_limited=srv._concierge_limited)
        if d.get("_engine_llm"):
            def home() -> str | None:
                # Only for who is speaking (Hermes) and the profile note: the
                # machine's own sign-in, without asking the CLI anything.
                return getattr(srv._account(None, "claude"), "home", None)
            return LocalBrain(snap, home, cli, chat_id=chat_id, lang=s.lang)
        return cli()

    def actions(self) -> callmod.Actions:
        return self.server._concierge_actions()

    async def start_work(self, project: str, instruction: str) -> tuple[str, str | None]:
        """`start` from `_concierge_actions`, and the chat it made."""
        before = {c["id"] for c in self.server.db.list_chats()}
        where = await self.actions()["start"](project, instruction)
        new = [c["id"] for c in self.server.db.list_chats() if c["id"] not in before]
        return where, (new[0] if new else None)

    def _reap(self) -> None:
        now = time.time()
        for sid, s in list(self.sessions.items()):
            if s.detached_at is not None and now - s.detached_at > RESUME_S:
                self.sessions.pop(sid, None)
                asyncio.create_task(s.close())

    async def start(self, dev, ws, d: dict) -> dict:
        from . import transcribe
        self._reap()
        old = self.sessions.get(str(d.get("session_id") or ""))
        if old is not None and old.dev_id == dev.id and old.detached_at is not None:
            # A dropped socket, back within the window: same session, and a new
            # turn id so nothing of the interrupted turn is played.
            old.ws, old.detached_at = ws, None
            old.cancel(old.turn, "error")
            old.utt = None
            old.new_turn(old.total, kind="note").closed = True
            old.state = ""
            old.set_state(old._resting())
            if old.lost:
                # What the caller was saying when the line went never reached
                # anyone: ask for it again rather than wait in silence for an
                # answer that is not coming.
                old.lost = False
                old.note("notice", LINES[old.lang]["unheard"])
            return {"session_id": old.id, "turn_id": old.turn_id, "resumed": True}
        for s in [s for s in self.sessions.values() if s.ws is ws]:
            await self.stop_session(s)
        if d.get("chat_id") and self.server.db.get_chat(d["chat_id"]) is None:
            raise Err("no_chat", "no such chat")
        if int(d.get("sample_rate") or RATE) != RATE:
            raise Err(E_BAD_AUDIO, f"audio must be {RATE} Hz mono 16-bit PCM")
        st = await engine_client.client().status()
        d = dict(d)
        if self._whisper:
            d["_engine_stt"], d["_engine_turn"] = st["stt"], st["turn"]
        else:
            d["_engine_turn"] = bool(self.engine_turn)
        d["_engine_llm"] = self.keep_warm and st["llm"]
        if self._whisper and not d["_engine_stt"] and not transcribe.available():
            raise Err(E_NO_STT, "no speech recogniser on this computer")
        s = VoiceSession(self, dev.id, ws, d)
        self.sessions[s.id] = s
        build = re.sub(r"[^\w.+-]", "", str(s.client.get("build") or "?"))[:20]
        log.info("voice %s: started for %s, build %s, %s", s.id, dev.name, build, "chat call" if s.chat_id else "general call")
        s.set_state("listening")
        s._spawn(s.brain.warm())
        if isinstance(s.recognize, Whisper) and not s.recognize.engine:
            # Both models, loaded while the caller is still being greeted.
            s._spawn(asyncio.to_thread(transcribe.pcm, bytes(RATE // 5 * 2), None, s.lang, FAST_STT_MODEL))
            transcribe.warm()
        return {"session_id": s.id, "turn_id": s.turn_id}

    def get(self, dev, d: dict) -> VoiceSession:
        s = self.sessions.get(str(d.get("session_id") or ""))
        if s is None or s.dev_id != dev.id or s.closed:
            raise Err(E_NO_SESSION, "no such voice session")
        return s

    async def stop_session(self, s: VoiceSession) -> None:
        self.sessions.pop(s.id, None)
        s.cancel(s.turn, "superseded")
        await s.close()

    def observe(self, event: dict) -> None:
        if not event.get("chat_id"):
            return
        for s in list(self.sessions.values()):
            try:
                s.observe(event)
            except Exception as exc:
                log.warning("voice %s: could not follow an event: %s", s.id, exc)

    def detach(self, ws) -> None:
        for s in self.sessions.values():
            if s.ws is ws:
                t = s.turn
                # Words of the caller's that no commit will ever carry: the
                # utterance still open, or one waiting for its commit.
                s.lost = t is not None and t.kind == "user" and not t.committed and not t.pieces and (
                    bool(t.text) or (s.utt is not None and s.ms(s.last_speech - s.utt) >= LOST_SPEECH_MS))
                s.cancel(s.turn, "error")
                s.ws = None
                s.detached_at = time.time()
                s.state = "reconnecting"
                s.utt = None
                s.playing = False


def decode_audio(d: dict) -> bytes:
    try:
        return base64.b64decode(d.get("pcm_b64") or "", validate=False)
    except Exception as exc:
        raise Err(E_BAD_AUDIO, f"audio is not base64: {exc}") from exc


# ── a chat call's state ──────────────────────────────────────────────────────
def chat_state(db, sessions, chat_id: str) -> tuple[str, list[str]]:
    """The one chat a chat call is about, in the snapshot's style."""
    c = db.get_chat(chat_id) or {}
    live = sessions.peek(chat_id)
    status = c.get("status") or "idle"
    tail = db.tail_events(chat_id, ("message.assistant", "tool.use", "tool.result", "approval.request",
                                    "message.user"), limit=16)
    lines = [f'This chat: "{callmod._trim(c.get("title") or "untitled", callmod.TITLE_CHARS)}" '
             f'in {callmod._project(c.get("cwd"))}, status {status}.']
    if status == "awaiting_approval" and live is not None and getattr(live, "pending", None):
        for e in tail:
            if e["event"] == "approval.request" and (e["data"] or {}).get("request_id") in live.pending:
                lines.append(f"It is waiting for permission to: {callmod._trim((e['data'] or {}).get('preview'), 110)}")
                break
    doing = callmod._current_tool(tail)
    if status == "running" and doing:
        lines.append(f"Right now: {doing}.")
    said = callmod._last_said(tail, callmod.SAID_WORKING)
    if said:
        lines.append(f'Last thing it said: "{said}"')
    return "\n".join(lines), [chat_id]
