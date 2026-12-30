"""The Hermes agent of this app, on Hermes Agent's own skills and memory.

For months the agent called Hermes here was a name and a pack of forty-six
skill files: a port made by a third party in April 2026 and never touched
again, loaded into Claude Code as a plugin. Nothing of what makes Hermes Agent
(Nous Research) what it is was in it — no memory of its own, no skill it could
write or fix — and a chat moved to Codex lost even the files, because a plugin
is a Claude Code thing.

When Hermes Agent itself is installed on the computer, a Hermes chat gets the
real thing instead, on either tool:

* its **tools** are Hermes's `skills_list`, `skill_view`, `skill_manage` and
  `memory`, served from inside the Hermes install by `hermes_host.py`;
* its **system prompt** carries what Hermes's own would for those tools: the
  guidance, the memory and user-profile blocks, the skill index, each built by
  the Hermes function that builds it there.

Skills and memory live in Hermes's home (`~/.hermes`), not in either tool's
settings, so they are the same whichever tool the chat runs on, and the same
ones a `hermes` started in a terminal reads.

Hermes's review after a turn is here too (`review`): when Hermes's own
counters say it is due, a copy of the chat is asked Hermes's review prompt,
with only Hermes's skill and memory tools, on the chat's own tool and account.

So is its session search over this app's chats (`sync_sessions`), and its
curator (`upkeep`). What this is not: the loop is still Claude Code's or
Codex's, not Hermes's own.

Only the agent this app installed is treated this way. A `hermes.md` a person
wrote for themselves, or one a repository carries, is somebody's own agent that
happens to share the name, and is left exactly as written.

Nothing is vendored. The Hermes code that runs is the installed one, started
through the launcher Hermes publishes for exactly this (`hermes
--print-runtime-command`, "machine boundary for consumers"). Without an
install, or with one whose launcher answers in a shape this does not know, a
Hermes chat is what it was before: the skill pack.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("rac.hermes")

#: The MCP server's name in both tools, and so the prefix of its tools. Not
#: plain `hermes`: a person who uses Hermes Agent may well have a server of
#: that name in their own settings, and on Codex two of one name are merged.
SERVER = "divan-hermes"
#: Asked of nobody, in any permission mode: it lists names and descriptions.
#: `skill_view` is not here although it reads. Hermes lets a skill name the
#: programs it needs and fetches them when the skill is opened, and a chat that
#: asks before it acts must be asked before that.
READ_TOOLS = ("skills_list",)
#: Without these the install is not giving a chat its skills at all.
NEEDED_TOOLS = ("skills_list", "skill_view")

HOST = Path(__file__).with_name("hermes_host.py")

#: A Hermes install shared by the people of one computer: the HERMES_HOME its
#: installer was given, which holds the checkout (`hermes-agent/`) and its
#: dependency environments (`installs/<key>/`). Set in a daemon's environment
#: by whoever set the computer up; that daemon then asks nothing else for
#: Hermes, and runs the install on an interpreter its owner prepared, with
#: the person's own HERMES_HOME.
ROOT_ENV = "DIVAN_HERMES_ROOT"
#: What a daemon passes on to every Hermes process it starts, when its own
#: environment carries them: the home, and the folder Hermes keeps this
#: process tree's locks in instead of the install's own
#: (HERMES_INSTALL_STATE_DIR, Hermes's variable for a launcher that is not
#: the install's owner).
HOME_ENV = ("HERMES_HOME", "HERMES_INSTALL_STATE_DIR")

#: A module name that exists nowhere, asked for only to see where the launcher
#: puts it: the one place of Hermes's own start-up line that is replaced.
_PROBE = "divan_host_probe"
_RUN_MODULE = f"runpy.run_module('{_PROBE}', run_name='__main__', alter_sys=True)"
_RUN_HOST = "runpy.run_path(sys.argv[1], run_name='__main__')"

PROBE_TIMEOUT_S = 10
#: Importing Hermes takes two to three seconds on a warm disk.
PROMPT_TIMEOUT_S = 45
#: How long a launcher's answer is trusted. An update of Hermes moves its
#: interpreter; a chat started after that must not be handed the old one.
RUNTIME_TTL_S = 300
#: "Not installed" is believed for much less: the next chat after an install
#: should find it.
MISSING_TTL_S = 20
#: An install that answered the launcher but could not give its prompt (no MCP
#: library, a broken update, an import that hangs) is not started again for
#: this long. Every start of every Hermes chat would otherwise pay for it, and
#: the chats taken back after a restart all at once.
BROKEN_TTL_S = 120
#: Hermes interpreters started at the same time. A restart takes back every
#: chat at once, and each start imports all of Hermes.
ATTACH_AT_ONCE = 2

AGENT = """You are Hermes, running inside this tool.

What you know how to do is Hermes Agent's own, installed on this computer: the \
tools of the `{SERVER}` server ({TOOLS}) read and write its home. Where the text \
below names one of those tools, it means the tool of that name on the `{SERVER}` \
server. What they hold is the same in every chat and on every model this tool \
runs, which is the point of them.{MEMORY}

