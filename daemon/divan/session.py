"""ChatSession: one per chat; owns the provider, approvals and event fan-out."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager, nullcontext
from typing import Awaitable, Callable

from . import workers
from .accounts import DEFAULT_ID, USAGE_LIMIT_RE
from .config import Config
from .db import DB, new_id
from .errors import Err
from . import askpass, attachments, hermes, naming, preamble, recap, residents, secret_values, secrets, structured_approval
from .pool import Stop, Wait
from .security import PathPolicy, redact
from .providers.base import CANCELLED_NOTE, EXPIRED, EXPIRED_NOTE, Provider, ProviderConfig
from .providers.claude import ClaudeProvider
from .providers.codex import CodexProvider
from .providers.demo import DemoProvider
from .providers.gemini import GeminiProvider

log = logging.getLogger("rac.session")

_summaries = asyncio.Semaphore(2)

PROVIDERS: dict[str, type[Provider]] = {"claude": ClaudeProvider, "codex": CodexProvider,
                                        "gemini": GeminiProvider}
# How a session is told which tool a chat came from.
TOOL_NAMES = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini (Antigravity)"}
NEW_CHAT_TITLE = "New chat"
# Every title says which project it is about, first. A list of forty chats is
# read by scanning it, and "Fix the login redirect" is the same sentence in
# four repositories; the folder is in the chat's own settings, which is a place
# nobody looks while scanning.
TITLE_SEP = " · "
TITLE_MAX = 60


def with_project(title: str, project: str | None) -> str:
    """`project · title`, once.

    Idempotent on purpose: it is applied when a chat is made, when its first
    message names it and when somebody renames it by hand, and any of those can
    already carry the prefix.
    """
    text = (title or "").strip()[:TITLE_MAX] or NEW_CHAT_TITLE
    if not project:
        return text
    head = f"{project}{TITLE_SEP}"
    if text.casefold().startswith(head.casefold()):
        return text
    return f"{head}{text}"


def is_untitled(title: str) -> bool:
    """A chat still wearing its placeholder, prefixed or not."""
    t = (title or "").strip()
    return t == NEW_CHAT_TITLE or t.endswith(f"{TITLE_SEP}{NEW_CHAT_TITLE}")
# How many messages may wait behind a running turn before a send is refused.
# A queue is a convenience, not an inbox: past this the phone is typing into
# a chat that will not catch up for a very long time.
MAX_QUEUED = 20
# The note a turn opens with when the person changes where they write from
# (`Session._surface_note`); the system prompt says what it means.
SURFACES = {"phone": "Sent from the Divan app on the phone",
            "web": "Sent from the Divan web panel in a browser",
            "shortcut": "Spoken with the iPhone's Action button (or a shortcut), without opening the app; "
                        "this new chat was opened for it. It can be a small errand or the start of long "
                        "work such as deep research: judge which from the words. The person is not looking "
                        "at the chat and is notified when your turn ends"}
# A chat archived by hand while a turn is running stays archived through the
# rest of that turn; only these bring it back before the turn is over — the
# person wrote to it, or it needs the person.
WAKES_ARCHIVED = frozenset({"message.user", "approval.request"})

# A finished turn is pushed to the phone only once per message the person
# sent from it, and only when the answer took longer than this: a reply that
# came while they were still holding the phone is not news, and neither are the
# turns an agent starts on its own afterwards, nor chats only agents, routines
# or other computers write to (2 Dec 2026, "everything sends a push"). A
# message from the phone is marked `phone` (`send`).
DONE_PUSH_AFTER_S = 60
# A turn whose CLI was killed from outside is picked up again this many times
# before it is reported as failed.
REVIVE_MAX = 2
# How long a task left running in the background keeps an idle chat's CLI open
# (`has_background`). A helper or a build finishes well inside it; a dev server
# that never ends stops holding the chat after it.
BG_KEEPALIVE_S = 3 * 3600
# How long a chat may say it is working with no turn running before the reaper
# ends that turn for it (`SessionManager.settle_stale`). Well past the instant
# between a send marking the chat running and its turn starting.
STALE_STATUS_S = 60
REVIVE_PROMPT = ("[Divan] The process running this session was stopped from outside in the "
                 "middle of your turn and has been started again. Nobody asked anything new. Carry on "
                 "with what you were doing from where it stopped; do not start over, and do not "
                 "mention this note unless it changes something for the person.")

# A turn refused with "Failed to authenticate" is tried again on a fresh CLI
# process this many times before the chat is moved to another sign-in. Nearly
# every such refusal is two processes on one sign-in racing to renew its
# single-use refresh token: the loser fails, and a process started after the
# winner reads the renewed token and works.
AUTH_RETRY_MAX = 2
AUTH_RETRY_DELAY_S = 1.5

# A turn refused with a plan-limit message while the account's own windows all
# read "allowed" is tried once more after this long, quietly. 5 Nov 2026
# 23:31-23:43 three chats on one sign-in got "You've hit your monthly spend
# limit … resets 12am" and the same sign-in answered their next message within
# minutes; one waited for a "??" (night watch A91). A limit the windows confirm
# goes to the pool as before; this is only for the refusal nothing else backs.
LIMIT_BLIP_RE = USAGE_LIMIT_RE
LIMIT_BLIP_DELAY_S = 60.0

# A limit refusal that comes back as the turn's own result (past the quiet
# retry above) hands the turn to the pool like a mid-turn window report does.
# 23 Nov 2026 17:44 a continuation turn — woken by a finished background task,
# so never checked by the pool before it opened — got "You've hit your monthly
# spend limit" and simply ended in an error for two hours while another
# sign-in had room. Capped per run so sign-ins refusing in turn cannot loop.
LIMIT_MOVES_MAX = 3

# A turn the tool gave up on because it could not reach its API waits for the
# connection and carries on (`_past_network_loss`). 14 Dec 2026 20:47-00:08
# this Mac lost its internet and every running turn ended in "API Error: Can't
# reach the API server (ENOTFOUND)", to be picked up again by hand.
NET_LOST_RE = re.compile(
    r"ENOTFOUND|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH|ECONNRESET|ECONNREFUSED|ETIMEDOUT"
    r"|can't reach the API server|connection error|network issue|error sending request"
    r"|stream disconnected|getaddrinfo|could not resolve host|fetch failed", re.I)
# Where the connection is looked for: a DNS lookup and a TCP handshake, nothing sent.
NET_PROBE = ("api.anthropic.com", 443)
NET_POLL_S = 15.0
NET_BLIP_DELAY_S = 10.0
# Per turn, so a tool that keeps saying "connection error" while the network
# is up cannot loop.
NET_RETRY_MAX = 3
NET_PROMPT = ("[Divan] This computer lost its internet connection in the middle of your turn and "
              "the request failed; the connection is back now. Nobody asked anything new. Check "
              "what was already done, then carry on from where it stopped; do not start over, and "
              "do not mention this note unless it changes something for the person.")


async def _online() -> bool:
    """Whether the API host takes a connection right now."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(*NET_PROBE), 5.0)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True

# Rebuilding a dropped CLI session from the chat's own event log.
# A chat outlives the CLI session behind it: switching account or tool clears the
# resume id, and the next turn opens a session that has never seen this chat.
RECAP_MESSAGES = 30       # messages kept after filtering
RECAP_MSG_CHARS = 1200    # per message
RECAP_TOTAL_CHARS = 12000 # whole recap

# Handed to the sign-in that picks a turn up after the pool moved it. The
# transcript comes first (see _build_recap), this says what to do with it.
RESUME_NOTE = (
    "The account this chat runs on reached its plan limit part-way through that "
    "last turn. The limit has reset and this is the same session, so nothing is "
    "lost. Carry on from where it stopped: check what was already done before "
    "redoing any of it, then finish what the user asked for."
)

# A chat that moves to another tool starts there with nothing of its own
# history. A short tail of the chat's log (`_build_recap`) loses every tool
# call and file the old tool read; its own transcript has all of it, so the
# new tool is pointed at that file and reads it itself (owner, 7 Dec 2026).
def handoff_note(path: str, tool: str) -> str:
    name = TOOL_NAMES.get(tool, tool)
    return (
        f"[Divan] This chat ran on {name} until now and has moved to you. Everything said "
        f"and done in it so far, every message, tool call and result, is in {name}'s own "
        f"transcript at {path} . Before anything else, read that file with your file tool "
        "(it can be long: read its end first, then earlier parts as you need them). Do not "
        "ask the user to repeat what is in it, and do not look for other transcripts: that "
        "file is this chat.\n\n"
    )


# What a session that picked a chat up from another tool is told to do with
# that transcript, when the move came part-way through a turn rather than with
# a new message.
MOVED_NOTE = (
    "Carry on from where that transcript stops. What it shows as done is done: look "
    "before you redo any of it, then finish what the user asked for."
)

# After a limit is said to reset, a little longer: the reset time is the
# plan's, and the first request on the dot can still be refused.
RESET_SLACK_S = 30.0
# A wait that ends on another full account waits again; this many times, then
# it stops rather than opening a turn on a still-blocked account.
MAX_WAITS = 4

HANDOVER_NOTE = (
    "The account this chat was running on reached its plan limit part-way "
    "through that last turn, so the work has moved to the user's next sign-in "
    "\u2014 this session. Same model, same effort; a different context, which is "
    "why the transcript is above.\n\n"
    "Carry on from where it stopped. What the transcript shows as already done "
    "is done: the switch undoes nothing, so a file that was written is still "
    "written and a command that ran still ran. Look before you redo any of it "
    "\u2014 read the files, check the working tree \u2014 and then finish what the user "
    "asked for. Say nothing about the switch; the user has already been told."
)

# Chat columns that _make_provider reads. Changing one of these means the live
# provider is built from stale settings and has to be rebuilt. Keep this in step
# with _make_provider: a field missing here is a setting the phone cannot change.
PROVIDER_FIELDS = frozenset({
    "provider", "model", "effort", "perm_mode", "cwd", "agent_id",
    "account_id", "provider_session_id", "max_turns", "max_budget_usd",
})

# broadcast(event_dict) -> None  (server fans out to connected devices)
BroadcastFn = Callable[[dict], Awaitable[None]]
# notify(kind, chat) -> None      (push notifications)
NotifyFn = Callable[[str, dict], Awaitable[None]]


