"""Provider interface: one instance per chat, drives one CLI session."""
from __future__ import annotations

import asyncio
import inspect
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator

# emit(event_type, payload, persist) -> None
EmitFn = Callable[[str, dict, bool], Awaitable[None]]
# approval(tool_name, tool_input, reason) -> "allow" | "allow_session" | "deny"
#   | "expired" (nobody answered in time: not approved, and not a "no" either)
ApprovalFn = Callable[..., Awaitable[str | dict]]     # (tool, input, reason, hazard=False)

# An approval nobody answered. The decision the timeline records, the line it
# shows under the request, and what the agent is told instead of "denied".
EXPIRED = "expired"
EXPIRED_NOTE = "Permission timed out, so it was not run."
CANCELLED_NOTE = "The agent stopped waiting for this answer, so it was not approved."
DROPPED_NOTE = "The daemon restarted while this was waiting, so the request was dropped and it was not run."
EXPIRED_TO_AGENT = ("Nobody answered the permission request on the phone in time, so it was NOT "
                    "approved and did not run. Do not run it, or anything that does the same, "
                    "another way; tell the user it is waiting for their approval.")
# How long an explicit plan/quota refusal holds the sign-in's five-hour window
# until a live usage poll replaces it with the service's own figures.
QUOTA_HOLD_S = 3600


@dataclass
class ProviderConfig:
    model: str
    effort: str | None
    perm_mode: str          # ask | accept-edits | plan | bypass
    cwd: str
    session_id: str | None  # resume
    max_turns: int | None = None
    max_budget_usd: float | None = None
    # Absolute CLI config home for the chosen account (CLAUDE_CONFIG_DIR /
    # CODEX_HOME). None means the machine's own login.
    account_home: str | None = None
    account_id: str | None = None
    # the account's full environment: config-dir pointers and, for an account
    # signed in with a key, the key itself
    account_env: dict[str, str] = field(default_factory=dict)
    # the chat talks to one of the computer's agents: its definition becomes
    # the system prompt, which is what makes the chat that agent
    agent_prompt: str | None = None
    agent_name: str | None = None
    # Whether that agent is a store pack's definition as this app wrote it, and
    # not a file of the person's own or of a repository's with the same name.
    agent_installed: bool = False
    # MCP servers the chat's agent brings with it, by name, each as a stdio
    # server: {"command", "args", "env"}. Filled by `Provider.attach_agent`.
    mcp_servers: dict[str, dict] = field(default_factory=dict)
    # Whether the built-in account's skill-pack plugin is shown to the tool. An
    # agent that brings its own skills (`hermes.py`) turns it off: two skill
    # libraries under one name is one too many.
    skill_plugin: bool = True
    # where this session is and how it is expected to sound. Built per session
    # by preamble.build, because the daemon is the only party that knows.
    preamble: str | None = None
    # `<house-style>` block (plus any local language style pack), placed last
    # in every provider's system prompt so it is not buried under long rules.
    style: str | None = None
    # The chat this session belongs to, handed to the CLI as DIVAN_CHAT_ID so
    # what it runs — `ustabasi add` — can say which chat asked for it.
    chat_id: str | None = None
    # Config.bypass_asks, carried to the provider that enforces it.
    bypass_asks: bool = True
    # Config.ask_for: the categories of the destructive list still asked about.
    ask_for: list[str] | None = None
    # Config.approval_timeout_s: a hook has to outlive it (`ClaudeProvider._options`).
    approval_timeout_s: int = 900
    # Variables the daemon adds to the agent's environment: SUDO_ASKPASS when
    # `sudo_secret` is set (askpass.py). Empty adds nothing.
    extra_env: dict[str, str] = field(default_factory=dict)
    # Config.language: the language every line to the person is written in,
    # empty when it follows the person's own messages.
    language: str = ""
    # Last raw cumulative cost recorded for this chat, used when attaching to a
    # surviving CLI whose holder has no baseline of its own.
    cost_baseline_usd: float = 0.0
    # The session that total was recorded in; None when it is not known.
    cost_baseline_session: str | None = None


@dataclass
class TurnResult:
    session_id: str | None
    cost_usd: float | None
    usage: dict[str, Any] | None
    duration_ms: int | None
    num_turns: int | None
    is_error: bool = False
    error: str | None = None
    stop_reason: str | None = None
    # The CLI was killed by a signal from outside while the turn ran. Not the
    # turn's own failure: the session is intact and can be picked up again.
    killed: bool = False
    # The tool could not authenticate: "OAuth session expired and could not
    # be refreshed". Usually two CLI processes on one sign-in racing to renew
    # its single-use refresh token — a fresh process reads the renewed one —
    # and sometimes a sign-in that is really gone. The session decides which.
    auth_failed: bool = False
    # Raw cumulative cost of the CLI process at the end of this turn; `cost_usd`
    # is the increment this turn added.
    cost_total_usd: float | None = None