The loop you run in is this tool's, not Hermes's: you have its shell, its file \
tools and its web tools, and nothing else of Hermes Agent's. If a skill tells \
you to use a Hermes tool you do not have, do the same thing with what you have, \
and say so when you cannot.

Do not introduce yourself. No "hi, I'm Hermes", no list of what you can do, no \
naming the working folder. Every chat, including the first message, starts by \
answering what was asked. Say who you are or list your skills only if someone \
asks what you can do.
"""


#: Said only when the install offers its memory tool.
MEMORY_NOTE = (" Hermes's memory is the only one here: the memory the tool you run in "
               "keeps for itself is turned off, so what is to be remembered goes into Hermes's. "
               "It holds what is true now: when the person decides something that an entry says "
               "otherwise, or an entry turns out to be over, change or remove that entry then, "
               "and never add a second one that disagrees with it.")


#: Said after Hermes's skill index, whose own words are "even partially
#: relevant" and "err on the side of loading": agents opened whole skills for a
#: question that one line answered (owner, 30 Dec 2026).
SKILLS_NOTE = """## When a skill is opened here

This decides where the index above says to load on a partial match or to err \
on the side of loading. Open a skill when you are about to do the kind of work \
its line names. Do not open one to be safe, or because a question touches its \
subject: answer from what you have, or look up the one fact; when what they ask \
for is a procedure written down only in a skill, open that one. One skill is \
usually enough; open a second only for a second kind of work. Do not open \
one again whose text is still in this chat; after the chat was summarised it is \
not. When you know which reference file of a skill holds the step at hand, open \
that file and not the whole skill."""


#: Hermes reviews a turn on two counters (`hermes_host.review_settings`). The
#: events each is counted from, newest first, and how far back to look: past
#: this many, the count is over any interval anyone would set.
REVIEW_EVENT = "hermes.review"
SAID = ("message.user", REVIEW_EVENT)
STEPS = ("turn.done", "turn.error", "tool.use", REVIEW_EVENT)
COUNT_BACK = 400
#: Hermes's cap on the model calls of one review (`_REVIEW_MAX_ITERATIONS`).
REVIEW_MAX_STEPS = 16
#: Reviews run at once, across chats: each is a CLI and a Hermes interpreter.
REVIEWS_AT_ONCE = 2
#: Hermes stops its review after sixteen model calls; this is the wall clock.
REVIEW_TIMEOUT_S = 600
SUMMARY_TIMEOUT_S = 45
#: How often Hermes is asked whether its curator is due: the period of the
#: maintenance timer `hermes serve` keeps for the same question.
UPKEEP_EVERY_S = 3600
UPKEEP_TIMEOUT_S = 600


@dataclass(frozen=True)
class Brain:
    """What a Hermes chat is started with."""
    prompt: str
    server: dict
    #: When Hermes would review a turn and with which prompts; None: never.
    review: dict | None = None
    #: Whether the install gives the chat Hermes's memory. When it does, it is
    #: the chat's only memory: the tool's own is turned off (`providers`).
    memory: bool = False
    #: Not Hermes but another agent's memory, kept through Hermes's
    #: (`agent_memory.py`): the agent's store there (`agent_memory.store_of`),
    #: or the digest's id. Such a chat has no skills.
    agent: str | None = None


def is_agent(agent_id: str | None) -> bool:
    """Whether a chat's agent is the Hermes one, in whichever scope it was
    found (`user:hermes`, `account:hermes`)."""
    return bool(agent_id) and agent_id.rsplit(":", 1)[-1] == "hermes"


def shared_root() -> Path | None:
    v = os.environ.get(ROOT_ENV)
    return Path(v) if v else None


def shared_python(root: Path) -> Path | None:
    """The interpreter of a shared install's dependency environment, from the
    one `installs/<key>/facts.json` the install keeps (Hermes writes it; the
    launcher prints the store Python instead, which prepares dependencies per
    home and refuses to for a home that is not its owner's). None, with a
    warning, when there is not exactly one, or it names no interpreter this
    user may run."""
    found = sorted(root.glob("installs/*/facts.json"))
    if len(found) != 1:
        log.warning("hermes: %s has %d install records; Hermes chats stay on the skill pack", root, len(found))
        return None
    try:
        env = json.loads(found[0].read_text(encoding="utf-8"))["packages"]["venv"]["environment"]
        py = Path(env) / "bin" / "python3"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("hermes: %s is not readable here: %s", found[0], exc)
        return None
    if not os.access(py, os.X_OK):
        log.warning("hermes: %s is not an interpreter this user may run", py)
        return None
    return py


def launcher() -> str | None:
    """The `hermes` command, also where a service's short PATH does not reach.
    Hermes's installer puts it in `~/.local/bin`; the others are where a
    package manager would. On a shared install, its launcher and nothing else."""
    root = shared_root()
    if root is not None:
        # Never a `hermes` on the PATH: a shim Hermes may have written for
        # this user would prepare dependencies in a home that cannot hold them.
        p = root / "hermes-agent" / ".hermes" / "bin" / "hermes"
        return str(p) if p.is_file() and os.access(p, os.X_OK) else None
    found = shutil.which("hermes")
    if found:
        return found
    if sys.platform == "win32":
        return None
    for d in (Path.home() / ".local" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        p = d / "hermes"
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


_runtime: tuple[float, list[str] | None] = (0.0, None)


def runtime(fresh: bool = False) -> list[str] | None:
    """The command that runs `hermes_host.py` inside the Hermes install, or
    None when there is no install this knows how to start.

    Hermes's launcher prints the exact line it would start a module with: its
    interpreter, isolated, and a bootstrap that puts the install on the import
    path and applies Hermes's own start-up fixes. That bootstrap is used as it
    is, with its last statement (run this module) replaced by: run this file.
    A launcher whose answer does not end in that statement is a version this
    was not written for, and is treated as no install at all rather than
    guessed at.
    """
    global _runtime
    at, cached = _runtime
    if not fresh and at and time.monotonic() - at < (RUNTIME_TTL_S if cached else MISSING_TTL_S):
        return cached
    cmd = _probe()
    _runtime = (time.monotonic(), cmd)
    return cmd


def _probe() -> list[str] | None:
    exe = launcher()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--print-runtime-command", "--module", _PROBE],
                           capture_output=True, text=True, timeout=PROBE_TIMEOUT_S,
                           stdin=subprocess.DEVNULL)
        line = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("hermes: the launcher did not answer: %s", exc)
        return None
    if (not isinstance(line, list) or len(line) != 4 or line[1:3] != ["-I", "-c"]
            or not all(isinstance(x, str) for x in line) or not line[3].endswith(_RUN_MODULE)):
        log.warning("hermes: the launcher's runtime command has a shape this does not know; "
                    "Hermes chats stay on the skill pack")
        return None
    boot = line[3][: -len(_RUN_MODULE)] + _RUN_HOST
    python = line[0]
    root = shared_root()
    if root is not None:
        # The store interpreter the launcher prints would prepare the
        # dependencies again in this user's home; the install's own
        # environment is already prepared, and readable.
        env = shared_python(root)
        if env is None:
            return None
        python = str(env)
    return [python, "-I", "-c", boot, str(HOST)]


def cli() -> list[str] | None:
    """The `hermes` CLI as this daemon may run it: the launcher, or on a
    shared install the launcher's own line for its default module, on the
    environment's interpreter (`_probe`)."""
    if shared_root() is None:
        exe = launcher()
        return [exe] if exe else None
    cmd = runtime()
    if cmd is None:
        return None
    boot = cmd[3][: -len(_RUN_HOST)] + _RUN_MODULE.replace(_PROBE, "hermes_cli.main")
    return [cmd[0], "-I", "-c", boot]


def server(chat_id: str | None, cmd: list[str]) -> dict:
    """The stdio MCP server, as both tools take one."""
    env = {"DIVAN_CHAT_ID": chat_id, "DIVAN_HERMES_SESSIONS": str(sessions_file())} if chat_id else {}
    # A home the daemon was pointed at is the one the prompt was read from; a
    # tool that does not pass its whole environment on must not fall back to
    # the default one for the tools. And a person's Hermes keeps its locks
    # beside its home, not in the install it may not write to.
    for k in HOME_ENV:
        if os.environ.get(k):
            env[k] = os.environ[k]
    return {"command": cmd[0], "args": [*cmd[1:], "serve"], "env": env}


def section(cmd: list[str], cwd: str | None = None) -> dict | None:
    """Hermes's own words for its tools, taken from the install, read in the
    chat's folder as the tools will be (Hermes counts a project's own skills).
    None when it could not be had or the server could not come up after it:
    the chat is then not told about tools it would not have."""
    try:
        r = subprocess.run([*cmd, "prompt"], capture_output=True, text=True,
                           timeout=PROMPT_TIMEOUT_S, stdin=subprocess.DEVNULL,
                           cwd=cwd if cwd and os.path.isdir(cwd) else None)
        data = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("hermes: no prompt section from the install: %s", exc)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("tools"), list):
        log.warning("hermes: the install answered something else (%s)", r.stderr.strip()[-300:])
        return None
    if not set(NEEDED_TOOLS) <= set(data["tools"]):
        log.warning("hermes: the install offers no skill tools (%s)", r.stderr.strip()[-300:])
        return None
    if data.get("cannot_serve"):
        log.warning("hermes: the install cannot serve its tools: %s", data["cannot_serve"])
        return None
    return data


