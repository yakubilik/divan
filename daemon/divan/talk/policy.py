"""What a voice may do, and the confirmation without which it does nothing.

Three rules, none of them left to a model:

1. Nothing is sent, started, allowed, denied or stopped on the strength of one
   utterance. The answering model can only *propose*; the daemon reads the
   proposal back, word for word as it would be carried out, and waits.
2. The proposal is carried out only by a second utterance that is, whole, a
   phrase from the yes list, heard with confidence, and begun after the phone
   reported the read-back as played. Anything else drops the proposal.
3. An approval the server's own permission code calls dangerous (it spends
   money, exposes the machine or a secret, can destroy data), one a tool asks
   in a form, and one from a tool this file does not know are never answered
   by voice, whatever was said: the caller is sent to the app.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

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

# Tools whose ordinary approvals a voice may answer. Bash only when
# `security.destructive_reason` finds nothing in the command.
VOICE_TOOLS = frozenset({"Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Read", "Glob", "Grep",
                         "WebFetch", "WebSearch", "TodoWrite"})
STRUCTURED = ("mcp_elicitation", "user_input")


def voice_refusal(tool: str, tool_input: dict, danger: bool, reason: str | None, cwd: str | None) -> str | None:
    """Why this approval must be answered in the app, or None if a voice may."""
    if danger or reason:
        return reason or "dangerous"
    if (tool_input or {}).get("kind") in STRUCTURED:
        return "a form"
    if tool not in VOICE_TOOLS:
        return "an unknown tool"
    if tool == "Bash":
        cmd = str((tool_input or {}).get("command") or "")
        # Asked again here, without `ask_for`: a machine set to be asked only
        # about money still does not get its deletions approved by voice.
        why = security.destructive_reason(cmd, cwd) or security.prints_secret(cmd)
        if why:
            return why
    return None


@dataclass
class Pending:
    verb: str                       # send | start | approve | deny | stop
    lang: str
    chat_id: str | None = None
    title: str = ""
    text: str = ""
    project: dict | None = None
    request_id: str | None = None
    readback_utt: int | None = None
    played: bool = False            # the phone finished playing the read-back
    asked_again: int = 0
    at: float = field(default_factory=time.monotonic)

    def expired(self) -> bool:
        return time.monotonic() - self.at > PENDING_S


def confident_yes(conf: dict) -> bool:
    return (conf.get("avg_logprob", -9) >= YES_MIN_LOGPROB and conf.get("no_speech", 1) <= YES_MAX_NO_SPEECH
            and conf.get("speech_ms", 0) >= YES_MIN_SPEECH_MS and 0 < conf.get("words", 99) <= YES_MAX_WORDS)


def decide(pending: Pending, answer: str, conf: dict, dropped: str | None) -> str:
    """What an utterance heard while `pending` waits does to it:
    `run`, `cancel`, `again` (ask once more), `ignore`, or `other`."""
    if dropped:
        return "ignore"
    if answer == "no":
        return "cancel"
    if answer == "yes":
        if pending.played and confident_yes(conf):
            return "run"
        return "again" if pending.asked_again < 2 else "cancel"
    return "other"