AUTH_FAILED_MARKERS = ("failed to authenticate", "oauth session expired",
                       "oauth token has expired", "invalid authentication credentials",
                       # a subscription whose payment is past due: as unusable as a lost
                       # sign-in until it is paid, so the turn moves to the next account and
                       # the half-hour hold tries this one again (14 Nov 2026, 14 turns stuck)
                       "can't use your claude subscription")


# The languages a person's message can be told apart in, each by the letters
# only it uses and by common words of it typed without those letters. Two
# words, or one letter, decide; anything else is English or unknown, and both
# are left alone (Claude's language hooks and Gemini's turn reminder).
# audit: language-data — the letters and common words the language detector looks for
_LANGUAGES = {
    "Turkish": (re.compile(r"[ğĞşŞıİ]"),
                frozenset("ve bir bu ne mi mu var yok ama icin degil nasil neden simdi kanka abi tamam "
                          "evet olur bak yap misin musun lazim bence sonra daha gibi naber hadi bunu "
                          "sunu onu hepsi".split())),
}
# audit: end-language-data


def person_language(text: str | None) -> str | None:
    """The language `text` is written in, when it is one of `_LANGUAGES`."""
    if not text:
        return None
    words = set(re.findall(r"\w+", text.lower()))
    for name, (letters, common) in _LANGUAGES.items():
        if letters.search(text) or len(words & common) >= 2:
            return name
    return None


def is_auth_failure(text: str | None) -> bool:
    t = (text or "").lower()
    return any(m in t for m in AUTH_FAILED_MARKERS)