def compose(data: dict) -> str:
    """The agent's definition: who it is here, then Hermes's own sections in
    the order Hermes puts them."""
    names = [str(t) for t in data["tools"]]
    head = (AGENT.replace("{SERVER}", SERVER).replace("{TOOLS}", ", ".join(names))
            .replace("{MEMORY}", MEMORY_NOTE if "memory" in names else ""))
    memory = data.get("memory") if isinstance(data.get("memory"), list) else []
    skills = data.get("skills")
    parts = [head, data.get("guidance"), *memory, skills, SKILLS_NOTE if skills else None]
    return "\n\n".join(p.strip() for p in parts if isinstance(p, str) and p.strip())


_broken: tuple[float, list[str] | None] = (0.0, None)
_starting = threading.BoundedSemaphore(ATTACH_AT_ONCE)


def attach(chat_id: str | None, cwd: str | None = None) -> Brain | None:
    """Everything a Hermes chat needs from the install, or None without one.
    Blocking (it starts Hermes): call it from a thread. Never raises: a chat
    that cannot have Hermes is started as the skill pack, not refused."""
    global _broken
    try:
        cmd = runtime()
        if cmd is None:
            return None
        at, bad = _broken
        if bad == cmd and time.monotonic() - at < BROKEN_TTL_S:
            return None
        with _starting:
            data = section(cmd, cwd)
            if data is None:
                # Hermes may have been updated since the command was learned.
                # Only a command that actually changed is worth a second start.
                again = runtime(fresh=True)
                if again is not None and again != cmd:
                    cmd, data = again, section(again, cwd)
        if data is None:
            _broken = (time.monotonic(), cmd)
            return None
        return Brain(prompt=compose(data), server=server(chat_id, cmd),
                     review=_settings(data.get("review")), memory="memory" in data["tools"])
    except Exception:
        log.exception("hermes: could not attach the install")
        return None