class ChatSession:
    # set by SessionManager: chat -> the account's CLI home (raises if removed)
    resolve_account = None
    agent_prompt = None
    agent_installed = None
    # set by SessionManager: chat -> account id to move, Wait, Stop, or None to stay.
    # The pool's whole decision lives behind this; a pinned chat, or a daemon
    # with the pool off, simply always gets None back.
    pool_pick = None
    # set by SessionManager: chat -> next sign-in, Wait, or Stop. None when
    # the pool is disabled. Asked *after* the turn has already been stopped, never
    # before: it costs a subprocess, and a turn that is over its plan must not
    # keep generating through it.
    pool_next = None
    # `chat -> bool`: may the pool move this chat at all? With it off there is
    # nothing to hand a refused turn to, and "every sign-in is out of plan"
    # would be said about sign-ins nobody looked at. None means yes.
    pool_on = None
    # `(chat, failed) -> account id | None`: the sign-in a chat should run on
    # instead of its own, when its own cannot authenticate. `failed` says a
    # turn was just refused there; without it this only checks.
    live_account = None

    def __init__(self, chat: dict, db: DB, cfg: Config, broadcast: BroadcastFn, notify: NotifyFn):
        self.chat_id = chat["id"]
        self.db = db
        self.cfg = cfg
        self.broadcast = broadcast
        self.notify = notify
        self.policy = PathPolicy(cfg.allowed_roots, cfg.denied_paths)
        self.provider: Provider | None = None
        self._provider_owner: str | None = None
        # Resume permission can be revoked while the old provider still runs.
        self._provider_quota_owner: str | None = None
        self._provider_quota_generation = 0
        self.running: asyncio.Task | None = None
        # Set when somebody archives the chat while a turn is running: that
        # turn's own tool calls and reply are not "something happened here",
        # they are what the person just put away (see `emit`).
        self._archived_mid_turn = False
        # A job's own chat (a routine's run, a posting agent) stays with the
        # jobs: only a person writing in it, or a question for them, brings it
        # back to the list. Its turns ending is not news either (`notify`).
        self._job = bool(chat.get("background"))
        # Messages typed while a turn was still going. The running turn drains
        # them one by one when it finishes, so the phone never has to stop the
        # agent just to get a word in.
        self.queued: list[tuple[str, list[dict], int]] = []
        self._send_now: list[tuple[str, list[dict], int]] = []
        self._owned_deliveries: set[int] = set()
        self._turn_id: str | None = None
        self._stopped = asyncio.Event()
        self._interrupting = 0
        # When the last message from the phone still owed a push was sent
        # (`_finish`). Read back from disk, so a turn that outlives a daemon
        # restart is still pushed: one newer than the chat's last idle was
        # never answered.
        asked = db.last_phone_message_ts(self.chat_id)
        self._asked_at: float | None = asked if asked and asked > (chat.get("done_at") or 0) else None
        self.pending: dict[str, asyncio.Future] = {}
        self._approval_inputs: dict[str, dict] = {}
        self._approval_structured: dict[str, bool] = {}
        self.last_active = time.monotonic()
        # What the provider says is running in the background (`_on_tasks`).
        self.bg: list[dict] = []
        # Wall clock at which the turn now running started, or None between
        # turns. `updated_at` cannot answer this — an approval moves it too —
        # and "how long has it been at this" is the first thing anyone asks the
        # concierge over a call.
        self.turn_started: float | None = None
        self.lock = asyncio.Lock()
        # settings changed since the provider was built; the next turn rebuilds
        self.dirty = False
        # transcript to hand a freshly opened CLI session, built once per provider
        self._recap_pending = False
        self._recap: str | None = None
        # `handoff_note` for a chat that just came from another tool, given
        # with the next prompt in place of the recap.
        self._handoff: str | None = chat.get("handoff_note") or None
        # The environment of the chat's own account for auxiliary calls, set by the
        # manager; and the asking itself, while one is in the air.
        self.naming_env = None
        self._renaming: asyncio.Task | None = None
        # …and the same for what the chat is working on and what it has done
        # (`recap`). `_recap_again` is a turn that ended while one was asked.
        self._recapping: asyncio.Task | None = None
        self._recap_again = False
        # Hermes's review after a turn, while one runs (`_review_if_due`).
        self._reviewing: asyncio.Task | None = None
        # Hermes's note on changed skills, while it is asked for (`_note_skills`).
        self._noting: asyncio.Task | None = None
        self._note_again = False
        # A move the pool asked for while this turn was running: the account it
        # goes to, and why. The turn is interrupted, and _run reads this once
        # the interrupt has come back, rather than tearing the provider down
        # underneath a coroutine that is still draining it.
        self._handover: tuple[str | None, str] | None = None
        self._retry_handover = False
        self._turn_has_output = False
        # Whether this turn's message is in the tool's session: some attempt
        # wrote it there and was not refused (`_run_provider`), and whether the
        # last attempt was that one.
        self._delivered = self._took_last = False
        #: The provider's streamed text, held back where it could be the start
        #: of a known keychain value (secret_values.Stream): the pieces a
        #: client joins never hold one whole. What is held goes out when the
        #: stream ends: a stored provider event, or the end of the turn.
        self._stream = secret_values.Stream()
        #: What a silent turn was asked: on no timeline, so a move to another
        #: sign-in has to carry it along itself.
        self._unsaid: str | None = None
        # The message the running turn delivers, and the surface it tells the
        # model about, once the provider has the prompt (_surface_note).
        self._turn_seq: int | None = None
        self._surface_pending: str | None = None
        # limit refusals handed to the pool in this run of turns (LIMIT_MOVES_MAX)
        self._limit_moves = 0
        # A wait the pool asked for before the turn opened, done by `_run`
        # rather than under the lock `_prepare` is called with.
        self._pending_wait: Wait | Stop | None = None
        # Set while the chat is waiting for a limit to reset; `interrupt` sets
        # it to wake the wait up and stop.
        self._wake: asyncio.Event | None = None
        self._pool_recheck = False
        # Where a key pasted into a message is kept; None is the login keychain.
        # A test hands in its own so it never writes to the real one.
        self.keychain = None

    # ── events ─────────────────────────────────────────────────────────────
    @asynccontextmanager
    async def _view_ownership(self, payload: dict, *, locked: bool = False, publish: bool = False):
        paths = attachments.view_paths(payload) if payload.get("attachments") else set()
        async with self.db.view_lock if (paths or publish) and not locked else nullcontext():
            # A prebuilt attachment may have waited behind the deletion of its
            # last owner. Serializing the write alone would preserve a dead path.
            if paths and not await workers.run(lambda: all(p.is_file() for p in paths)):
                raise Err("delivery_failed", "This image is no longer available. Attach it again and resend.")
            yield bool(paths or publish or locked)

    async def emit(self, type_: str, payload: dict, persist: bool,
                   require_broadcast: bool = True, *, views_locked: bool = False) -> dict | None:
        # A `rac-secret-` item named here (a share, the token `divan secret put`
        # prints, a command reading or writing one) is read now, before this
        # payload is stored or sent: its value, new or just changed, is blanked
        # here and from then on. Streamed text reads only a first mention.
        named = secret_values.to_read(payload, streamed=type_ in secret_values.STREAMED)
        if named:
            await workers.run(secret_values.refresh, named)
        payload = secret_values.scrub_obj(payload)
        if type_ == "tool.use" and isinstance(payload.get("input"), dict):
            # What a tool was called with is kept and shown as what it printed
            # is: a key-shaped value in a command, a diff or an argument is
            # masked, whichever provider's agent wrote it.
            payload = {**payload, "input": _redacted(payload["input"])}
        stream = getattr(self, "_stream", None)
        if type_ in ("turn.done", "turn.error") and stream is not None:
            # A turn that ended without its message (stopped, failed) must not
            # leave text held for the next one: its segments start at 0 again.
            for k, d in stream.flush():
                await self.emit(k, d, False)
        if persist:
            # This decision belongs to the queue as it stood before any
            # broadcast can yield and admit a newer request.
            if type_ == "pool.exhausted":
                await self._broadcast_delivery(self.db.cancel_deliveries(self.chat_id, ("pending", "running")))
            # Something happened here, so an archived chat — archived by hand
            # or for going quiet — is back in the list, and told so before the
            # event itself so the list has the chat the event belongs to.
            # A note a job leaves in its own chat out of sight (`quiet`, the
            # ticket queue's hidden chats) is not somebody writing in it.
            quiet = type_ == "message.user" and self._job and bool(payload.get("quiet"))
            if type_ == "message.user" and not quiet:
                self._job = False
                if payload.get("phone"):
                    # Spoken from outside the app: nobody is looking, so even a
                    # quick answer is news.
                    self._asked_at = time.time() - (DONE_PUSH_AFTER_S if payload.get("via") == "shortcut" else 0)
                elif payload.get("from_chat") and not payload.get("queued"):
                    # A note from another agent starts a turn of its own; an
                    # earlier phone message already answered is not owed a
                    # push at its end. Queued behind the person's turn, the
                    # push the person is owed still comes when the chat idles.
                    self._asked_at = None
            if (type_ in WAKES_ARCHIVED and not quiet) or not (self._archived_mid_turn or self._job):
                self._archived_mid_turn = False
                chat = self.db.unarchive(self.chat_id)
                if chat is not None:
                    await self.broadcast({"seq": None, "chat_id": self.chat_id, "event": "chat.updated",
                                          "data": chat, "ts": time.time()})
        found = []
        if type_ == "message.assistant" and payload.get("text"):
            def prepare():
                return attachments.with_peaks(attachments.extract(payload["text"], self.policy, self.chat_id))
            found = await workers.run(prepare)
        # Only shared image publication needs the deletion lock. Audio decoding
        # and ordinary stream events must not wait on another chat's pictures.
        views = any(a.get("kind") == "image" for a in found)
        async with self._view_ownership({"attachments": found} if found else payload,
                                       locked=views_locked, publish=views):
            if persist and self.db.get_chat(self.chat_id) is None:
                return
            if found:
                if views:
                    prepared = []
                    def publish():
                        prepared.extend(attachments.keep_views(found))
                        return prepared
                    try:
                        found = await workers.run(publish)
                    except BaseException:
                        unused = attachments.view_paths({"attachments": prepared}) - self.db._view_paths()
                        await workers.run(attachments.discard_views, unused)
                        raise
                payload = {**payload, "attachments": found}
            if persist:
                if type_ in ("turn.done", "turn.error"):
                    async with self.lock:
                        ev = self.db.append_event(self.chat_id, type_, payload, turn_id=self._turn_id)
                else:
                    steered = (type_ == "message.user" and self.is_busy() and not payload.get("queued"))
                    ev = self.db.append_event(self.chat_id, type_, payload,
                                              turn_id=self._turn_id if steered else None)
                    if steered:
                        self._owned_deliveries.add(ev["seq"])
                if type_ in ("turn.done", "turn.error"):
                    self._archived_mid_turn = False
            else:
                ev = {"seq": None, "chat_id": self.chat_id, "event": type_,
                      "data": payload, "ts": time.time()}
        try:
            await self.broadcast(ev)
        except Exception:
            if require_broadcast:
                raise
            log.exception("could not broadcast an admitted message")
        return ev

    async def _set_status(self, status: str, **fields) -> None:
        if status == "running" and self.pending:
            status = "awaiting_approval"
        chat = self.db.update_chat(self.chat_id, status=status, **fields)
        await self.broadcast({"seq": None, "chat_id": self.chat_id, "event": "chat.updated",
                              "data": chat, "ts": time.time()})

    # ── approvals ──────────────────────────────────────────────────────────
    async def _approval(self, tool: str, tool_input: dict, reason: str | None,
                        hazard: str | None | bool = False, *,
                        structured: bool = False) -> str | dict:
        """`hazard` is what the command guard found before `ask_for` was
        applied (None: it looked and found nothing; False: nobody looked). The
        reason shown to a person follows the machine's settings; a call does
        not allow by voice what the guard calls destructive, whatever they are."""
        req_id = new_id()
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        is_structured = bool(structured)
        self.pending[req_id] = fut
        self._approval_inputs[req_id] = tool_input
        self._approval_structured[req_id] = is_structured
        try:
            # The chat row, the list and the banner carry it: no known value in it.
            preview = secret_values.scrub(_preview(tool, tool_input))
            request: dict = {"request_id": req_id, "tool": tool, "input": tool_input,
                             "preview": preview, "danger": reason is not None, "reason": reason}
            if is_structured:
                request["structured"] = True
            if hazard is not False:
                request["hazard"] = hazard
            await self.emit("approval.request", request, True)
            await self._set_status("awaiting_approval", last_preview=preview)
            chat = self.db.get_chat(self.chat_id) or {}
            await self.notify("approval", {**chat, "preview": preview})
            try:
                decision = await asyncio.wait_for(fut, timeout=self.cfg.approval_timeout_s)
            except asyncio.TimeoutError:
                decision = "deny" if is_structured else EXPIRED
                await self.emit("approval.resolved", {"request_id": req_id, "decision": EXPIRED,
                                                      "why": "timeout", "note": EXPIRED_NOTE}, True)
            else:
                # Structured answers may contain secrets; only record the decision.
                outcome = decision.get("decision", "deny") if isinstance(decision, dict) else decision
                await self.emit("approval.resolved", {"request_id": req_id, "decision": outcome}, True)
            return decision
        except BaseException:
            if self.db.approval_outcome(self.chat_id, req_id) is None:
                await self.emit("approval.resolved", {"request_id": req_id, "decision": EXPIRED,
                                                      "why": "cancelled", "note": CANCELLED_NOTE}, True)
            raise
        finally:
            self.pending.pop(req_id, None)
            self._approval_inputs.pop(req_id, None)
            self._approval_structured.pop(req_id, None)
            if not fut.done():
                fut.cancel()
            chat = self.db.get_chat(self.chat_id) or {}
            if chat.get("status") == "awaiting_approval":
                # Asked by a helper after the turn ended: nothing is running.
                # A turn `close` cut is `end_cut_turn`'s to end.
                await self._set_status("awaiting_approval" if self.pending
                                       else "running" if self.is_busy() or getattr(self, "_cut", False)
                                       else "idle")

    def respond(self, request_id: str, decision: str, response: object = None) -> bool:
        """Answer a waiting request. False when it is no longer waiting: see `approval_gone`."""
        fut = self.pending.get(request_id)
        if fut is None or fut.done():
            return False
        request = self._approval_inputs.get(request_id, {})
        if getattr(self, "_approval_structured", {}).get(request_id):
            # Validate before completion so a corrected answer can retry.
            value = structured_approval.validate_response(request, decision, response)
        else:
            value = decision if decision in ("allow", "allow_session", "deny") else "deny"
        fut.set_result(value)
        return True

    # ── provider ───────────────────────────────────────────────────────────
    @staticmethod
    def _session_owner(chat: dict) -> str:
        provider = chat["provider"]
        return f"{provider}:{chat.get('account_id') or DEFAULT_ID + '-' + provider}"

    def _build_provider(self, chat: dict) -> Provider:
        self._provider_quota_generation = self.db.quota_generation(self._session_owner(chat).split(":", 1)[1])
        provider = self._make_provider(chat)
        self._provider_owner = self._session_owner(chat)
        self._provider_quota_owner = self._provider_owner
        return provider

    def _remember_session(self, owner: str, session_id: str) -> None:
        # Replacing credentials invalidates the old provider even when the
        # account row keeps its id. Its late completion cannot restore a
        # resume handle belonging to the previous sign-in.
        if owner != self._provider_owner:
            return
        chat = self.db.get_chat(self.chat_id)
        if chat is None:
            return
        ids = json.loads(chat.get("session_ids") or "{}")
        ids[owner] = session_id
        fields = {"session_ids": json.dumps(ids)}
        if self._session_owner(chat) == owner:
            fields["provider_session_id"] = session_id
        self.db.update_chat(self.chat_id, **fields)

    def _make_provider(self, chat: dict) -> Provider:
        # A demo machine runs the script for every chat, including one made
        # before the switch was turned on: it has no CLI to run anything else.
        cls = DemoProvider if self.cfg.demo else PROVIDERS.get(chat["provider"], ClaudeProvider)
        home, env = self.resolve_account(chat) if self.resolve_account else (None, {})
        cost_total, cost_session = self.db.last_cost_total(self.chat_id)
        pc = ProviderConfig(
            account_home=home, account_id=chat.get("account_id"), account_env=env,
            model=chat["model"], effort=chat.get("effort"), perm_mode=chat["perm_mode"],
            agent_prompt=self.agent_prompt(chat) if self.agent_prompt else None,
            agent_name=chat.get("agent_id"),
            agent_installed=bool(self.agent_installed(chat)) if self.agent_installed else False,
            cwd=chat["cwd"], session_id=chat.get("provider_session_id"),
            max_turns=chat.get("max_turns"), max_budget_usd=chat.get("max_budget_usd"),
            cost_baseline_usd=cost_total, cost_baseline_session=cost_session,
            chat_id=self.chat_id, bypass_asks=self.cfg.bypass_asks,
            ask_for=self.cfg.ask_for, approval_timeout_s=self.cfg.approval_timeout_s,
            extra_env=askpass.configure(self.cfg),
            language=getattr(self.cfg, "language", "") or "",
        )
        pc.preamble = preamble.build(self.cfg, pc, chat["provider"], include_style=False)
        pc.style = preamble.style_block(self.cfg)
        # A settings edit can change the chat row while this provider is still
        # finishing its turn. Its quota reports always belong to its own login.
        provider_name, account_key = self._session_owner(chat).split(":", 1)
        generation = self.db.quota_generation(account_key)

        stream = getattr(self, "_stream", None)
        if stream is None:
            stream = self._stream = secret_values.Stream()

        async def emit(kind, data, persist):
            if kind in ("text.delta", "thinking.delta", "message.assistant", "tool.use", "tool.result"):
                self._turn_has_output = True
            if kind in secret_values.STREAMED:
                # An item first named in this piece, or across the held end and
                # it, is read before the piece is cut.
                named = secret_values.to_read(stream.pending(kind, data), streamed=True)
                if named:
                    await workers.run(secret_values.refresh, named)
                first, data = stream.feed(kind, data)
                for k, d in first:
                    await self.emit(k, d, False)
                if data is None:
                    return
            elif persist:
                # A stored event ends what was streamed before it: the message
                # it was the text of, or a tool call after it.
                for k, d in stream.flush():
                    await self.emit(k, d, False)
            if kind == "limits":
                data = {**data, "account_id": account_key, "provider": provider_name}
                # Limits are a live provider reading. The generation belongs to the
                # local quota observer and is omitted from the wire envelope.
                await self.broadcast({"seq": None, "chat_id": self.chat_id, "event": kind,
                                      "data": data, "ts": time.time(), "_quota_generation": generation})
            else:
                await self.emit(kind, data, persist)

        provider = cls(pc, emit, self._approval)
        provider.on_idle_output = self._on_idle_output
        provider.on_tasks = self._on_tasks
        provider.last_said = lambda: self.db.last_user_text(self.chat_id)
        return provider

    async def _on_tasks(self, tasks: list[dict]) -> None:
        """What the chat has running in the background, onto the chat row.

        This is what the lists read "still working" from once the turn that
        started a helper or a background build has ended — the status alone
        says idle there, and the work is not done.
        """
        self.bg = tasks
        if tasks:
            self.last_active = time.monotonic()
        chat = self.db.mark_chat(self.chat_id, bg=json.dumps(tasks))
        if chat is not None:
            await self.broadcast({"seq": None, "chat_id": self.chat_id, "event": "chat.updated",
                                  "data": chat, "ts": time.time()})

    def has_background(self) -> bool:
        """Background work young enough to still be the chat's job.

        A dev server or a `tail -f` started in the background may never end,
        and a chat kept alive for one would keep its CLI forever. Past
        BG_KEEPALIVE_S a task no longer holds the session open.
        """
        now = time.time()
        return any(now - float(t.get("since") or 0) < BG_KEEPALIVE_S for t in self.bg)

    def _build_recap(self, incoming: str, handover: bool = False,
                     incoming_logged: bool = True) -> str | None:
        """The chat's recent transcript, addressed to a session that never saw it.

        A chat is not the CLI session behind it. Change the account or the tool
        and the resume id is gone — rightly, it means nothing to the new one —
        but the chat on screen still shows every message that came before. The
        model then wakes up blank behind a long conversation, and a "carry on"
        has nothing to carry on from.

        Left to itself the model goes looking for the missing context in the
        tool's transcript directory, which is keyed by working folder, not by
        chat. Every chat opened on the same folder is sitting in there, and the
        most recent one is not this one. That is how a chat gets answered as if
        it were a different chat entirely. The event log is the only record that
        is actually this chat's, so it is the one we replay.

        `handover` is the same replay for a different reason: the pool moved a
        running turn to another sign-in. Nothing was restarted and nobody typed
        anything new, so what follows the transcript is an instruction rather
        than a message from the user.
        """
        if self._handoff:
            return None         # the old tool's whole transcript is read instead
        last = self.db.last_seq(self.chat_id)
        if last <= 0:
            return None
        # The chat's own last messages, however many events other chats or
        # this chat's tool calls wrote in between. One more than is kept, for
        # the copy of the incoming message that may already be logged.
        events = self.db.last_spoken(self.chat_id, RECAP_MESSAGES + 1)
        speakers = {"message.user": "User", "message.assistant": "You"}
        lines: list[str] = []
        for e in events:
            who = speakers.get(e["event"])
            if who is None:
                continue
            body = plain((e.get("data") or {}).get("text") or "")
            if body:
                lines.append(f"{who}: {body[:RECAP_MSG_CHARS]}")
        # Queued and resumed messages are already logged; a fresh idle send
        # has not been accepted yet. Quoting it back as history
        # would read as if the user had said it twice.
        # Exactly one copy can be there, so only one may be dropped: a user who
        # really did say the same thing twice keeps both.
        tail = f"User: {plain(incoming)[:RECAP_MSG_CHARS]}"
        if incoming_logged and lines and lines[-1] == tail:
            lines.pop()
        if not lines:
            return None
        lines = lines[-RECAP_MESSAGES:]
        total = 0
        kept: list[str] = []
        for line in reversed(lines):
            total += len(line) + 1
            if kept and total > RECAP_TOTAL_CHARS:
                break
            kept.append(line)
        kept.reverse()
        body = "\n".join(kept)
        opening = (
            "[Divan] This turn changed hands part-way through, so this "
            "chat's history is not in your context. It is still on the user's "
            "screen, and the instruction below continues it. What follows is the "
            "tail of this chat's own transcript.\n\n"
        ) if handover else (
            "[Divan] Your session was restarted, so this chat's history "
            "is not in your context. It is still on the user's screen, and the "
            "message below continues it. What follows is the tail of this chat's "
            "own transcript.\n\n"
        )
        return (
            opening +
            "Do not go looking for more of it on disk. Transcript folders are "
            "keyed by working folder, and other chats share this one — the "
            "recent sessions you would find there are not this conversation. If "
            "what you need is not below, say so and ask.\n\n"
            f"--- transcript, oldest first ---\n{body}\n"
            "--- end of transcript ---\n\n"
            + ("What to do now:\n\n" if handover else "The user's new message:\n\n")
        )

    async def reconfigure(self, *, invalidated_owner: str | None = None) -> None:
        """Called after chat settings change: drop the provider so the next turn
        picks up the new model/perm/account/cwd (resume id keeps the context).

        A turn in flight keeps the provider it started with — the CLI session is
        already connected with the old options and cannot be re-opened under it.
        The flag is what makes the change survive: the next turn rebuilds. Before
        it existed, a change made while the model was answering was dropped on the
        floor and the chat kept the old settings until the idle reaper got to it.
        """
        self.dirty = True
        if invalidated_owner == self._provider_owner:
            self._provider_owner = None
        # Under the send lock: a message being prepared either finishes first
        # (and the flag rebuilds the next turn) or waits for the close, so a
        # turn never opens on, or loses, the provider being closed.
        async with self.lock:
            if self.is_busy():
                return
            await self._rebuild()

    async def _swap_provider(self, chat: dict) -> None:
        """Put a provider built from `chat` in place, then close the old one:
        `provider` is never None while a turn is under way."""
        if self._stopped.is_set():
            return
        old, self.provider = self.provider, self._build_provider(chat)
        self.dirty = False
        if old:
            await old.close()

    async def _rebuild(self) -> None:
        self.dirty = False
        # Let go before awaiting the close: a turn prepared meanwhile must
        # build its own provider, not open on the one being closed.
        old, self.provider = self.provider, None
        self._provider_quota_owner = None
        if old:
            await old.close()

    # ── the pool ───────────────────────────────────────────────────────────
    async def _pool_before_turn(self, chat: dict) -> dict:
        """Move the chat off a spent sign-in before the turn opens on it.

        The cheapest place there is to switch: no session has been connected
        yet, so nothing is thrown away. `handover` below is the same decision
        made too late to be free — it only happens when a window fills while
        the model is already talking.
        """
        if self.live_account:
            try:
                live = await self.live_account(chat, False)
            except Exception:
                log.exception("could not check the chat's sign-in")
                live = None
            if live and live != chat.get("account_id"):
                chat = await self._rebind(chat, live, "auth")
        if not self.pool_pick:
            return chat
        try:
            account_id = await self.pool_pick(chat)
        except Exception:
            log.exception("the pool could not choose an account")
            account_id = Stop()
        if isinstance(account_id, (Wait, Stop)):
            self._pending_wait = account_id
            return chat
        if not account_id or account_id == chat.get("account_id"):
            return chat
        return await self._rebind(chat, account_id, "limit")

    async def _wait_for_reset(self, until: float, stay: bool) -> bool:
        """Sleep until a plan limit resets. False when the user stopped it.

        The chat stays `running` through it, with the time it will carry on at
        in its preview, so the list says why nothing is happening and when it
        will. Whatever is queued behind the turn waits with it.
        """
        stopped = getattr(self, "_stopped", None)
        if stopped is not None and stopped.is_set():
            return False
        self._wake = asyncio.Event()
        try:
            at = time.strftime("%H:%M", time.localtime(until))
            await self.emit("pool.waiting", {"until": until, "same_account": stay}, True)
            await self._set_status("running", last_preview=f"Usage limit — carries on at {at}")
            log.info("chat %s: waiting for the limit until %s (%s)", self.chat_id, at,
                     "same account" if stay else "every account is spent")
            await asyncio.wait_for(self._wake.wait(), max(0.0, until - time.time()) + RESET_SLACK_S)
            return self._pool_recheck
        except asyncio.TimeoutError:
            return True
        finally:
            self._wake = None
            self._pool_recheck = False

    def recheck_pool(self) -> None:
        if self._wake is not None and self._wake.is_set() and not self._pool_recheck:
            return  # A user stop already won this wait.
        self._pool_recheck = True
        if self._wake is not None:
            self._wake.set()

    async def _retry_needs_handover(self, chat: dict) -> bool:
        """Retries must honor the same quota decision as a new user turn."""
        if not self.pool_pick:
            return False
        try:
            plan = await self.pool_pick(chat)
        except Exception:
            log.exception("the pool could not check an account before retrying")
            plan = Stop()
        if plan is None:
            return False
        self._handover = (plan if isinstance(plan, str) else None, "limit")
        self._retry_handover = True
        return True

    async def _settle(self, chat: dict, plan, reason: str) -> dict | None:
        """Follow the pool's answer until there is an account to run on.

        Returns the chat — moved, or where it was once its limit reset — or
        None when the user stopped the wait or the pool remains blocked. After a wait the pool is asked
        again: the account that came back may not be the one the chat is on.
        """
        elapsed_waits = 0
        while isinstance(plan, Wait) and elapsed_waits < MAX_WAITS:
            if self._pool_recheck:
                self._pool_recheck = False
            elif not await self._wait_for_reset(plan.until, plan.stay):
                return None
            # Sign-in/quota updates can wake this sleep early. They are only
            # rechecks, not a failed reset, and must not consume the retry cap.
            if time.time() >= plan.until:
                elapsed_waits += 1
            chat = self.db.get_chat(self.chat_id) or chat
            # A CLI process that sat through a long sleep is not one to trust.
            self.dirty = True
            if self._stopped.is_set():
                return None
            try:
                plan = await self.pool_pick(chat) if self.pool_pick else None
                if self._stopped.is_set():
                    return None
            except Exception:
                log.exception("the pool could not choose an account after the wait")
                plan = Stop()
        if isinstance(plan, (Wait, Stop)):
            async with self.lock:
                self.queued.clear()
                self._send_now.clear()
            await self.emit("pool.exhausted", {
                "account_id": chat.get("account_id"), "window": None,
                "until": plan.until if isinstance(plan, Wait) else None,
            }, True)
            return None
        if isinstance(plan, (str, dict)) and plan != chat.get("account_id"):
            if self._stopped.is_set():
                return None
            chat = await self._rebind(chat, plan, reason)
        return None if self._stopped.is_set() else chat

    async def _rebind(self, chat: dict, account_id: str | dict, reason: str) -> dict:
        """Point the chat at another sign-in, and say so on the timeline.

        The resume id stays behind with the old account. It names a transcript
        in that account's config dir and means nothing to any other sign-in;
        clearing it is what makes the next turn replay the chat's own log
        instead of waking up blank behind a long conversation.
        """
        was = chat.get("account_id")
        # A dict from the pool also moves the chat to another provider, and
        # says where the old one's transcript is (`handoff_note`).
        fields = dict(account_id) if isinstance(account_id, dict) else {"account_id": account_id}
        if isinstance(account_id, dict):
            self._handoff = fields.pop("handoff", None)
            fields["handoff_note"] = self._handoff
        updated = self.db.update_chat(self.chat_id, provider_session_id=None, **fields) or chat
        await self.emit("account.switched", {
            "from": was, "to": fields["account_id"], "reason": reason,
            "provider": updated.get("provider"),
        }, True)
        self.dirty = True
        return updated

    async def handover(self, account_id: str | None = None, reason: str = "limit") -> bool:
        """Take the running turn off this account.

        Interrupting is all that happens here, and that is the point: this is
        called because the account has run out of plan, and until the interrupt
        lands the model is still generating on it. `account_id` is normally
        None — where the turn goes next is worked out in `_apply_handover`,
        after the model has stopped, because choosing costs a subprocess and
        nothing worth a subprocess should sit in front of the stop.

        The provider is still draining the turn it has just been told to stop,
        so it is not torn down here either; `_run` does the rest once the
        interrupt comes back.

        Nothing queued is dropped. Those messages were typed for the chat, not
        for the sign-in, and they follow it across.
        """
        if self._handover is not None or not self.is_busy():
            return False
        self._handover = (account_id, reason)
        if self.provider:
            await self.provider.interrupt()
        return True

    async def _apply_handover(self) -> str | None:
        """Rebuild the interrupted turn on the next sign-in.

        Returns the prompt that carries it there — the chat's transcript, then
        the note telling the new session what it has walked into — or None when
        there is nowhere to carry it to and the chat has to stop.

        Stopping is the right end for that case, not carrying on where it was.
        The turn was interrupted because the account is out of plan; letting it
        resume there would either be refused or, on a sign-in that can bill
        past its plan, be exactly the spending the user asked us to prevent.
        """
        account_id, reason = self._handover
        self._handover = None
        chat = self.db.get_chat(self.chat_id)
        if chat is None:
            return None
        if account_id is None and self.pool_next:
            try:
                account_id = await self.pool_next(chat)
            except Exception:
                log.exception("the pool could not find another account")
                account_id = None
        if isinstance(account_id, (Wait, Stop)):
            was = chat.get("account_id")
            settled = await self._settle(chat, account_id, reason)
            if settled is None:
                if not self._send_now:
                    await self._finish(last_preview="Stopped at the usage limit")
                return None
            chat = settled
            await self._swap_provider(chat)
            self._recap = None
            await self._set_status("running")
            # Same sign-in, same CLI session: it remembers the turn, so a
            # line saying what happened is all it needs.
            if chat.get("account_id") == was and chat.get("provider_session_id"):
                return RESUME_NOTE
            if self._handoff:
                return MOVED_NOTE
            recap = self._build_recap(HANDOVER_NOTE, handover=True)
            return f"{recap}{HANDOVER_NOTE}" if recap else HANDOVER_NOTE
        if account_id is None:
            # Every sign-in is spent. Say so where the reader is looking, and
            # do not leave messages queued for a chat that cannot run them.
            async with self.lock:
                self.queued.clear()
                self._send_now.clear()
            await self.emit("pool.exhausted", {
                "account_id": chat.get("account_id"), "window": None, "until": None,
            }, True)
            await self._finish(last_preview="Every account is out of plan")
            return None
        chat = await self._rebind(chat, account_id, reason)
        await self._swap_provider(chat)
        self._recap = None
        await self._set_status("running")
        if self._handoff:
            return MOVED_NOTE
        recap = self._build_recap(HANDOVER_NOTE, handover=True)
        return f"{recap}{HANDOVER_NOTE}" if recap else HANDOVER_NOTE

    def _save_handoff(self, note: str | None) -> None:
        self._handoff = note
        self.db.set_sessions(self.chat_id, handoff_note=note)

    def hand_off(self, note: str | None) -> None:
        """The person moved this chat to another tool: its next prompt says
        where the old one's transcript is (`handoff_note`)."""
        self._save_handoff(note)

    def archived_by_hand(self) -> None:
        """Somebody archived this chat. With a turn still running, the events
        that turn has left to send keep it archived; the next turn, a message
        typed into it or a question for the person brings it back."""
        self._archived_mid_turn = self.is_busy()

    def out_of_sight(self, hidden: bool) -> None:
        """The ticket queue hid this chat (True) or handed it to the person
        (False); see server.py, `_surface_notices`."""
        self._job = hidden

    # ── turn ───────────────────────────────────────────────────────────────
    def is_busy(self) -> bool:
        return self.running is not None and not self.running.done()

    @staticmethod
    def _said(client_id: str | None, phone: bool, sender: dict | None, via: str | None) -> dict:
        """What a person's message carries besides its words."""
        said = {**({"client_id": client_id} if client_id else {}), **(sender or {})}
        if phone:
            said["phone"] = True
        if via and not sender:
            said["via"] = via
        return said

    def _surface_note(self, text: str | None, fresh: bool = False) -> tuple[str | None, str]:
        """The surface the message this turn runs was typed on, and the line
        that tells the model so, when that is news to this provider: its first
        such message, or a move between the phone and the web panel. Nothing
        for a turn that is not the person's own words (a restart's carry-on,
        a note from another agent, a script). `fresh`: what runs it has heard
        nothing yet, whatever the provider before it was told."""
        seq = getattr(self, "_turn_seq", None)
        said = self.db.events(self.chat_id, seq - 1, 1) if seq and text else []
        via = (said[0]["data"].get("via") if said and said[0]["event"] == "message.user"
               and said[0]["data"].get("text") == text else None)
        if via not in SURFACES or (not fresh and via == getattr(self.provider, "surface_told", None)):
            return None, ""
        return via, f"[{SURFACES[via]}]\n\n"

    def _said_afresh(self, text: str | None) -> str:
        """The person's words for a retry that starts a session over, with the
        note the refused attempt's prompt opened with."""
        self._surface_pending, surface = self._surface_note(text, fresh=True)
        return f"{surface}{text}"

    async def send(self, text: str, attachments: list[dict] | None,
                   client_id: str | None = None, silent: bool = False, phone: bool = False,
                   sender: dict | None = None, via: str | None = None) -> bool:
        """Start a turn, or queue the message behind the one already running.

        Returns True when the message went to the back of the queue. Waiting for
        the agent to be free is the agent's job, not the phone's: nobody should
        have to stop a turn just to add a thought to it.

        `client_id` is the phone's own name for the message (#292). It is
        written into the `message.user` event, which is what lets a resent
        message be recognised after a restart and lets the phone match its
        waiting bubble to the one the timeline now has.

        `silent` starts the turn without writing the message into the timeline,
        so a chat a script opens (the morning coach) begins with the agent's
        answer instead of a bubble the owner never wrote. Only for an idle chat:
        a silent message cannot be queued behind a running turn.

        `phone`: sent from a phone that takes pushes, which makes the answer
        worth one (`DONE_PUSH_AFTER_S`).

        `sender`: the mark of a note from another agent's chat (`from_chat`,
        `from_name`), kept on the message; the turn it starts is not pushed.

        `via`: the surface the person wrote from, `phone` or `web` (see
        `_surface_note`); None for anything a person did not type.
        """
        said = self._said(client_id, phone, sender, via)
        text = await self._capture_secrets(text)
        async with self.lock, self._view_ownership({"attachments": attachments}) as views_locked:
            busy = self.is_busy()
            if busy and len(self.queued) >= MAX_QUEUED:
                raise Err("busy", "too many queued messages")
            if busy:
                self.last_active = time.monotonic()
                steered = (not self.queued and not self._send_now
                           and await self._steer(text, attachments or []))
                ev = await self.emit("message.user", {"text": text, "attachments": attachments or [],
                                                     **({} if steered else {"queued": True}), **said}, True,
                                     views_locked=views_locked)
                if steered:
                    return False
                self.queued.append((text, attachments or [], ev["seq"]))
                self._owned_deliveries.add(ev["seq"])
                return True
            # Old phones hide Retry as soon as message.user arrives. Validate
            # before accepting an idle send; a refusal leaves its original ID
            # and outbox bubble usable, without granting automatic recovery.
            self._stopped.clear()
            if not await self._prepare_delivery(text, attachments, None,
                                                announce=None if silent else said, views_locked=views_locked):
                return False
            self._unsaid = text if silent else None
            self.running = asyncio.create_task(self._run(text, attachments))
        return False

    async def _steer(self, text: str, attachments: list[dict]) -> bool | str:
        if not self.is_busy() or self._stopped.is_set() or self.provider is None or self.dirty:
            return False
        try:
            steered = await self.provider.steer(text, attachments)
        except Exception as exc:
            log.warning("steer failed: %s", exc)
            return False
        if isinstance(steered, str):
            # The whole turn completes together. Bind its unfinished
            # messages to this accepted request, including a background
            # continuation whose local turn ID never reached the holder.
            self.db.delivery_turn(self.chat_id, self._turn_id, steered)
            self._turn_id = steered
        return steered

    async def _steer_delivery(self, seq: int, text: str, files: list[dict]) -> bool:
        if not await self._steer(text, files):
            return False
        if self._turn_id is None:
            self._turn_id = new_id()
        await self._broadcast_delivery(self.db.delivery_state(seq, "running", self._turn_id))
        self._owned_deliveries.add(seq)
        return True

    async def send_now(self, seq: int) -> dict:
        """Deliver one queued message now: steer it into the running turn when
        the provider can, or stop the current turn and run it next while keeping
        the rest of the queue in order behind it."""
        provider = None
        async with self.lock:
            idx = next((i for i, (_, _, s) in enumerate(self.queued) if s == seq), None)
            if idx is None or self._interrupting:
                raise Err("not_queued", "that message is not in the queue")
            text, attachments, _ = self.queued.pop(idx)
            self.last_active = time.monotonic()
            if await self._steer_delivery(seq, text, attachments or []):
                return {"ok": True, "steered": True}
            self._send_now.append((text, attachments, seq))
            self._owned_deliveries.add(seq)
            self._stopped.set()
            self._handover = None
            provider = self.provider
        await self._stop_turn(provider)
        return {"ok": True, "steered": False}

    async def _prepare_delivery(self, text: str, attachments: list[dict] | None,
                                seq: int | None, announce: dict | None = None, *,
                                views_locked: bool = False) -> bool:
        try:
            await self._prepare(text, attachments)
            chat = self.db.get_chat(self.chat_id)
            if chat is None:
                raise Err("no_chat", "no such chat")
            recap = self._recap
            if self._recap_pending:
                recap = (None if chat.get("provider_session_id") else
                         self._build_recap(text, incoming_logged=announce is None))
        except Exception as exc:
            # Preparation has not handed this request to a provider. Neither
            # a permanent rejection nor a transient failure grants permission
            # to run it later under an unrelated message.
            if seq is not None:
                await self._broadcast_delivery(self.db.delivery_state(seq, "failed"))
                self._owned_deliveries.discard(seq)
            if seq is None and isinstance(exc, Err) and exc.code == "busy":
                # A sign-in being replaced lasts seconds, and nothing of this
                # message was written down: a resend under the same id runs.
                raise
            event = self.db.append_event(self.chat_id, "turn.error", {
                "message": f"This message could not start. Send it again to retry: {exc}"})
            try:
                if not self.is_busy():
                    await self._set_status("idle", last_preview=f"Error: {exc}"[:200])
                await self.broadcast(event)
            except Exception:
                log.exception("could not announce a preparation failure")
            raise Err("delivery_failed", f"This message could not start. Send it again to retry: {exc}") from exc
        # Publication admits this work. Its broadcast and list metadata cannot
        # revoke acceptance or hide a legacy phone's only retry behind a bubble.
        if announce is not None:
            ev = await self.emit("message.user", {"text": text, "attachments": attachments or [],
                                                 **announce}, True, require_broadcast=False,
                                 views_locked=views_locked)
            seq = ev["seq"]
        # A failed publication must not install a recap for an unaccepted
        # prompt. Recompute it on retry, even with an adapter already built.
        self._recap = recap
        self._recap_pending = False
        try:
            if text == getattr(self.db, "CARRY_ON", None):
                await self._set_status("running")
            else:
                if is_untitled(chat["title"]) or self._named_for_agent(chat):
                    self.db.update_chat(self.chat_id, title=with_project(
                        secrets.shown(text).strip().split("\n")[0], self.policy.project_for(chat["cwd"])))
                await self._set_status("running", last_preview=plain(secrets.shown(text))[:200])
                if not (chat.get("task") or "").strip():
                    self._recap_now()
        except Exception:
            log.exception("could not update metadata for an admitted message")
        started = await self._start_delivery(seq)
        if not started:
            await self._finish(last_preview="Stopped")
        return started

    async def _broadcast_delivery(self, event: dict | None) -> None:
        if event is not None:
            try:
                await self.broadcast(event)
            except Exception:
                log.exception("could not broadcast delivery state; reconnect will replay it")

    async def _close_stopped_deliveries(self) -> None:
        event = self.db.cancel_deliveries(self.chat_id, ("running",))
        if event is not None:
            for row in event["data"].get("deliveries", ()):
                self._owned_deliveries.discard(row["seq"])
            await self._broadcast_delivery(event)

    async def _start_delivery(self, seq: int | None) -> bool:
        if self._stopped.is_set():
            return False
        self._turn_id = new_id()
        self._turn_seq = seq
        if seq is not None:
            event = self.db.delivery_state(seq, "running", self._turn_id)
            if event is None:
                return False
            await self._broadcast_delivery(event)
            self._owned_deliveries.add(seq)
        return True

    async def hold(self, text: str, attachments: list[dict] | None,
                   client_id: str | None = None, phone: bool = False,
                   sender: dict | None = None, via: str | None = None) -> tuple[str, list[dict]]:
        """Accept durably during a restart without opening a provider turn."""
        ev = await self.defer(text, attachments, client_id, phone, sender, via, restart=True)
        return ev["data"]["text"], ev["data"]["attachments"]

    async def defer(self, text: str, attachments: list[dict] | None, client_id: str | None,
                    phone: bool, sender: dict | None, via: str | None, *, restart: bool = False) -> dict:
        """Publish the receipt before the computer is ready to run the message."""
        said = self._said(client_id, phone, sender, via)
        text = await self._capture_secrets(text)
        ev = await self.emit("message.user", {"text": text, "attachments": attachments or [],
                                              "queued": True, "held": restart, **said}, True,
                             require_broadcast=False)
        if ev is None:
            raise Err("no_chat", "no such chat")
        return ev

    async def release(self, text: str, attachments: list[dict] | None, seq: int | None, *,
                      steer: bool = False) -> bool:
        """Hand a durable delivery to this session once, without another bubble."""
        async with self.lock:
            rows = self.db.deliveries(self.chat_id, ("held", "pending", "running"))
            if seq is not None and (seq in self._owned_deliveries or not any(m["seq"] == seq for m in rows)):
                return False
            if self.is_busy():
                if (steer and seq is not None and not self.queued and not self._send_now
                        and await self._steer_delivery(seq, text, attachments or [])):
                    return True
                # The queue itself is durable until its own turn finishes.
                if seq is not None:
                    await self._broadcast_delivery(self.db.delivery_state(seq, "pending"))
                    self._owned_deliveries.add(seq)
                self.queued.append((text, attachments or [], seq))
                return True
            self._stopped.clear()
            if not await self._prepare_delivery(text, attachments, seq):
                return False
            self.running = asyncio.create_task(self._run(text, attachments))
            return True

    async def _capture_secrets(self, text: str) -> str:
        if not secrets.find(text):
            return text
        # `security` is a subprocess; it does not get to hold up the loop.
        got = await asyncio.to_thread(secrets.capture, text, self.keychain)
        log.info("chat %s: %d key(s) moved to the keychain%s", self.chat_id, len(got.hits),
                 f", {len(got.failed)} refused" if got.failed else "")
        return got.text

    async def resume(self, msgs: list[tuple[str, list[dict], int | None]]) -> int:
        """Restore deliveries even if a newer request already opened a turn."""
        adopted = 0
        for text, attachments, seq in msgs:
            adopted += await self.release(text, attachments, seq)
        return adopted

    async def _prepare(self, text: str, attachments: list[dict] | None) -> dict:
        """Validate the account and build its adapter before accepting new work.

        No turn, title, preview or recap is published here. A crash or refusal
        before message.user commits must leave nothing for recovery to run.
        """
        self.last_active = time.monotonic()
        chat = self.db.get_chat(self.chat_id)
        if chat is None:
            raise Err("no_chat", "no such chat")
        self._pending_wait = None
        chat = await self._pool_before_turn(chat)
        try:
            if self.dirty:
                await self._rebuild()
            if self.resolve_account:
                # A credential replacement fences already-built idle providers too.
                self.resolve_account(chat)
            if self.provider is None:
                self.provider = self._build_provider(chat)
                self._recap_pending = True
        except BaseException:
            # The pool's plan belongs to this refused turn; left behind, a
            # replacement fence's hour-long wait would hold the next message.
            self._pending_wait = None
            raise
        return chat

    def _recap_now(self) -> None:
        """Write down again what this chat is for and what has been done in it.

        Off the turn's own path, like the name. A turn that ends while the
        last one is still being summed up is summed up after it, once.
        """
        if self.cfg.demo or self.naming_env is None:
            return
        if self._recapping and not self._recapping.done():
            self._recap_again = True
            return
        self._recapping = asyncio.create_task(self._sum_up())

    async def _sum_up(self) -> None:
        try:
            while True:
                self._recap_again = False
                async with _summaries:
                    chat = self.db.get_chat(self.chat_id)
                    env = self.naming_env(chat) if chat else None
                    if env is None:
                        return
                    events = self.db.brief_spoken(self.chat_id, recap._FIRST, recap._LAST, recap._REPLIES)
                    for e in events:
                        e["data"]["text"] = secrets.shown(e["data"].get("text") or "")
                    had = recap.Recap(chat.get("task") or "", recap.lines(chat.get("done")))
                    got = await recap.ask(recap.brief(events, had), env,
                                          provider=chat["provider"], model=chat["model"])
                    if got and got != had and self.db.get_chat(self.chat_id) is not None:
                        chat = self.db.recap_chat(self.chat_id, got.task, got.done)
                        await self.broadcast({"seq": None, "chat_id": self.chat_id, "event": "chat.updated",
                                              "data": chat, "ts": time.time()})
                if not self._recap_again:
                    return
        except Exception:
            log.exception("recap of chat %s failed", self.chat_id)

    def _review_if_due(self) -> None:
        """Hermes's review of this chat, when Hermes's counters say it is due
        (`hermes.review`). Off the turn's own path, one at a time. The review
        is written down even when it did nothing or failed: Hermes's counters
        start again from a review either way, and a failing one is not paid
        for again on every turn."""
        brain = getattr(self.provider, "brain", None)
        # Not for a routine's chat, as Hermes does not review a cron run.
        if (brain is None or not brain.review or self.cfg.demo or self._job
                or (self._reviewing and not self._reviewing.done())):
            return
        scopes = hermes.due(brain.review,
                            self.db.tail_events(self.chat_id, hermes.SAID, hermes.COUNT_BACK),
                            self.db.tail_events(self.chat_id, hermes.STEPS, hermes.COUNT_BACK),
                            {scope: self.db.last_tool_use(self.chat_id, hermes.written_by(scope))
                             for scope in hermes.WRITES})
        if scopes:
            notes = self._shared_notes() if "memory" in scopes else None
            self._reviewing = asyncio.create_task(self._review(self.provider, brain, scopes, notes))

    def _shared_notes(self) -> dict | None:
        """Where this chat's memory review may leave a note for everybody on
        the product it is filed under (`hermes.shared_notes`): only on a
        shared Mac whose daemon names the inbox (`memory_inbox`), and only for
        one of the company's products. A person's daemon is known by its
        board (`board_home`) or, without one, by its user being one of the
        people: a config that lost its board never makes a person's own
        products the company's."""
        inbox = self.cfg.memory_inbox
        if not inbox:
            return None
        chat = self.db.get_chat(self.chat_id)
        pid = (chat or {}).get("project_id")
        product = self.db.divan.get_project(pid) if pid else None
        person = bool(self.cfg.board_home) or hermes.among_people(self.cfg.board_group)
        return hermes.shared_notes(inbox, person, product)

    def _note_skills(self) -> None:
        """Ask Hermes, off the turn's path, whether the chat's skills changed
        since its prompt was built (`hermes.skills_note`); what it says goes
        with the next message. Asked again after a review, which may have
        written one; one asking at a time, and one more if asked meanwhile."""
        brain = getattr(self.provider, "brain", None)
        # Another agent's memory, kept by Hermes's, comes with no skills.
        if brain is None or self.cfg.demo or getattr(brain, "agent", None):
            return
        if self._noting and not self._noting.done():
            self._note_again = True
            return
        self._noting = asyncio.create_task(self._skills_note(self.provider, brain))

    async def _skills_note(self, provider, brain) -> None:
        try:
            while True:
                self._note_again = False
                told = provider.skills_told
                note = await asyncio.to_thread(hermes.skills_note, brain, told, provider.cfg.cwd)
                # Not for a provider that has since started again, and not
                # against a note the chat has since been given: asked again.
                if provider.brain is not brain:
                    return
                if provider.skills_told is told:
                    provider.skills_note = note
                    if not self._note_again:
                        return
        except Exception:
            log.exception("skills note of chat %s failed", self.chat_id)

    async def _review(self, provider, brain, scopes: set[str], notes: dict | None = None) -> None:
        try:
            if self.naming_env is not None and self.naming_env({
                    "provider": provider.name, "account_id": provider.cfg.account_id}) is None:
                return
            actions = await hermes.review(provider, brain, scopes, notes)
            # Not through `emit`: a note about the chat is not something
            # happening in it, and does not bring an archived chat back.
            if self.db.get_chat(self.chat_id) is not None:
                await self.broadcast(self.db.append_event(
                    self.chat_id, hermes.REVIEW_EVENT, {"scopes": sorted(scopes), "actions": actions}))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("hermes review of chat %s failed", self.chat_id)
        if self.provider is provider:
            self._note_skills()

    def _named_for_agent(self, chat: dict) -> bool:
        """A chat still called what its agent is called, before a word is said
        in it. A client that opens a chat with an agent titles it after the
        agent, which names every chat with that agent the same thing."""
        agent = (chat.get("agent_id") or "").strip().casefold()
        if not agent or chat.get("title_by") == "user" or chat.get("named_at"):
            return False
        bare = (chat["title"] or "").split(TITLE_SEP)[-1].strip().casefold()
        return bare == agent and not self.db.tail_events(self.chat_id, ("message.assistant",), 1)

    def _rename_if_due(self) -> None:
        """Look at the chat's name again if it has grown past a checkpoint.

        Off the turn's own path: the answer is already on the screen, and a
        name arriving three seconds later is still on time.
        """
        chat = self.db.get_chat(self.chat_id)
        if (chat is None or self.cfg.demo or self.naming_env is None
                or chat.get("title_by") == "user"
                or (self._renaming and not self._renaming.done())):
            return
        said = self.db.said_count(self.chat_id)
        if not naming.due(said, int(chat.get("named_at") or 0)):
            return
        self._renaming = asyncio.create_task(self._rename(chat, said))

    async def _rename(self, chat: dict, said: int) -> None:
        try:
            async with _summaries:
                # The account/tool may have changed while this job waited.
                chat = self.db.get_chat(self.chat_id)
                if chat is None or chat.get("title_by") == "user":
                    return
                env = self.naming_env(chat)
                if env is None:
                    return
                project = self.policy.project_for(chat["cwd"])
                head = f"{project}{TITLE_SEP}" if project else ""
                current = chat["title"][len(head):] if head and chat["title"].startswith(head) else chat["title"]
                events = self.db.brief_spoken(self.chat_id, naming._FIRST, naming._LAST, 1)
                for e in events:
                    e["data"]["text"] = secrets.shown(e["data"].get("text") or "")
                title = await naming.ask(naming.brief(events, current, project), env,
                                         provider=chat["provider"], model=chat["model"])
                now = self.db.get_chat(self.chat_id)
                if now is None or now.get("title_by") == "user":
                    return          # deleted, or renamed by hand while the model was thinking
                fields: dict = {"named_at": said}
                if title and title != current:
                    fields["title"] = with_project(title, project)
                chat = self.db.update_chat(self.chat_id, **fields)
                if "title" in fields:
                    await self.broadcast({"seq": None, "chat_id": self.chat_id, "event": "chat.updated",
                                          "data": chat, "ts": time.time()})
        except Exception:
            log.exception("naming chat %s failed", self.chat_id)

    async def _on_idle_output(self) -> None:
        """The model spoke with nothing asked of it — open a turn for it.

        A background agent finishing hands the model a notification, and it
        answers. Nobody asked, so there was no turn, and what it said waited in
        the reader's queue until the next message came along and dragged it out
        under itself. That is the one-turn lag the phone kept showing: the
        answer to the last question, arriving on the next one.
        """
        async with self.lock:
            if self.is_busy():
                return          # the turn in flight reads it; see _run below
            if self.dirty:
                await self._rebuild()
                return
            if self.db.get_chat(self.chat_id) is None or self.provider is None:
                return          # no provider: a settings change just closed the CLI
            if self._stopped.is_set():
                return
            self._turn_id = new_id()
            self.last_active = time.monotonic()
            await self._set_status("running")
            self.running = asyncio.create_task(self._run(None, None, continuation=True))

    async def _run(self, text: str | None, attachments: list[dict] | None,
                   continuation: bool = False) -> None:
        """Run the turn, then keep running whatever was queued behind it."""
        try:
            await self._run_all(text, attachments, continuation)
        finally:
            if self._stopped.is_set():
                self.db.cancel_deliveries(self.chat_id, ("running",))
            self._retry_handover = False
            self._unsaid = None
            self._owned_deliveries.clear()
            self._send_now.clear()
            self.queued.clear()

    async def _run_all(self, text: str | None, attachments: list[dict] | None,
                       continuation: bool = False) -> None:
        self._limit_moves = 0
        while True:
            aborted = False
            if self._pending_wait is not None:
                # Each preparation, including a queued message, can block the
                # account. Settle here in the turn task, outside the send lock.
                plan, self._pending_wait = self._pending_wait, None
                chat = self.db.get_chat(self.chat_id) or {}
                settled = await self._settle(chat, plan, "limit")
                if settled is None:
                    if self._stopped.is_set():
                        await self._close_stopped_deliveries()
                    if not self._send_now:
                        await self._finish(
                            last_preview="Stopped" if self._stopped.is_set() else "Stopped at the usage limit"
                        )
                    aborted = True
                elif not self._stopped.is_set():
                    if self.dirty:
                        await self._swap_provider(settled)
                        if not self._stopped.is_set():
                            self._recap = (None if settled.get("provider_session_id")
                                           else self._build_recap(text or ""))
                    if not self._stopped.is_set():
                        if text == getattr(self.db, "CARRY_ON", None):
                            await self._set_status("running")
                        else:
                            await self._set_status("running", last_preview=plain(secrets.shown(text or ""))[:200])
            if not aborted:
                await self._turn(text, attachments, continuation)
                continuation = False
                if self._stopped.is_set():
                    self._handover = None
                    await self._close_stopped_deliveries()
                    await self._finish(last_preview="Stopped")
                if self._handover is not None:
                    # The turn was stopped, not finished. Same chat, same model,
                    # same effort — another sign-in.
                    retry, self._retry_handover = self._retry_handover, False
                    original = text
                    try:
                        text = await self._apply_handover()
                    except Exception as exc:
                        log.exception("handover failed")
                        self._handover = None
                        await self.emit("turn.error",
                                        {"message": f"could not move to another account: {exc}"}, True)
                        await self._finish(last_preview="Error: could not change account")
                        aborted = True
                    if not aborted:
                        if text is None:
                            if self._stopped.is_set():
                                await self._close_stopped_deliveries()
                                await self._finish(last_preview="Stopped")
                            aborted = True
                        else:
                            if retry and original is not None:
                                # The refusal did not submit this message. An existing
                                # resume id remembers earlier turns, not these words or
                                # attachments. Replay them after the wait or account move.
                                text = original
                                chat = self.db.get_chat(self.chat_id) or {}
                                self._recap = (None if chat.get("provider_session_id")
                                               else self._build_recap(text))
                                continue
                            if self._unsaid and text != RESUME_NOTE:
                                text += ("\n\nWhat that turn was asked, which the transcript does not show:\n\n"
                                         + self._unsaid)
                            attachments = None
                            continue
            while True:
                async with self.lock:
                    if self._interrupting:
                        self._send_now.clear()
                        self.queued.clear()
                        if self.dirty:
                            await self._rebuild()
                        await self._finish(last_preview="Stopped")
                        return
                    if not self._send_now and not self.queued:
                        if self.dirty:
                            await self._rebuild()
                            return
                        # Nothing was asked, but the model may have carried on by
                        # itself while this turn ran — a background agent that
                        # finished halfway through it. That belongs to this chat
                        # now, not to whatever gets typed next.
                        if (not aborted and not self._stopped.is_set()
                                and self.provider is not None and self.provider.has_pending()):
                            text, attachments, continuation = None, None, True
                            self._turn_id = new_id()
                            self._unsaid = None
                            break
                        return
                    from_send_now = bool(self._send_now)
                    text, attachments, seq = (self._send_now if from_send_now else self.queued).pop(0)
                    self._stopped.clear()
                    self._unsaid = None
                # A queued message was already announced when it arrived; it only
                # needs the provider and the status that a fresh send would set up.
                try:
                    if not await self._prepare_delivery(text, attachments, seq):
                        async with self.lock:
                            if not from_send_now and not self._interrupting and self._send_now and seq is not None:
                                self.queued.insert(0, (text, attachments, seq))
                        continue
                except Exception as exc:
                    log.exception("queued turn could not start")
                    await self._finish(last_preview=f"Error: {exc}"[:200])
                    continue
                break

    async def _run_provider(self, prompt: str, attachments: list[dict] | None):
        if self._stopped.is_set():
            from .providers.base import TurnResult
            return TurnResult(None, None, None, None, None, stop_reason="interrupted")
        # A retry is a different handoff: a previous refusal's completion must
        # never acknowledge a new request that has not reached the CLI yet.
        turn_id = str(uuid.uuid4())
        self.db.delivery_turn(self.chat_id, self._turn_id, turn_id)
        self._turn_id = turn_id
        provider = self.provider
        provider.delivery_id = turn_id
        provider.submitted_delivery_id = None
        provider.stop_event = self._stopped
        note = getattr(provider, "skills_note", None)
        surface, self._surface_pending = getattr(self, "_surface_pending", None), None
        self._took_last = False
        try:
            res = await provider.run(prompt, attachments)
            # A refused attempt's session is not kept (`_past_auth_failure`,
            # `_past_limit_blip`), so what it was given is not in the chat's.
            self._took_last = (provider.submitted_delivery_id == turn_id and not (
                res.is_error and (getattr(res, "auth_failed", False)
                                  or LIMIT_BLIP_RE.search(res.error or ""))))
            self._delivered = self._delivered or self._took_last
            return res
        finally:
            if (surface and f"[{SURFACES[surface]}]" in prompt
                    and provider.submitted_delivery_id == turn_id):
                provider.surface_told = surface
            if (note and prompt.endswith("\n\n" + note)
                    and provider.submitted_delivery_id == turn_id):
                # The send owns this acknowledgement, even when waiting for
                # its reply was stopped. Preserve a newer note for next time.
                provider.skills_told = note
                if provider.skills_note == note:
                    provider.skills_note = None

    async def _turn(self, text: str | None, attachments: list[dict] | None,
                    continuation: bool = False) -> None:
        if self._stopped.is_set():
            return
        assert self.provider is not None
        owner = self._provider_owner
        had_session = bool((self.db.get_chat(self.chat_id) or {}).get("provider_session_id"))
        self._turn_has_output = self._delivered = False
        self.turn_started = time.time()
        await self.emit("turn.started", {}, False)
        if self._stopped.is_set():
            if not continuation and not had_session:
                self._recap_pending = True
            return
        prompt = note = handoff = None
        if not continuation:
            # What the agent's routines delivered here since its last turn, so
            # the person's answer to a report reaches an agent that has read it.
            lead = residents.notes_block(residents.pop_notes(self.db, self.chat_id))
            handoff = self._handoff
            self._surface_pending, surface = self._surface_note(text)
            prompt, self._recap = f"{handoff or self._recap or ''}{lead}{surface}{text}", None
            note = getattr(self.provider, "skills_note", None)
            if note:
                # Behind the message, as Hermes delivers it: the system prompt
                # the chat started with stays as it was, and cached.
                prompt = f"{prompt}\n\n{note}"
        try:
            res = (await self.provider.run_continuation() if continuation
                   else await self._run_provider(prompt, attachments))
        except Exception as exc:
            if not continuation and not self._delivered and not self._turn_has_output and not had_session:
                self._recap_pending = True
            if self._handover is not None:
                # The interrupt the pool asked for, arriving as a crash. _run
                # is about to reopen this turn on the next sign-in.
                self.turn_started = None
                return
            log.exception("turn crashed")
            await self.emit("turn.error", {"message": str(exc)}, True)
            await self._finish(last_preview=f"Error: {exc}"[:200])
            return
        completed_clean = (
            not res.is_error
            and res.stop_reason != "interrupted"
            and not self._stopped.is_set()
        )
        if handoff and (self._took_last or completed_clean) and self._handoff == handoff:
            self._save_handoff(None)
        # The CLI was killed under the turn — a stray pkill, not anything the
        # turn did. Its session is on disk, so the turn is picked up again in a
        # new process instead of ending as an error the person has to answer.
        revived = 0
        while (res.killed and revived < REVIVE_MAX and self._handover is None
               and not self._stopped.is_set()):
            revived += 1
            log.warning("chat %s: the CLI was killed mid-turn; picking the turn up again (%d/%d)",
                        self.chat_id, revived, REVIVE_MAX)
            if res.session_id and owner:
                self._remember_session(owner, res.session_id)
            try:
                chat = self.db.get_chat(self.chat_id) or {}
                replay = not continuation and not self._turn_has_output
                if await self._retry_needs_handover(chat):
                    self._retry_handover = replay
                    break
                # The pool check can yield while credentials or settings change.
                # Only the current identity may resume the killed CLI's session.
                chat = self.db.get_chat(self.chat_id) or chat
                rebuild = self.dirty or owner != self._provider_owner or owner != self._session_owner(chat)
                resumable = chat.get("provider_session_id") if rebuild else res.session_id
                again = REVIVE_PROMPT if resumable or not replay else prompt
                files = None if resumable or not replay else attachments
                if not resumable and (rebuild or not replay):
                    again = self._said_afresh(text) if replay else REVIVE_PROMPT
                    recap = self._build_recap((text or "") if replay else "", handover=not replay)
                    again = f"{recap or ''}{again}"
                if rebuild:
                    await self._swap_provider(chat)
                    owner = self._provider_owner
                    self._recap = None
                res = await self._run_provider(again, files)
            except Exception as exc:
                log.exception("turn crashed while being picked up again")
                await self.emit("turn.error", {"message": str(exc)}, True)
                await self._finish(last_preview=f"Error: {exc}"[:200])
                return
        res, owner = await self._past_auth_failure(res, owner, text, prompt, attachments)
        res, owner = await self._past_limit_blip(res, owner, prompt, attachments, text=text)
        res, owner = await self._past_network_loss(res, owner, text, prompt, attachments)
        self.last_active = time.monotonic()
        completed_clean = (
            not res.is_error
            and res.stop_reason != "interrupted"
            and not self._stopped.is_set()
        )
        accepted = (
            self._delivered
            or self._turn_has_output
            or completed_clean
            or had_session
            or continuation
        )
        if not accepted:
            self._recap_pending = True
            if res.session_id:
                self.dirty = True
        chat = self.db.get_chat(self.chat_id) or {}
        if (not self._stopped.is_set() and self._handover is None and res.is_error and LIMIT_BLIP_RE.search(res.error or "")
                and self.pool_next and not chat.get("pool_pinned")
                and (self.pool_on is None or self.pool_on(chat))
                and self._limit_moves < LIMIT_MOVES_MAX):
            self._limit_moves += 1
            log.warning("chat %s: account=%s refused the turn for its plan limit; handing it to the pool (%d/%d)",
                        self.chat_id, chat.get("account_id"), self._limit_moves, LIMIT_MOVES_MAX)
            if res.session_id and owner and accepted:
                self._remember_session(owner, res.session_id)
            self._handover = (None, "limit")
            # A refusal before any work needs the original words and files;
            # after output, resume instead of asking for the same actions again.
            self._retry_handover = not continuation and not self._turn_has_output
        if self._handover is not None:
            # Stopped mid-sentence on purpose. Nothing goes idle, nothing is
            # reported as done, and no notification is sent for work that is
            # about to carry on somewhere else. What it spent before it was
            # stopped still counts.
            if res.session_id and owner and accepted:
                self._remember_session(owner, res.session_id)
            self.turn_started = None
            if res.cost_usd:
                self.db.update_chat(self.chat_id, total_cost_usd=
                                    float(chat.get("total_cost_usd") or 0) + res.cost_usd)
            return
        fields: dict = {}
        if res.session_id and owner and accepted:
            # The user may have changed account while this turn was running.
            # Save under the provider's original owner before yielding again.
            self._remember_session(owner, res.session_id)
        if res.cost_usd:
            fields["total_cost_usd"] = float(chat.get("total_cost_usd") or 0) + res.cost_usd
        if res.is_error:
            # A failed turn can still have spent: its running total is the next
            # process's baseline as much as a finished turn's is.
            cost = ({"cost_usd": res.cost_usd, "cost_total_usd": res.cost_total_usd,
                     "session_id": res.session_id}
                    if res.cost_total_usd is not None else {})
            await self.emit("turn.error", {"message": res.error or "error", **cost}, True)
            fields["last_preview"] = f"Error: {res.error}"[:200]
        else:
            await self.emit("turn.done", {
                "cost_usd": res.cost_usd, "cost_total_usd": res.cost_total_usd,
                "session_id": res.session_id, "usage": res.usage,
                "duration_ms": res.duration_ms, "num_turns": res.num_turns,
                "stop_reason": res.stop_reason,
            }, True)
            last = self.db.events(self.chat_id, since_seq=max(0, self.db.last_seq(self.chat_id) - 20))
            texts = [e["data"]["text"] for e in last if e["event"] == "message.assistant"]
            if texts:
                fields["last_preview"] = plain(texts[-1])[:200]
        await self._finish(**fields)
        if not res.is_error:
            self._rename_if_due()
            self._recap_now()
            if res.stop_reason != "interrupted":
                self._review_if_due()
            self._note_skills()

    async def _past_auth_failure(self, res, owner, text, prompt, attachments):
        """Get a turn the tool refused to authenticate through, if it can be.

        First on a fresh process on the same sign-in, AUTH_RETRY_MAX times:
        nearly always the refusal was a lost race to renew the refresh token,
        and a new process reads the token the winner wrote. The session id the
        refused attempt made is not kept, so the retry resumes from where the
        chat was before it. If the sign-in still refuses, it is held as signed
        out (`accounts.auth_broken`) and the turn moves to the next sign-in
        that works, with the transcript, the way a plan limit moves it. Returns
        the last result and the provider's owner, which a move changes.
        """
        tries = 0
        moved: set[str] = set()
        while (res.is_error and getattr(res, "auth_failed", False) and self._handover is None
               and not self._stopped.is_set()):
            chat = self.db.get_chat(self.chat_id)
            if chat is None:
                break
            if self._turn_has_output and res.session_id and owner:
                self._remember_session(owner, res.session_id)
            replay = prompt is not None and not self._turn_has_output
            handoff: str | None = None
            if tries < AUTH_RETRY_MAX:
                tries += 1
                log.warning("chat %s: account=%s failed to authenticate; trying again on a new process (%d/%d)",
                            self.chat_id, chat.get("account_id"), tries, AUTH_RETRY_MAX)
                if not await self._retry_delay(AUTH_RETRY_DELAY_S * tries):
                    break
                chat = self.db.get_chat(self.chat_id) or chat
                switched = owner != self._provider_owner or owner != self._session_owner(chat)
                handoff = self._handoff
                if not switched and chat.get("provider_session_id") and not replay:
                    again, files = REVIVE_PROMPT, None
                elif switched and chat.get("provider_session_id"):
                    body = self._said_afresh(text) if replay else REVIVE_PROMPT
                    again = f"{handoff or ''}{body}"
                    files = attachments if replay else None
                elif switched or not replay:
                    recap = handoff or self._build_recap((text or "") if replay else "", handover=not replay)
                    body = self._said_afresh(text) if replay else REVIVE_PROMPT
                    again = f"{recap or ''}{body}"
                    files = attachments if replay else None
                else:
                    again, files = prompt, attachments
            else:
                nxt = None
                if self.live_account:
                    try:
                        nxt = await self.live_account(chat, True)
                    except Exception:
                        log.exception("could not find another sign-in")
                aid = nxt["account_id"] if isinstance(nxt, dict) else nxt
                if not aid or aid == chat.get("account_id") or aid in moved:
                    break
                moved.add(aid)
                tries = AUTH_RETRY_MAX     # a new sign-in is not retried on its own
                log.warning("chat %s: account=%s cannot authenticate; moving to account=%s",
                            self.chat_id, chat.get("account_id"), aid)
                chat = await self._rebind(chat, nxt, "auth")
                # A move to another tool brings the old one's transcript note,
                # which this path sends itself (only `_turn` reads `_handoff`).
                handoff = self._handoff
                recap = handoff or self._build_recap((text or "") if replay else "", handover=not replay)
                body = self._said_afresh(text) if replay else REVIVE_PROMPT
                again = f"{recap}{body}" if recap else body
                files = attachments if replay else None
            if await self._retry_needs_handover(chat):
                self._retry_handover = replay
                break
            await self._swap_provider(chat)
            if self._stopped.is_set():
                break
            owner = self._provider_owner
            self._recap = None
            try:
                res = await self._run_provider(again, files)
            except Exception as exc:
                log.exception("turn crashed while retrying after an authentication failure")
                from .providers.base import TurnResult
                # A process that dies on start right after a refusal is the same
                # refusal seen from outside (30 Nov 2026: "payment past due", then
                # exit 1 on the fresh process): keep counting it as one, so the
                # loop still reaches the next sign-in instead of ending the turn.
                res = TurnResult(None, None, None, None, None, True, str(exc), auth_failed=True)
            if (
                handoff
                and (self._took_last or (not res.is_error and res.stop_reason != "interrupted" and not self._stopped.is_set()))
                and self._handoff == handoff
            ):
                self._save_handoff(None)
        return res, owner

    async def _retry_delay(self, seconds: float) -> bool:
        if self._stopped.is_set():
            return False
        try:
            await asyncio.wait_for(self._stopped.wait(), seconds)
            return False
        except asyncio.TimeoutError:
            return not self._stopped.is_set()

    def _windows_allow(self, account_id: str | None) -> bool:
        """Every window on record for this sign-in reads allowed and below full."""
        rows = (self.db.load_limits().get(account_id or "") or {}).values()
        return all(r.get("status") not in ("rejected",) and float(r.get("utilization") or 0) < 1.0
                   for r in rows)

    async def _past_limit_blip(self, res, owner, prompt, attachments, text=None):
        """One quiet retry for a limit refusal the account's windows do not back (A91)."""
        if (self._stopped.is_set() or not (res.is_error and LIMIT_BLIP_RE.search(res.error or ""))
                or self._handover is not None):
            return res, owner
        chat = self.db.get_chat(self.chat_id)
        if self._turn_has_output or chat is None or not self._windows_allow(chat.get("account_id")):
            return res, owner
        log.warning("chat %s: account=%s refused the turn with a limit its windows do not show; "
                    "trying once more in %gs", self.chat_id, chat.get("account_id"), LIMIT_BLIP_DELAY_S)
        if not await self._retry_delay(LIMIT_BLIP_DELAY_S):
            return res, owner
        if self._handover is not None:
            return res, owner
        # Read again: a settings change made during the wait must not be lost.
        chat = self.db.get_chat(self.chat_id) or chat
        switched = owner != self._provider_owner or owner != self._session_owner(chat)
        handoff = self._handoff
        raw_text = prompt if text is None else text
        again = prompt if prompt is not None else REVIVE_PROMPT
        if switched and not chat.get("provider_session_id"):
            recap = handoff or self._build_recap(raw_text or "", handover=raw_text is None)
            body = self._said_afresh(raw_text) if raw_text is not None else REVIVE_PROMPT
            again = f"{recap or ''}{body}"
        elif switched and handoff:
            body = self._said_afresh(raw_text) if raw_text is not None else REVIVE_PROMPT
            again = f"{handoff}{body}"
        if await self._retry_needs_handover(chat):
            return res, owner
        await self._swap_provider(chat)
        if self._stopped.is_set():
            return res, owner
        owner = self._provider_owner
        self._recap = None
        try:
            res = await self._run_provider(again, attachments)
        except Exception as exc:
            log.exception("turn crashed while retrying after a limit refusal")
            from .providers.base import TurnResult
            res = TurnResult(None, None, None, None, None, True, str(exc))
        if (
            handoff
            and (self._took_last or (not res.is_error and res.stop_reason != "interrupted" and not self._stopped.is_set()))
            and self._handoff == handoff
        ):
            self._save_handoff(None)
        return res, owner

    async def _past_network_loss(self, res, owner, text, prompt, attachments):
        """Wait out a lost internet connection, then pick the turn up where it stopped.

        The tool gives up on an unreachable API after its own few minutes of
        retries; the session it worked in is still on disk. So the turn stays
        running until the API host takes a connection again, however long that
        is (Stop ends the wait), and goes on in a fresh process: resumed when
        the session has the message, the message sent again when it never got
        there, and asked again with a recap when there is no session at all.
        """
        from .providers.base import TurnResult
        tries = auth_tries = 0
        while self._handover is None and not self._stopped.is_set():
            if res.is_error and NET_LOST_RE.search(res.error or "") and tries < NET_RETRY_MAX:
                tries += 1
                if await _online():
                    # Already back: a blip, tried again after a moment.
                    if not await self._retry_delay(NET_BLIP_DELAY_S):
                        break
                else:
                    log.warning("chat %s: the turn lost the network; waiting for it to come back", self.chat_id)
                    while not await _online():
                        if not await self._retry_delay(NET_POLL_S):
                            break
                    if self._stopped.is_set():
                        break
                    log.warning("chat %s: the network is back; picking the turn up again", self.chat_id)
            elif tries and res.is_error and res.auth_failed and auth_tries < AUTH_RETRY_MAX:
                # Every chat on a sign-in wakes when the network does, and all of
                # them renew its token at once; a fresh process reads the winner's.
                auth_tries += 1
                if not await self._retry_delay(AUTH_RETRY_DELAY_S * auth_tries):
                    break
            else:
                break
            if res.session_id and owner and (self._took_last or prompt is None):
                self._remember_session(owner, res.session_id)
            replay = prompt is not None and not self._turn_has_output
            chat = self.db.get_chat(self.chat_id)
            if chat is None or self._handover is not None:
                break
            if await self._retry_needs_handover(chat):
                self._retry_handover = replay and not self._delivered
                break
            chat = self.db.get_chat(self.chat_id) or chat
            # A tool switch made during the wait brings its transcript; it is
            # spent only once the tool has taken it.
            handoff = self._handoff
            if chat.get("provider_session_id"):
                if prompt is not None and not (self._delivered or self._turn_has_output):
                    again, files = f"{handoff or ''}{prompt}", attachments
                else:
                    again, files = f"{handoff or ''}{NET_PROMPT}", None
            else:
                recap = handoff or self._build_recap((text or "") if replay else "", handover=not replay)
                again = f"{recap or ''}{self._said_afresh(text) if replay else NET_PROMPT}"
                files = attachments if replay else None
            try:
                await self._swap_provider(chat)
                if self._stopped.is_set():
                    break
                owner = self._provider_owner
                self._recap = None
                res = await self._run_provider(again, files)
            except Exception as exc:
                log.exception("turn crashed while picking up after a network loss")
                res = TurnResult(None, None, None, None, None, True, str(exc))
                break
            if (
                handoff
                and (self._took_last or (not res.is_error and res.stop_reason != "interrupted" and not self._stopped.is_set()))
                and self._handoff == handoff
            ):
                self._save_handoff(None)
        if self._stopped.is_set() and res.is_error and tries:
            # Stopped while it waited: a stop, not a failure.
            res = TurnResult(res.session_id, None, None, None, None, stop_reason="interrupted")
        return res, owner

    async def _finish(self, **fields) -> None:
        """End of one turn. Only a turn with nothing queued behind it puts the
        chat back to idle and tells the phone it is done — otherwise the next
        queued message is about to start and the chat never stopped working."""
        self.turn_started = None
        # A chat nothing has claimed yet is filed by the first turn that works
        # on a product — before the status goes out, which carries the chat.
        self.db.file_chat(self.chat_id)
        if self.queued or self._send_now:
            await self._set_status("running", **fields)
            return
        # When the work ended and whether it went wrong: the lists light a
        # chat nobody has looked at since (`seen_at`) green, or red.
        failed = str(fields.get("last_preview") or "").startswith("Error")
        self.db.mark_chat(self.chat_id, done_at=time.time(), done_failed=int(failed))
        await self._set_status("idle", **fields)
        if self._asked_at is not None and time.time() - self._asked_at >= DONE_PUSH_AFTER_S:
            self._asked_at = None
            await self.notify("done", self.db.get_chat(self.chat_id) or {})

    async def _stop_turn(self, provider: Provider | None) -> None:
        for fut in self.pending.values():
            if not fut.done():
                fut.set_result("deny")
        if self._wake is not None:
            # Waiting out a limit: stopping is just waking it up.
            self._pool_recheck = False
            self._wake.set()
            return
        if provider:
            await provider.interrupt()

    async def interrupt(self) -> None:
        self._interrupting += 1
        try:
            self._stopped.set()
            self._handover = None
            # Stopping means stopping: what was waiting in line never asked to be
            # sent to an agent the user just cut off.
            async with self.lock:
                # A fresh send may have cleared the flag while Stop waited here.
                self._stopped.set()
                self._send_now.clear()
                self.queued.clear()
                await self._broadcast_delivery(self.db.cancel_deliveries(self.chat_id))
        finally:
            self._interrupting -= 1
        await self._stop_turn(self.provider)

    async def end_cut_turn(self) -> None:
        """End a turn whose task stopped before `_finish`: cancelled by `close`
        (a sign-out, delete or move of the chat's account mid-turn), or lost to
        a crash. Its row still said running and every screen still drew it
        working, with nothing left that would ever finish it (16 Dec 2026: a
        chat "thinking" for over an hour after its account was signed out)."""
        if self.is_busy() or self.lock.locked() or any(not f.done() for f in self.pending.values()):
            return                  # a turn is under way here after all, or a helper's question is open
        chat = self.db.get_chat(self.chat_id)
        if chat is None or chat.get("status") == "idle":
            return
        log.info("chat %s: ending a turn nothing runs any more (it said %s)", self.chat_id, chat["status"])
        # Nothing awaited until the status is written: a send let in meanwhile
        # would have its own turn ended with this one.
        stopped = self.db.cancel_deliveries(self.chat_id, ("running",))
        tools = self.db.close_open_tools(self.chat_id, "Stopped.")
        self._asked_at = None       # a turn cut off is not news worth a push
        await self._finish(last_preview="Stopped")
        await self._broadcast_delivery(stopped)
        for ev in tools:
            await self.broadcast(ev)
        # Ending is not news either: an archived chat stays archived.
        self._archived_mid_turn = bool(chat.get("archived"))
        await self.emit("turn.done", {"cost_usd": 0.0, "stop_reason": "interrupted"}, True)

    def _stop_review(self) -> None:
        # Its CLI goes with it (`hermes.run_review_cli`); a daemon that comes
        # back counts the chat again.
        if self._reviewing and not self._reviewing.done():
            self._reviewing.cancel()

    async def close(self) -> None:
        self._stop_review()
        try:
            await self.interrupt()
            if self.running and not self.running.done():
                self._cut = True
                self.running.cancel()
                await asyncio.gather(self.running, return_exceptions=True)
        finally:
            # Even when the close itself is cancelled: a CLI left open here
            # belongs to a session nobody holds any more.
            if self.provider:
                await self.provider.close()
                self.provider = None
                self._provider_quota_owner = None

    def survives_restart(self) -> bool:
        """Whether this chat's CLI outlives the daemon (`held.py`). A chat with
        no provider yet has nothing running to lose."""
        if self.provider is None:
            return True
        return bool(getattr(self.provider, "survives_restart", False))

    async def detach(self) -> list[tuple[str, list[dict], int]]:
        """Let go of the CLI without stopping it: the daemon is restarting.

        No interrupt, unlike `close`. The turn's task is cancelled — the next
        daemon drains the turn — and the client is closed, which the relay,
        seeing the detach marker, takes as "keep the CLI". Queued deliveries
        are already on disk; their execution state is left unfinished.
        """
        queued, self._send_now, self.queued = [*self._send_now, *self.queued], [], []
        self._stop_review()
        if self.running and not self.running.done():
            self.running.cancel()
            await asyncio.gather(self.running, return_exceptions=True)
        if self.provider:
            try:
                await self.provider.close()
            except Exception:
                log.warning("detaching %s failed", self.chat_id, exc_info=True)
            self.provider = None
            self._provider_quota_owner = None
        return queued

    async def attach(self, state: dict | None) -> bool:
        """Take back a CLI a holder kept through the restart.

        With a turn in flight, the turn carries on here as if nothing had
        happened: the status is running again and the rest of the turn is
        drained into the timeline. Returns whether a turn was in flight.
        """
        from . import held
        in_turn = bool(state and state.get("in_turn"))
        async with self.lock:
            chat = self.db.get_chat(self.chat_id)
            if chat is None:
                return False
            receipts = state or {}
            active = set(receipts.get("delivery_ids") or [])
            completed = set(receipts.get("completed_delivery_ids") or [])

            async def reconcile_running(*, keep_in_turn: bool) -> list[dict]:
                kept = []
                for m in self.db.deliveries(self.chat_id, ("running",)):
                    legacy = str(m["turn_id"]).startswith("legacy:") and "delivery_ids" not in receipts
                    if m["turn_id"] in completed or (legacy and not in_turn):
                        await self._broadcast_delivery(self.db.delivery_state(m["seq"], "done"))
                    elif keep_in_turn and in_turn and (m["turn_id"] in active or legacy):
                        kept.append(m)
                    elif "delivery_ids" in receipts:
                        await self._broadcast_delivery(self.db.delivery_unclaimed(m["seq"]))
                    else:
                        # Older holders offer no receipt. Keep uncertain work
                        # retryable; idleness alone is never completion evidence.
                        await self._broadcast_delivery(self.db.delivery_state(m["seq"], "pending"))
                return kept

            held_perm = receipts.get("perm_mode")
            chat_perm = chat.get("perm_mode")
            if isinstance(held_perm, str) and held_perm and held_perm != chat_perm:
                if held.perm_stricter(chat_perm, held_perm):
                    await reconcile_running(keep_in_turn=True)
                    await held.stop(self.chat_id)
                    self.provider = self._provider_quota_owner = None
                    await self._on_tasks([])
                    if in_turn:
                        raise RuntimeError("the held CLI ran with broader permissions than this chat allows")
                    return False
                if not in_turn:
                    await reconcile_running(keep_in_turn=False)
                    await held.stop(self.chat_id)
                    self.provider = self._provider_quota_owner = None
                    await self._on_tasks([])
                    return False
                self.dirty = True
            if self.provider is None:
                self.provider = self._build_provider(chat)
            # Its background work was kept with it: without this the chat reads
            # idle and is closed on top of the work (22 Dec 2026).
            self.bg = chat["bg"]
            self.provider.restore_tasks(self.bg)
            try:
                await self.provider.attach(in_turn, (state or {}).get("turn_id"))
            except Exception:
                self.provider = self._provider_quota_owner = None
                await self._on_tasks([])
                raise
            running = await reconcile_running(keep_in_turn=True)
            old, new = ((s or {}).get("cli_pid") for s in (state, held.read_state(self.chat_id)))
            if old and new and old != new:
                # The relay found the CLI started another way (an update moved
                # its path) and put a new one in its place, which has neither the
                # turn nor the tasks. The server resumes what was cut; what the
                # old one had finished is marked done above, and not run twice.
                await self.provider.close()
                self.provider = self._provider_quota_owner = None
                await self._on_tasks([])
                raise RuntimeError("the held CLI was replaced by a new one")
            if in_turn and not self.is_busy():
                self._turn_id = running[0]["turn_id"] if running else new_id()
                self._owned_deliveries.update(m["seq"] for m in running)
                self.last_active = time.monotonic()
                await self._set_status("running")
                self.running = asyncio.create_task(self._run(None, None, continuation=True))
        return in_turn


