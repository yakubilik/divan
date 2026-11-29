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

What this is not: the loop is still Claude Code's or Codex's. Hermes's own
model loop, its session search, its review after a session and its curator are
not part of a chat here.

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

import json
import logging
import os
import shutil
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
MEMORY_NOTE = (" A memory folder the tool you run in keeps for itself is seen only by that "
               "tool: what has to hold whichever model answers goes into Hermes's memory.")


@dataclass(frozen=True)
class Brain:
    """What a Hermes chat is started with."""
    prompt: str
    server: dict


def is_agent(agent_id: str | None) -> bool:
    """Whether a chat's agent is the Hermes one, in whichever scope it was
    found (`user:hermes`, `account:hermes`)."""
    return bool(agent_id) and agent_id.rsplit(":", 1)[-1] == "hermes"


def launcher() -> str | None:
    """The `hermes` command, also where a service's short PATH does not reach.
    Hermes's installer puts it in `~/.local/bin`; the others are where a
    package manager would."""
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
    return [line[0], "-I", "-c", boot, str(HOST)]


def server(chat_id: str | None, cmd: list[str]) -> dict:
    """The stdio MCP server, as both tools take one."""
    env = {"DIVAN_CHAT_ID": chat_id} if chat_id else {}
    # A home the daemon was pointed at is the one the prompt was read from; a
    # tool that does not pass its whole environment on must not fall back to
    # the default one for the tools.
    if os.environ.get("HERMES_HOME"):
        env["HERMES_HOME"] = os.environ["HERMES_HOME"]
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
    parts = [head, data.get("guidance"), *memory, data.get("skills")]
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
        return Brain(prompt=compose(data), server=server(chat_id, cmd))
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