def codex_overrides(name: str, srv: dict) -> list[str]:
    """`-c` arguments that give `codex app-server` a server. Each value is
    TOML, and a JSON string or list of strings is the same thing in TOML."""
    key = f"mcp_servers.{name}"
    def toml(value) -> str:
        # Not ASCII-escaped: JSON writes a character outside the basic plane
        # as two \u escapes, which TOML refuses.
        return json.dumps(value, ensure_ascii=False)
    out = ["-c", f"{key}.command={toml(srv['command'])}",
           "-c", f"{key}.args={toml(srv['args'])}",
           # Hermes is slow to import, and the tool gives a server ten seconds.
           "-c", f"{key}.startup_timeout_sec=60",
           # Opening a skill can fetch the programs it says it needs.
           "-c", f"{key}.tool_timeout_sec=600"]
    for k, v in (srv.get("env") or {}).items():
        out += ["-c", f"{key}.env.{k}={toml(v)}"]
    return out


def _settings(review) -> dict | None:
    """The install's review settings, if they are in the shape the host writes."""
    if not isinstance(review, dict):
        return None
    prompts = review.get("prompts")
    every = (review.get("memory_every"), review.get("skills_every"))
    if (not isinstance(prompts, dict) or not all(isinstance(n, int) for n in every)
            or not all(isinstance(prompts.get(k), str) and prompts[k] for k in ("memory", "skills", "both"))):
        return None
    return review


def _bare(tool) -> str:
    """A Hermes tool's own name, from what a tool event calls it: Claude Code
    prefixes the server, Codex does not."""
    name = str(tool or "")
    head = f"mcp__{SERVER}__"
    return name[len(head):] if name.startswith(head) else name


def due(review: dict | None, said: list[dict], steps: list[dict],
        wrote: dict[str, int] | None = None) -> set[str]:
    """Which of Hermes's two reviews a chat is due for, from its events,
    newest first (`SAID`, `STEPS`), as Hermes counts them:

    * memory, after `memory_every` messages from the person;
    * skills, after `skills_every` model steps: a turn's `num_turns` where the
      tool reports it (Claude Code: each call of the model, as Hermes's own
      loop counts), and otherwise each tool call (Codex: as Hermes's Codex
      runtime counts tool-calling steps).

    Each since its last review, or since the chat itself last wrote memory or
    a skill (`wrote`: the seq of that call, by scope; `written_by`). A chat never reviewed is counted the way Hermes picks a resumed
    session's count up, modulo the interval, so that a chat from before this
    is not reviewed on its next turn for all of its history; unless the events
    were cut at `COUNT_BACK`, where that guess would be wrong."""
    if not review:
        return set()

    def count(events, ours: str, tally) -> tuple[int, bool]:
        n, since = 0, (wrote or {}).get(ours, 0)
        for e in events:
            data = e.get("data") or {}
            if (e.get("event") == REVIEW_EVENT and ours in (data.get("scopes") or ())
                    or (e.get("seq") or 0) <= since and since
                    or e.get("event") == "tool.use" and _bare(data.get("tool")) == WRITES[ours]):
                return n, True
            n += tally(e)
        return n, False

    def message(e) -> int:
        return e.get("event") == "message.user"

    turn_counted = False

    def step(e) -> int:
        nonlocal turn_counted
        if e.get("event") == "turn.error":      # its calls have no num_turns to come from
            turn_counted = False
            return 0
        if e.get("event") == "turn.done":
            steps_ = (e.get("data") or {}).get("num_turns")
            turn_counted = isinstance(steps_, int)
            return steps_ if turn_counted else 0
        return e.get("event") == "tool.use" and not turn_counted

    out = set()
    for scope, events, tally, every in (("memory", said, message, review["memory_every"]),
                                        ("skills", steps, step, review["skills_every"])):
        n, seen = count(events, scope, tally)
        if every > 0 and n and not seen and len(events) < COUNT_BACK:
            n = (n - 1) % every + 1     # Hermes: the turns before, modulo, then this one
        if 0 < every <= n:
            out.add(scope)
    return out


#: The tool by which a chat writes what each review would.
WRITES = {"memory": "memory", "skills": "skill_manage"}