class Provider(ABC):
    name: str = "base"

    def __init__(self, cfg: ProviderConfig, emit: EmitFn, approval: ApprovalFn):
        self.cfg = cfg
        self.emit = emit
        self.approval = approval
        # Called with no turn in flight, when the model has spoken anyway. The
        # session fills this in; it opens a turn for what was said. A provider
        # that cannot be spoken to unasked simply never calls it.
        self.on_idle_output: Callable[[], Awaitable[None]] | None = None
        # Called with what the tool has running in the background — helpers,
        # shells, workflows — each time that set changes, and with [] when the
        # process that ran them goes. A provider that runs nothing in the
        # background never calls it.
        self.on_tasks: Callable[[list[dict]], Awaitable[None]] | None = None
        # The text of the person's last own message in the chat, read when a
        # provider wants to know which language they write in. Filled by the
        # session.
        self.last_said: Callable[[], str | None] | None = None
        # The definition the chat came with, kept for when what would replace
        # it cannot be had; and one attach at a time.
        self._pack_prompt = cfg.agent_prompt
        self._agent_lock = asyncio.Lock()
        # What Hermes Agent gave the chat at its last start, when it did
        # (`hermes.Brain`): what its review after a turn is run with.
        self.brain = None
        # Hermes's note on skills that came or went since that start, waiting
        # for the next message; and the last one the chat was given.
        self.skills_note: str | None = None
        self.skills_told: str | None = None

    async def attach_agent(self) -> list[tuple[str, str]]:
        """Give the chat what it brings from outside the tool, before the tool
        is started. Every chat gets the widgets server (`widgets.py`), whose
        tools draw cards and so are never asked about. Then what its agent
        brings: today that is one agent, the Hermes this app installed, when
        Hermes Agent is on the computer (`hermes.py`). Its definition replaces
        the skill pack's and its server joins the config.

        Asked again each time the tool is started, not once: Hermes takes its
        memory into the prompt when a session starts, an update of Hermes
        moves the command its server is started with, and an install that was
        not there for the last start may be there for this one. When it cannot
        be had, the config is put back to the skill pack.

        Returns the tools nobody is asked about, as (server, tool), for a
        provider that asks before a tool runs: the widgets, and Hermes's
        listing only when the install was attached, so that a server of the
        person's own with Hermes's name is asked about as it always was.
        """
        from .. import agent_memory, hermes, widgets
        if self.cfg.agent_name == agent_memory.DIGEST_ID:
            # Raises when the install cannot give the digest its memory: the
            # run then fails with the reason, before the model is asked.
            self.cfg.mcp_servers = {}
            return await self._attach_memory(agent_memory.attach_digest, digest=True)
        self.cfg.mcp_servers = {**self.cfg.mcp_servers, widgets.SERVER: widgets.server()}
        drawn = [(widgets.SERVER, tool) for tool in widgets.TOOLS]
        if agent_memory.has_own(self.cfg.agent_name, self.cfg.cwd):
            return drawn + await self._attach_memory(
                lambda chat_id, cwd: agent_memory.attach(self.cfg.agent_name, chat_id, cwd))
        if not (self.cfg.agent_installed and self._pack_prompt
                and hermes.is_agent(self.cfg.agent_name)):
            return drawn
        async with self._agent_lock:
            # A turn cancelled while this waits leaves the config as it was,
            # and the next start asks again.
            brain = await asyncio.to_thread(hermes.attach, self.cfg.chat_id, self.cfg.cwd)
            servers = {k: v for k, v in self.cfg.mcp_servers.items() if k != hermes.SERVER}
            self.brain = brain
            # a new start has a new skill index in its prompt: nothing told yet
            self.skills_note = self.skills_told = None
            if brain is None:
                self.cfg.agent_prompt, self.cfg.skill_plugin = self._pack_prompt, True
            else:
                self.cfg.agent_prompt, self.cfg.skill_plugin = brain.prompt, False
                servers[hermes.SERVER] = brain.server
            self.cfg.mcp_servers = servers
        return drawn + ([(hermes.SERVER, tool) for tool in hermes.READ_TOOLS] if brain else [])

    async def _attach_memory(self, attach, digest: bool = False) -> list[tuple[str, str]]:
        """An agent's own memory (`agent_memory.py`), kept by Hermes Agent's:
        its notes and the owner's profile after the agent's own definition,
        and Hermes's server with only the memory tool. Asked again at each
        start, as Hermes is; without an install the chat is what it was.
        The digest's run is the daemon's own job, out of sight: its memory
        writes are not asked about, and one the install cannot give its
        memory does not run at all (`agent_memory.Unarmed` is raised)."""
        from .. import hermes
        async with self._agent_lock:
            brain = await asyncio.to_thread(attach, self.cfg.chat_id, self.cfg.cwd)
            servers = {k: v for k, v in self.cfg.mcp_servers.items() if k != hermes.SERVER}
            self.brain = brain
            self.skills_note = self.skills_told = None
            if brain is None:
                self.cfg.agent_prompt = self._pack_prompt
            else:
                self.cfg.agent_prompt = "\n\n".join(p for p in (self._pack_prompt, brain.prompt) if p)
                servers[hermes.SERVER] = brain.server
            self.cfg.mcp_servers = servers
        return [(hermes.SERVER, "memory")] if brain is not None and digest else []

    async def review(self, prompt: str, server: dict) -> list[dict] | None:
        """Hermes's review of this chat (`hermes.review`): a copy of the
        chat's session, as the chat runs it, asked `prompt` with `server` in
        place of Hermes's server, the chat itself left as it was. Returns the
        copy's tool calls and results, in the shape of Hermes's messages;
        None when it could not be run. A provider that cannot copy a session
        has no review."""
        return None

    async def approve(self, tool: str, tool_input: dict, reason: str | None,
                      hazard: str | None | bool = False, *, structured: bool = False):
        """Ask for an approval, handing on what the command guard found
        (`hazard`: a reason, None for nothing, False when nobody looked) and
        whether the request is a provider-initiated structured form to an
        approval function that takes them."""
        takes_hazard = False
        takes_structured = False
        try:
            params = inspect.signature(self.approval).parameters.values()
            pos = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
            takes_hazard = len(pos) >= 4 or any(p.kind is p.VAR_POSITIONAL for p in params)
            takes_structured = any(p.name == "structured" for p in params)
        except (TypeError, ValueError):
            pass
        kw = {"structured": True} if (structured and takes_structured) else {}
        if hazard is not False and takes_hazard:
            return await self.approval(tool, tool_input, reason, hazard, **kw)
        return await self.approval(tool, tool_input, reason, **kw)

    def scratch_dir(self) -> str | None:
        """The chat's own temp folder, its CLI's TMPDIR; None without a chat.
        The command guard needs it to know `$TMPDIR` and `mktemp` land there."""
        if not self.cfg.chat_id:
            return None
        from .. import config
        return str(config.chat_scratch(self.cfg.chat_id))

    @abstractmethod
    async def run(self, prompt: str, attachments: list[dict] | None = None) -> TurnResult: ...

    # Native request identity recorded by the holder, separate from a CLI's
    # own turn id. Callers without a durable delivery may leave this unset.
    delivery_id: str | None = None
    # Set only after the transport has accepted this request, even if the
    # reply is later interrupted or fails. Reset for each session attempt.
    submitted_delivery_id: str | None = None

    # The session owns this signal across retries and provider replacement.
    # Adapters must check it after connection waits, before submitting work.
    # Standalone callers can keep using run() without a cancellation signal.
    stop_event: asyncio.Event | None = None

    async def run_continuation(self) -> TurnResult:
        """Drain a turn the model started on its own. Only providers that call
        `on_idle_output` are ever asked for one."""
        raise NotImplementedError

    def has_pending(self) -> bool:
        """True when the model has said something no turn has claimed yet."""
        return False

    async def steer(self, prompt: str, attachments: list[dict] | None = None) -> bool | str:
        """Hand the model a message while a turn is in flight.

        The model reads it at its next step — after the tool it is running
        returns — and the turn carries on with it, the way typing into a
        running Claude Code session works. Returns False when the provider
        cannot do that (no turn in flight, or a tool that only takes input
        between turns); the session then queues the message instead.
        A held provider returns the accepted request's native receipt ID so
        recovery can recognise it even inside a self-started background turn.
        """
        return False

    #: Whether the CLI lives outside the daemon (`held.py`), so that a restart
    #: does not end what it is doing. A provider that runs in-process does not.
    survives_restart: bool = False

    async def attach(self, in_turn: bool, turn_id: str | None = None) -> None:
        """Connect to a CLI kept through a daemon restart. Only a provider
        that survives restarts is ever asked."""
        raise NotImplementedError

    def restore_tasks(self, tasks: list[dict]) -> None:
        """What the kept CLI had running in the background (`on_tasks`), told
        before `attach`, so that a task's end is known for one."""

    @abstractmethod
    async def interrupt(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @staticmethod
    @abstractmethod
    def catalog() -> dict: ...

    @staticmethod
    def strength(model: dict) -> tuple | None:
        """Where one catalog row stands among this tool's models: its family's
        rank, 0 the strongest, and how new it is, larger newer
        (`strength.rank`). None leaves it unranked, under a picker's More."""
        return None


async def stop_process(proc: asyncio.subprocess.Process, timeout: float = 5) -> None:
    """Reap even a helper that ignores termination, including cancellation."""
    if proc.returncode is None:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=timeout)
        except (ProcessLookupError, asyncio.TimeoutError):
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
    await proc.wait()


