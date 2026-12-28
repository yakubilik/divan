"""What a voice may do, and the confirmation without which it does nothing.

Three rules, none of them left to a model:

1. Nothing is allowed, denied or stopped on the strength of one utterance.
   The answering model can only *propose*; the daemon reads the proposal
   back, word for word as it would be carried out, and waits. Work handed to
   a chat (sent, or started in a new one) is the exception, because the
   conversation should not stop for it: it goes at once, but only on a
   sentence heard clearly (`hand_off_refusal`), with the caller's own words
   (`phrases.handed`), and the call says what it handed to whom. Stopping
   a chat the call itself handed work to is the same kind of thing, and
   needs no yes either.
2. The proposal is carried out only by a second utterance that is, whole, a
   phrase from the yes list, heard with confidence, and begun after the phone
   reported the read-back as played. Anything else drops the proposal.
3. An approval the server's own permission code calls dangerous (it spends
   money, exposes the machine or a secret, can destroy data), one a tool asks
   in a form, and one from a tool this file does not know are never answered
   by voice, whatever was said: the caller is sent to the app.
"""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .. import security

# How sure the recogniser must be of a "yes". Measured on 200 short clips
# (four voices, clean and with noise at 12 and 5 dB, through Opus): of 66 yes
# phrases heard as one, 65 pass; of 48 no phrases and 12 bursts of noise, none
# was heard as a yes at all (docs/TALK.md, "Nothing by accident").
YES_MIN_LOGPROB = -0.8
YES_MAX_NO_SPEECH = 0.4
YES_MIN_SPEECH_MS = 220
YES_MAX_WORDS = 4
PENDING_S = 25.0
HAND_OFF_MIN_WORDS = 3

# Tools whose ordinary approvals a voice may answer. Bash only when
# `security.destructive_reason` finds nothing in the command.
VOICE_TOOLS = frozenset({"Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Read", "Glob", "Grep",
                         "WebFetch", "WebSearch", "TodoWrite"})
STRUCTURED = ("mcp_elicitation", "user_input")


SAY_LIMIT = 200          # a command longer than this is not read out, so it is not approved by voice
UNKNOWN = object()


def spoken(tool: str, tool_input: dict, cwd: str | None) -> str | None:
    """An approval as it is read out and shown, in full: the whole command, or
    the tool and the file with its folders inside the chat's project. None
    when that cannot be done honestly: a command too long to say, a file
    outside the project, a tool with nothing to name."""
    tool_input = tool_input or {}
    cmd = tool_input.get("command")
    if isinstance(cmd, str) and cmd.strip():
        cmd = " ".join(cmd.split())
        return cmd if len(cmd) <= SAY_LIMIT else None
    path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("notebook_path")
    if isinstance(path, str) and cwd:
        # A file somebody can agree to has a place: a whole path, to a file
        # (not a folder: Codex names a folder it wants the run of), in a
        # folder that exists, inside the project. `(file change)`, a bare
        # name and an empty string are none of that.
        if not os.path.isabs(os.path.expanduser(path)):
            return None
        try:
            root = Path(os.path.realpath(os.path.expanduser(cwd)))
            full = Path(os.path.realpath(os.path.expanduser(path)))
            rel = full.relative_to(root)
        except (ValueError, OSError):
            return None
        if full.is_dir() or not full.parent.is_dir() or str(rel) in ("", "."):
            return None
        return f"{tool} {rel}" if len(str(rel)) <= SAY_LIMIT else None
    if tool in ("WebSearch", "WebFetch", "Glob", "Grep", "TodoWrite"):
        what = tool_input.get("query") or tool_input.get("url") or tool_input.get("pattern") or ""
        what = " ".join(str(what).split())
        return f"{tool} {what}".strip() if len(what) <= SAY_LIMIT else None
    return None


def voice_refusal(tool: str, tool_input: dict, danger: bool, reason: str | None, cwd: str | None,
                  hazard: object = UNKNOWN) -> str | None:
    """Why this approval must be answered in the app, or None if a voice may.

    `hazard` is what the provider's own command guard found, in the folder
    the shell stood in and before the machine's `ask_for` was applied (the
    `hazard` of the approval). Without it the command is judged again here,
    in the shell's folder if the approval names one (`input.cwd`, as Codex
    sends), and refused if nobody knows where it would run: the chat's folder
    alone is not where a shell that ran `cd` is.
    """
    tool_input = tool_input or {}
    if danger or reason:
        return reason or "dangerous"
    if hazard is not UNKNOWN and hazard:
        return str(hazard)
    if tool_input.get("kind") in STRUCTURED:
        return "a form"
    if tool not in VOICE_TOOLS:
        return "an unknown tool"
    if tool == "Bash":
        cmd = str(tool_input.get("command") or "")
        at = tool_input.get("cwd")
        if hazard is UNKNOWN and not at:
            return "a command whose folder is not known"
        why = security.destructive_reason(cmd, cwd, at if isinstance(at, str) else None) or security.prints_secret(cmd)
        if why:
            return why
    if spoken(tool, tool_input, cwd) is None:
        return "too long, outside the project, or with no real place, to be read out"
    return None


@dataclass
class Pending:
    verb: str                       # approve | deny | stop
    lang: str
    chat_id: str | None = None
    title: str = ""
    text: str = ""
    request_id: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])   # what a tap on the screen must name
    readback: tuple | None = None   # the read-back, to say again if it was cut: (key, words)
    readback_utt: int | None = None
    cut: bool = False               # the caller spoke over the read-back
    played_t: float | None = None  # completion on the phone capture clock
    played: bool = False            # the phone finished playing the read-back
    asked_again: int = 0
    at: float = field(default_factory=time.monotonic)

    def expired(self) -> bool:
        return time.monotonic() - self.at > PENDING_S


def hand_off_refusal(said: str, conf: dict, answering: bool = False) -> str | None:
    """Why work must not be handed to a chat on the strength of `said`, or
    None. A hand-off is not read back, so the sentence that starts one must
    have been heard as a sentence: a word or two is what noise and a cough
    are heard as, and a mumble is what the recogniser guessed at. Nothing
    known about it is the same as unsure. `answering`: it answers a question
    the call had just asked ("In which project?" "shop"), where a word is a
    whole answer; it must be heard as clearly."""
    if len(said.split()) < (1 if answering else HAND_OFF_MIN_WORDS):
        return "too short"
    if conf.get("avg_logprob", -9) < YES_MIN_LOGPROB or conf.get("no_speech", 1) > YES_MAX_NO_SPEECH:
        return "unsure"
    return None


def confident_yes(conf: dict) -> bool:
    return (conf.get("avg_logprob", -9) >= YES_MIN_LOGPROB and conf.get("no_speech", 1) <= YES_MAX_NO_SPEECH
            and conf.get("speech_ms", 0) >= YES_MIN_SPEECH_MS and 0 < conf.get("words", 99) <= YES_MAX_WORDS)


def decide(pending: Pending, answer: str, conf: dict, dropped: str | None, *, after_readback: bool = True) -> str:
    """What an utterance heard while `pending` waits does to it:
    `run`, `cancel`, `again` (ask once more), `ignore`, or `other`."""
    if dropped:
        return "ignore"
    if answer == "no":
        return "cancel"
    if answer == "yes":
        if pending.played and after_readback and confident_yes(conf):
            return "run"
        return "again" if pending.asked_again < 2 else "cancel"
    return "other"