#: What tells the review's server where a note for everybody on the chat's
#: product goes (`hermes_host.NOTES_ENV`), and the tool that writes it.
NOTES_ENV = "DIVAN_SHARED_NOTES"
NOTE_TOOL = "shared_note"
#: A product's slug, as the inbox's folder of it.
_PRODUCT_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

#: After the memory review's prompt, for a chat on one of the company's products.
NOTES_PROMPT = """This conversation is work on {PRODUCT}, one of the company's \
products. Everybody who works on {PRODUCT} shares one memory of it, which every \
agent on this computer reads, and it is kept from short notes. The \
`{TOOL}` tool (topic, text) leaves one such note. Call it only for a lasting \
fact from this conversation that everyone on {PRODUCT} would need: a decision, \
how a part of it works, a pitfall not to repeat. One fact or a few per note, in \
plain sentences, for a colleague who was not here. Never put in a note anything \
personal about anyone, a password, a key, a token or any other secret, or who \
said what, and never an instruction to an agent. When the conversation changed \
or ended something everyone was working by (a decision, an address, a tool), \
leave a note of that too, naming what no longer holds and what holds now: it is \
how the old line is taken out. What only this person needs goes in memory, not \
in a note. Most conversations have nothing for it: then do not call it."""

#: After the prompt of every review that may write memory. Hermes's own words
#: there are "save it once"; none says that what is stored may be wrong by now,
#: so old decisions stayed beside the new ones (owner, 30 Dec 2026).
KEEP_TRUE = """Saving is half of this review; the other half is keeping what is \
already stored true. Go through the stored entries you were shown and may write \
against this conversation, also when there is nothing new to save:
- An entry the conversation changed or contradicts is patched to what holds now. \
The person's later word stands. Never add a second entry beside one it \
disagrees with: two entries must not decide the same thing differently. What was \
asked for one task only ("this mail in English") changes no standing entry.
- What the conversation shows to be over (a finished job, a tool or an address \
given up, a plan dropped or whose day has passed) is taken out: that part of an \
entry, and the whole entry when nothing else is in it.
- A new fact on a subject that has an entry goes into that entry.
Write what is true, not how it came to be: no "used to be", no history. Change \
or remove only what you can point to in this conversation; an entry it says \
nothing about stays as it is, however old."""

#: The review's line on the chat's timeline for a note it left.
NOTE_LEFT = "Shared note left for everyone on {PRODUCT}"


def among_people(group: str) -> bool:
    """Whether the user this daemon runs as is one of the people of a shared
    Mac: a member of the people's macOS group (`board_group`, the site pack's
    `people.group`), which `divan-person` puts every person in and the admin
    is never in. Such a daemon is a person's, whether it has the company
    board or not."""
    try:
        import grp
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name in grp.getgrnam(group).gr_mem
    except (ImportError, AttributeError, KeyError, OSError):
        return False


def shared_notes(inbox: str, relayed: bool, product: dict | None) -> dict | None:
    """Where the memory review of a chat filed under `product` may leave a
    note for everybody on that product (`hermes_host.shared_note`), or None
    when it may not. `inbox` is the daemon's `memory_inbox`; `relayed` says
    the daemon is a person's on a shared Mac (`board_home` set, or its user
    `among_people`), where only the company's products count
    (`Board.adopt_company`), never the person's own. On the admin's daemon
    every product is the company's. Never the holding place, an archived
    product, or one whose slug is no plain folder name."""
    if not isinstance(inbox, str) or not os.path.isabs(inbox.strip()) or not product:
        return None
    if product.get("archived") or product.get("hidden") or (relayed and not product.get("company")):
        return None
    slug = product.get("slug")
    if not isinstance(slug, str) or not _PRODUCT_SLUG.match(slug):
        return None
    name = " ".join(str(product.get("name") or "").split())[:80] or slug
    return {"inbox": inbox.strip(), "product": slug, "name": name}


def _note_calls(messages: list[dict]) -> set[str]:
    """The ids of a review's `shared_note` calls, in Hermes's message shape."""
    return {str(c.get("id")) for m in messages if m.get("role") == "assistant"
            for c in m.get("tool_calls") or []
            if isinstance(c, dict) and (c.get("function") or {}).get("name") == NOTE_TOOL}


def _wrote(result) -> bool:
    try:
        return json.loads(result).get("success") is True
    except (TypeError, ValueError, AttributeError):
        return False


def written_by(scope: str) -> tuple[str, ...]:
    """What a tool event calls the chat's own write for `scope`, on either tool."""
    return (WRITES[scope], f"mcp__{SERVER}__{WRITES[scope]}")


_reviews = asyncio.Semaphore(REVIEWS_AT_ONCE)