def iter_attachments(attachments: list[dict] | None) -> Iterator[tuple[str, Path, str | None]]:
    """Resolve and validate turn attachments as `("image", path, note)` or
    `("text", path, description)`."""
    from .. import attachments as attachmod
    for a in attachments or []:
        if not a.get("path"):
            continue
        path = Path(a["path"]).expanduser().resolve()
        if not path.is_file():
            raise ValueError("An attachment is no longer available.")
        if a.get("kind") == "image":
            note = attachmod.original_note(a)
            yield "image", path, (f"Attachment [image]: {path} ({note})" if note else None)
        else:
            line = f"Attachment [{a.get('kind') or 'file'}]: {path}"
            if a.get("transcript"):
                line += "\nTranscript: " + a["transcript"]
            yield "text", path, line


class JsonRpcProvider(Provider):
    """Shared JSON-RPC-over-stdio subprocess plumbing for line-framed CLIs."""

    _diagnostic_label = "CLI"
    _jsonrpc_envelope: dict[str, Any] = {}

    def __init__(self, cfg: ProviderConfig, emit: EmitFn, approval: ApprovalFn):
        super().__init__(cfg, emit, approval)
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._stderr_reader: asyncio.Task | None = None
        self._stderr_tail = ""
        self._requests: set[asyncio.Task] = set()
        self._rid = 0
        self._pending: dict[int | str, asyncio.Future] = {}

    async def _read_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        while chunk := await self._proc.stderr.read(4096):
            self._stderr_tail = (self._stderr_tail + chunk.decode(errors="replace"))[-8192:]

    def _error_detail(self, message: str) -> str:
        from ..security import redact
        detail = redact(self._stderr_tail).strip()[-2000:]
        return redact(message) + (f"\n{self._diagnostic_label} diagnostic: {detail}" if detail else "")

    async def _send(self, msg: dict) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write((json.dumps({**self._jsonrpc_envelope, **msg}) + "\n").encode())
        await self._proc.stdin.drain()

    def _resolve_response(self, m: dict, make_error: Callable[[Any], Exception]) -> bool:
        if "id" not in m or "method" in m:
            return False
        fut = self._pending.get(m["id"])
        if fut and not fut.done():
            if "error" in m:
                fut.set_exception(make_error(m["error"]))
            else:
                fut.set_result(m.get("result"))
        return True

    async def _cancel_requests(self) -> None:
        if not self._requests:
            return
        stale = list(self._requests)
        for task in stale:
            if not task.done():
                task.cancel()
        await asyncio.gather(*stale, return_exceptions=True)
        self._requests.difference_update(stale)

    async def _close_stdio(self) -> None:
        await self._cancel_requests()
        if self._reader:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
            self._reader = None
        if self._proc:
            try:
                await stop_process(self._proc)
            except Exception:
                pass
            self._proc = None
        if self._stderr_reader:
            self._stderr_reader.cancel()
            await asyncio.gather(self._stderr_reader, return_exceptions=True)
            self._stderr_reader = None