def approval_gone(outcome: dict | None) -> Err:
    """What to tell someone who answered a request that is no longer waiting.

    "Could not send. Please try again." was the answer to all of these, and
    trying again could never work (15 Oct 2026): the request had timed out, or
    died with a daemon restart. Each case says what happened, and that the
    command did not run unless it was answered before.
    """
    if outcome is None:
        return Err("no_pending_approval", "This request is no longer waiting, so nothing was run. "
                                          "The daemon may have restarted; ask the agent to try again.")
    if outcome.get("decision") == EXPIRED:
        if outcome.get("why") == "restart":
            return Err("approval_dropped", "This request was dropped when the daemon restarted, "
                                           "so it was not run. Ask the agent to try again.")
        if outcome.get("why") == "cancelled":
            return Err("approval_cancelled", "The agent stopped waiting for this answer, "
                                             "so it was not approved.")
        return Err("approval_expired", "This request timed out before your answer arrived, "
                                       "so it was not run. Ask the agent to try again.")
    return Err("approval_answered", "This request was already answered.")


class SessionManager:
    def __init__(self, db: DB, cfg: Config, broadcast: BroadcastFn, notify: NotifyFn,
                 resolve_account=None, agent_prompt=None, pool_pick=None, pool_next=None,
                 naming_env=None, live_account=None, agent_installed=None, pool_on=None):
        self.db, self.cfg, self.broadcast, self.notify = db, cfg, broadcast, notify
        self.resolve_account = resolve_account
        self.naming_env = naming_env
        self.agent_prompt = agent_prompt
        self.agent_installed = agent_installed
        self.pool_pick = pool_pick
        self.pool_next = pool_next
        self.pool_on = pool_on
        self.live_account = live_account
        self.sessions: dict[str, ChatSession] = {}
        # Set once every CLI is let go of for a restart (`detach_all`).
        self.detached = False

    def get(self, chat_id: str) -> ChatSession:
        s = self.sessions.get(chat_id)
        if s is None:
            chat = self.db.get_chat(chat_id)
            if chat is None:
                raise KeyError(chat_id)
            s = ChatSession(chat, self.db, self.cfg, self.broadcast, self.notify)
            s.resolve_account = self.resolve_account
            s.naming_env = self.naming_env
            s.agent_prompt = self.agent_prompt
            s.agent_installed = self.agent_installed
            s.pool_pick = self.pool_pick
            s.pool_next = self.pool_next
            s.pool_on = self.pool_on
            s.live_account = self.live_account
            self.sessions[chat_id] = s
        return s

    def peek(self, chat_id: str) -> ChatSession | None:
        return self.sessions.get(chat_id)

    async def drop(self, chat_id: str) -> None:
        s = self.sessions.pop(chat_id, None)
        if not s:
            return
        try:
            await s.close()
        finally:
            # Only a turn it cut (even if closing the CLI then failed), and
            # not when a send meanwhile opened a new session: that turn is live.
            try:
                if getattr(s, "_cut", False) and chat_id not in self.sessions:
                    await s.end_cut_turn()
            except Exception:
                log.exception("could not end the turn of chat %s", chat_id)
            finally:
                s._cut = False

    async def reap_idle(self) -> None:
        now = time.monotonic()
        for cid, s in list(self.sessions.items()):
            # A helper still working is not idleness: closing the session
            # kills the CLI, and the helper with it, mid-job.
            if (not s.is_busy() and not s.has_background()
                    and now - s.last_active > self.cfg.idle_disconnect_s):
                log.info("reaping idle session %s", cid)
                # Releasing idle resources is not a user Stop. A preparation
                # failure may still have a durable delivery waiting to retry.
                await s.detach()
                self.sessions.pop(cid, None)

    async def settle(self, chat_id: str) -> None:
        """End the turn a chat still says it is in when nothing here runs it."""
        if getattr(self, "detached", False):
            return              # the next daemon reads those statuses as turns to resume
        chat = self.db.get_chat(chat_id)
        if chat is not None and chat.get("status") != "idle":
            await self.get(chat_id).end_cut_turn()

    async def settle_stale(self) -> None:
        """`settle` every chat that has said it is working for a while: whatever
        left it so, the chat does not show "thinking" until the next restart."""
        for cid in self.db.unsettled_chats(time.time() - STALE_STATUS_S):
            try:
                await self.settle(cid)
            except Exception:
                log.exception("could not end the stale turn of chat %s", cid)

    def active_count(self) -> int:
        return sum(1 for s in self.sessions.values() if s.is_busy())

    def pending(self) -> list[dict]:
        """Chats holding work that stopping this process would destroy.

        A turn in flight, obviously — the CLI is a child of this process and
        goes down with it, and a half-generated answer was never written to the
        timeline. But queued messages count the same: the queue lives in memory
        while the `message.user` that announced it is already on disk, so
        dropping it leaves a question in the transcript that nothing will ever
        come back to answer.
        """
        out = []
        for cid, sess in self.sessions.items():
            # A chat whose CLI is held outside the daemon loses nothing to a
            # restart: the turn carries on, an open approval is asked again and
            # the queue is kept on disk (`detach_all`). Nothing to wait for.
            if sess.survives_restart():
                continue
            # An approval still waiting on the phone is work too: on 2 Nov
            # 2026 a restart dropped one whose turn had already given up.
            busy, queued = sess.is_busy() or bool(sess.pending), len(sess.queued) + len(sess._send_now)
            if busy or queued:
                out.append({"chat_id": cid, "busy": busy, "queued": queued})
        return out

    def pending_count(self) -> int:
        return len(self.pending())

    async def close_all(self) -> None:
        for cid in list(self.sessions):
            await self.drop(cid)

    async def detach_all(self) -> None:
        """The daemon is stopping to come back: let go of every held CLI and
        close only what cannot be held. Unfinished deliveries stay on disk
        for startup recovery, including messages queued behind a held CLI."""
        from . import held
        held.mark_detaching()
        self.detached = True
        for cid, s in list(self.sessions.items()):
            # Even a CLI that cannot survive is closed without a user Stop:
            # its unfinished deliveries belong to the next daemon.
            await s.detach()
            self.sessions.pop(cid, None)