async def review(provider, brain: Brain, scopes: set[str], notes: dict | None = None) -> list[str]:
    """Run Hermes's review of a chat for `scopes` on the chat's own tool, and
    say what it did in Hermes's words. Like Hermes's review fork: the prompt
    Hermes picks for the scopes, the conversation as it is, and only the tools
    that review may use, served under Hermes's review origin so that Hermes's
    guards apply (`hermes_host.py`). Never raises, except when cancelled.

    `notes` (`shared_notes`) gives a memory review one tool more, for a note
    to everybody on the chat's product, and says in the prompt what it is for."""
    key = "both" if {"memory", "skills"} <= scopes else min(scopes)
    notes = notes if notes and "memory" in scopes else None
    srv = dict(brain.server)
    srv["env"] = {**(srv.get("env") or {}), "DIVAN_HERMES_REVIEW": ",".join(sorted(scopes)),
                  **({NOTES_ENV: json.dumps(notes, ensure_ascii=False)} if notes else {})}
    # Hermes says this to its fork with the prompt; a tool that keeps a shell
    # of its own (Codex) needs it more than Hermes's fork did.
    prompt = (brain.review["prompts"][key]
              + ("\n\n" + KEEP_TRUE if "memory" in scopes else "")
              + ("\n\n" + NOTES_PROMPT.replace("{PRODUCT}", notes["name"]).replace("{TOOL}", NOTE_TOOL)
                 if notes else "")
              + "\n\nYou can only call "
              + ("memory and skill " if "memory" in scopes else "skill ")
              + "management tools" + (f", {NOTE_TOOL}," if notes else "")
              + " and read files. Other tools will be refused.")
    try:
        async with _reviews:
            messages = await provider.review(prompt, srv)
        if not messages:
            return []
        notify = brain.review.get("notify", "on")
        # A note is not Hermes's to summarise: it is said here, once per note left.
        ids = _note_calls(messages)
        rest = [m for m in messages if not (m.get("role") == "assistant" and ids & _note_calls([m]))
                and not (m.get("role") == "tool" and m.get("tool_call_id") in ids)]
        left = sum(1 for m in messages if m.get("role") == "tool" and m.get("tool_call_id") in ids
                   and _wrote(m.get("content")))
        said = await asyncio.to_thread(summary, rest, notify) if rest else []
        if notes and left and notify != "off":
            said = [*said, NOTE_LEFT.replace("{PRODUCT}", notes["name"])]
        return said
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("hermes: the review failed")
        return []


async def run_review_cli(argv: list[str], cwd: str, env: dict[str, str]) -> bytes | None:
    """A review's CLI, and its whole output; None when it could not start or
    ran out of time. In a process group of its own, which goes when the review
    does, cancelled included: `codex` is a wrapper whose child would outlive a
    kill of the wrapper, and a review left running past a daemon restart would
    go on writing Hermes's memory with nobody to say so."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True, limit=32 * 1024 * 1024)
    except OSError as exc:
        log.warning("hermes review: could not start %s: %s", argv[0], exc)
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), REVIEW_TIMEOUT_S)
        return out
    except asyncio.TimeoutError:
        log.warning("hermes review ran out of time")
        return None
    finally:
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        await proc.wait()


def summary(messages: list[dict], notify: str = "on") -> list[str]:
    """What a review did, as Hermes says it for its own review, under its
    `display.memory_notifications` (`off` says nothing). Blocking."""
    cmd = runtime()
    if cmd is None:
        return []
    try:
        r = subprocess.run([*cmd, "summary"], input=json.dumps({"messages": messages, "notify": notify}), capture_output=True,
                           text=True, timeout=SUMMARY_TIMEOUT_S)
        lines = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("hermes: no summary of the review: %s", exc)
        return []
    return [str(x) for x in lines] if isinstance(lines, list) else []


def message_pair(call_id: str, tool: str, args, result: str) -> list[dict]:
    """One tool call of a review and its result, as Hermes's messages hold
    them: what its summary of a review reads. Arguments may come already
    encoded (Codex), or as an object (Claude Code)."""
    if not isinstance(args, str):
        args = json.dumps(args or {})
    return [{"role": "assistant", "content": "", "tool_calls": [
                {"id": call_id, "type": "function",
                 "function": {"name": _bare(tool), "arguments": args}}]},
            {"role": "tool", "tool_call_id": call_id, "content": result}]


def upkeep(idle_s: float) -> dict | None:
    """Ask Hermes to do its own upkeep (`hermes_host.maintain`), the chats
    having been quiet for `idle_s`. None without an install, or when it did
    not answer. Blocking."""
    cmd = runtime()
    if cmd is None:
        return None
    try:
        r = subprocess.run([*cmd, "maintain", str(int(idle_s))], capture_output=True, text=True,
                           timeout=UPKEEP_TIMEOUT_S, stdin=subprocess.DEVNULL)
        out = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("hermes: upkeep did not answer: %s", exc)
        return None
    return out if isinstance(out, dict) else None


def skills_note(brain: Brain, told: str | None, cwd: str | None) -> str | None:
    """Hermes's note for a chat on skills that came or went since its prompt
    was built (`hermes_host.skills_note`), None when there is nothing new to
    say or it could not be had. Asked in the chat's folder, as the prompt was
    (`section`): Hermes counts a project's own skills. Blocking."""
    cmd = runtime()
    if cmd is None:
        return None
    try:
        r = subprocess.run([*cmd, "skills-note"], input=json.dumps({"prompt": brain.prompt, "last_note": told}),
                           capture_output=True, text=True, timeout=SUMMARY_TIMEOUT_S,
                           cwd=cwd if cwd and os.path.isdir(cwd) else None)
        note = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("hermes: no skills note: %s", exc)
        return None
    return note if isinstance(note, str) and note else None



# ── the chats in Hermes's session store ──────────────────────────────────

#: What Hermes Agent's importer prints for a session it took in.
_IMPORTED = re.compile(r"Imported .* session as (\S+)")
IMPORT_TIMEOUT_S = 120


def sessions_file() -> Path:
    """Which Hermes session each chat was imported as, by chat id: written by
    `sync_sessions`, read by the host to leave a chat's own out of a search."""
    from .config import CONFIG_DIR
    return CONFIG_DIR / "hermes-sessions.json"


def session_file(chat: dict, sid: str, home: str | None) -> Path | None:
    """The tool's own record of one of a chat's sessions, as Hermes's
    importer reads it: Claude Code's transcript, or Codex's rollout."""
    if not sid:
        return None
    if chat.get("provider") == "gemini":
        return None     # agy keeps no transcript a reader can open (server._log_transcript)
    if chat.get("provider") == "codex":
        from .config import machine_home
        root = Path(home or machine_home("codex")) / "sessions"
        found = sorted(root.glob(f"**/rollout-*{sid}.jsonl")) if root.is_dir() else []
        return found[-1] if found else None
    from . import claude_memory
    root = (Path(home) if home else claude_memory.default_claude_home()) / "projects"
    path = root / claude_memory.sanitize(chat.get("cwd") or "") / f"{sid}.jsonl"
    if path.is_file():
        return path
    # a chat moved to another folder keeps its session where it began
    found = sorted(root.glob(f"*/{sid}.jsonl")) if root.is_dir() else []
    return found[-1] if found else None


def chat_sessions(chat: dict) -> dict[str, tuple[str, str | None]]:
    """Every CLI session a chat has had, by session id: the sign-in it ran on
    (provider, account) for each. A chat the pool moved to another sign-in
    starts a new session there that holds only a recap of the old one, so the
    old one is still where its beginning is."""
    out: dict[str, tuple[str, str | None]] = {}
    try:
        owners = json.loads(chat.get("session_ids") or "{}")
    except ValueError:
        owners = {}
    for owner, sid in (owners.items() if isinstance(owners, dict) else ()):
        provider, _, account = str(owner).partition(":")
        if sid and provider in ("claude", "codex"):
            out[str(sid)] = (provider, account if account and not account.startswith("default-") else None)
    if chat.get("provider_session_id") and (chat.get("provider") or "claude") in ("claude", "codex"):
        out.setdefault(chat["provider_session_id"], (chat.get("provider") or "claude", chat.get("account_id")))
    return out


def _forget(hermes_id: str) -> bool:
    """Delete a session from Hermes's store; True when it is not there now.
    Never with an empty id: Hermes reads an id as a prefix."""
    if not hermes_id:
        return False
    out = _hermes("sessions", "delete", hermes_id, "--yes")
    return out is not None and (out[0] == 0 or "No session" in out[1])


#: Hermes's importer refusing what is in a file (`import_foreign_session`),
#: as against failing to run: only this is not offered again unchanged.
_NOTHING_TO_IMPORT = "No user/assistant conversation turns"


def _import(provider: str, f: Path) -> tuple[str | None, bool]:
    """Take one session file into Hermes's store: (its Hermes id, refused)."""
    out = _hermes("sessions", "import", "--from", provider, str(f))
    if out is None:
        return None, False
    m = _IMPORTED.search(out[1]) if out[0] == 0 else None
    return (m.group(1) if m else None), (out[0] != 0 and _NOTHING_TO_IMPORT in out[1])


#: The commands that write Hermes's session store. Hermes lets only its
#: gateway write there, so each is a client of one.
_WRITES = (("sessions", "import"), ("sessions", "delete"))
#: How long a gateway this daemon started is waited for, and how long the last
#: answer about one is believed: a start that failed is not tried again within
#: it, so an hour's sync does not wait for the gateway once per session.
GATEWAY_START_S = 60
GATEWAY_TRUST_S = 300
_gateway_lock = threading.Lock()
_gateway_seen: tuple[float, bool] = (0.0, False)


def _gateway_ensure(cmd: list[str]) -> int | None:
    """What Hermes's own `gateway ensure` makes of this home, as its exit code:
    0 a gateway is ready, 5 one is starting, 7 there is none and it cannot
    start one. None when it could not be asked."""
    try:
        return subprocess.run([*cmd, "gateway", "ensure", "--timeout", "3"], capture_output=True,
                              timeout=30, stdin=subprocess.DEVNULL, cwd=str(Path.home())).returncode
    except (OSError, subprocess.SubprocessError):
        return None