_MD = re.compile(r"(\*\*|__|`{1,3}|^#{1,6}\s+|^[-*]\s+|^\d+\.\s+)", re.M)


def plain(text: str) -> str:
    """Strip light markdown for list previews."""
    return re.sub(r"\s+", " ", _MD.sub("", text or "")).strip()


def _preview(tool: str, inp: dict) -> str:
    if tool == "Bash":
        return (inp.get("command") or "")[:200]
    if inp.get("permissions") is not None:
        desc = structured_approval.describe_permissions(inp.get("permissions"))
        reason = str(inp.get("reason") or "").strip()
        parts = [p for p in (desc, reason) if p]
        if parts:
            return f"{tool} {' — '.join(parts)[:160]}"
    reason = str(inp.get("reason") or "").strip()
    for key in ("file_path", "path", "pattern", "url", "query", "prompt", "description"):
        if inp.get(key):
            val = str(inp[key]).strip()
            if val:
                text = f"{val} ({reason})" if reason and reason not in val else val
                return f"{tool} {text[:160]}"
    if reason:
        return f"{tool} {reason[:160]}"
    return tool


def _redacted(value):
    """`redact` over every string in a tool's input, the keys left as they are."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redacted(v) for v in value]
    if isinstance(value, dict):
        return {k: _redacted(v) for k, v in value.items()}
    return value