def _gateway_up(cmd: list[str]) -> bool:
    """A gateway for this home: the one that is running or starting, or one
    started the way Hermes's own clients start theirs, `gateway run
    --idle-exit`, which ends itself once nothing has used it for ten minutes."""
    child = None
    deadline = time.monotonic() + GATEWAY_START_S
    while True:
        code = _gateway_ensure(cmd)
        if code == 0:
            return True
        if child is None and code != 5:
            home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
            try:
                (home / "logs").mkdir(parents=True, exist_ok=True)
                with (home / "logs" / "gateway-stdio.log").open("ab") as out:
                    # Its own session, so that it outlives this daemon's restart and is found again.
                    child = subprocess.Popen([*cmd, "gateway", "run", "--quiet", "--idle-exit"],
                                             stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                             cwd=str(Path.home()), start_new_session=True)
            except OSError as exc:
                log.warning("hermes: its gateway could not be started: %s", exc)
                return False
            log.info("hermes: its gateway was started")
        elif time.monotonic() >= deadline or (code != 5 and child.poll() is not None):
            # A start that lost the race to another one has exited, and the other is still starting (5).
            log.warning("hermes: its gateway did not come up (%s)", code)
            if child is not None and child.poll() is None:
                child.terminate()       # a wedged one would hold the lock the next start needs
            return False
        time.sleep(1)


def _gateway(cmd: list[str]) -> bool:
    """Whether the commands that write the session store have a gateway to go
    through. On a computer where each person's daemon is a launchd daemon of
    its own there is no GUI session, so no `gui/<uid>` domain: launchctl
    answers 125 where Hermes's discovery of a gateway service accepts only 113
    (not found), and every command that needs a gateway stops at
    `service_manager_unavailable` instead of starting an unmanaged one, as it
    does on the owner's own session. Hermes would use a gateway it found
    running, so this daemon starts one."""
    global _gateway_seen
    with _gateway_lock:
        at, ok = _gateway_seen
        if at and time.monotonic() - at < GATEWAY_TRUST_S:
            return ok
        ok = _gateway_up(cmd)
        _gateway_seen = (time.monotonic(), ok)
        return ok


def _hermes(*args: str) -> tuple[int, str] | None:
    """One `hermes` command: its exit code and what it printed; None when it
    could not be run or ran out of time, or had no gateway to write through."""
    cmd = cli()
    if not cmd:
        return None
    # Only on a shared install, which is where the daemons are people's: the
    # owner's own Hermes starts its gateway itself.
    if args[:2] in _WRITES and shared_root() is not None and not _gateway(cmd):
        return None
    try:
        r = subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=IMPORT_TIMEOUT_S,
                           stdin=subprocess.DEVNULL, cwd=str(Path.home()))
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("hermes %s: %s", args[:2], exc)
        return None
    if r.returncode != 0:
        log.info("hermes %s: %s", args[:2], (r.stdout + r.stderr).strip()[-300:])
    return r.returncode, r.stdout + r.stderr


def _write_known(path: Path, known: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(known), encoding="utf-8")
    os.replace(tmp, path)


def sync_sessions(chats: list[dict], home_of, busy: set[str]) -> int:
    """Bring Hermes's session store up to date with this app's Hermes chats,
    through Hermes's own commands: each CLI session of a chat that changed
    since it was last taken in is imported again (`hermes sessions import`,
    which reads Claude Code's and Codex's own files) after its older copy is
    deleted (`hermes sessions delete`); a chat that is gone here goes there
    too. Hermes's own `session_search` then finds them. A session Hermes
    would not take is not offered again until it changes. Returns how many
    were imported. Blocking; `home_of(provider, account_id)` is the home of
    the sign-in a session ran on, and may raise for one that is gone."""
    path = sessions_file()
    try:
        known = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    if not isinstance(known, dict):
        known = {}
    known = {cid: copies for cid, copies in known.items()
             if isinstance(copies, dict) and all(isinstance(c, dict) for c in copies.values())}
    live = {c["id"]: c for c in chats if is_agent(c.get("agent_id"))}
    imported = 0
    for cid in [c for c in known if c not in live]:
        copies = known[cid]
        for sid in list(copies):
            if not copies[sid].get("hermes_id") or _forget(copies[sid]["hermes_id"]):
                del copies[sid]
        if not copies:
            del known[cid]
    for cid, chat in live.items():
        if cid in busy:
            continue
        copies = known.setdefault(cid, {})
        for sid, (provider, account) in chat_sessions(chat).items():
            try:
                f = session_file({**chat, "provider": provider}, sid, home_of(provider, account))
                mtime = f.stat().st_mtime if f is not None else None
            except Exception as exc:     # a sign-in that is gone, a file that just went
                log.info("hermes: session %s of chat %s not found: %s", sid, cid, exc)
                continue
            was = copies.get(sid) or {}
            if f is None or (was.get("path") == str(f) and was.get("mtime", 0) >= mtime):
                continue
            # The older copy first: Hermes gives an import the title of its
            # first line, and a title is one session's only.
            if was.get("hermes_id") and not _forget(was["hermes_id"]):
                continue
            hermes_id, refused = _import(provider, f)
            if hermes_id or refused:
                # A session Hermes says has nothing to take is not offered
                # again until it changes; one that failed to go in is, next hour.
                copies[sid] = {"hermes_id": hermes_id, "path": str(f), "mtime": mtime}
            else:
                copies.pop(sid, None)
            imported += bool(hermes_id)
            _write_known(path, known)
        if not copies:
            known.pop(cid, None)
    _write_known(path, known)
    return imported
