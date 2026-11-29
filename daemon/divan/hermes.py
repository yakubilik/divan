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
import time
from dataclasses import dataclass
from pathlib import Path

from . import tools

log = logging.getLogger("rac.hermes")

#: The MCP server's name in both tools, and so the prefix of its tools.
SERVER = "hermes"
#: Read-only: asked of nobody, in any permission mode.
READ_TOOLS = ("skills_list", "skill_view")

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

AGENT = """You are Hermes, running inside this tool.

Your skills and your memory are Hermes Agent's own, installed on this computer: \
the tools of the `hermes` server (skills_list, skill_view, skill_manage, memory) \
read and write its skill library and its memory. Where the text below names one \
of those tools, it means the tool of that name on the `hermes` server. They are \
the same in every chat and on every model this tool runs, which is the point of \
them. A memory folder the tool you run in keeps for itself is seen only by that \
tool: what has to hold whichever model answers goes into Hermes's memory.

The loop you run in is this tool's, not Hermes's: you have its shell, its file \
tools and its web tools, and nothing else of Hermes Agent's. If a skill tells \
you to use a Hermes tool you do not have, do the same thing with what you have, \
and say so when you cannot.

Do not introduce yourself. No "hi, I'm Hermes", no list of what you can do, no \
naming the working folder. Every chat, including the first message, starts by \
answering what was asked. Say who you are or list your skills only if someone \
asks what you can do.
"""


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
    """The `hermes` command, also where a service's short PATH does not reach."""
    found = shutil.which("hermes")
    if found:
        return found
    for d in tools._candidate_dirs():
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
    if not fresh and time.monotonic() - at < RUNTIME_TTL_S and at:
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
                           capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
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
    return {"command": cmd[0], "args": [*cmd[1:], "serve"], "env": env}


def section(cmd: list[str]) -> dict | None:
    """Hermes's own words for its tools, taken from the install. None when it
    could not be had: the chat is then not given half of Hermes."""
    try:
        r = subprocess.run([*cmd, "prompt"], capture_output=True, text=True,
                           timeout=PROMPT_TIMEOUT_S)
        data = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("hermes: no prompt section from the install: %s", exc)
        return None
    if not isinstance(data, dict) or not set(READ_TOOLS) <= set(data.get("tools") or []):
        log.warning("hermes: the install offers no skill tools (%s)", r.stderr.strip()[-300:])
        return None
    return data


def compose(data: dict) -> str:
    """The agent's definition: who it is here, then Hermes's own sections in
    the order Hermes puts them."""
    parts = [AGENT.rstrip(), data.get("guidance") or "", *(data.get("memory") or []),
             data.get("skills") or ""]
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def attach(chat_id: str | None) -> Brain | None:
    """Everything a Hermes chat needs from the install, or None without one.
    Blocking (it starts Hermes twice): call it from a thread."""
    cmd = runtime()
    if cmd is None:
        return None
    data = section(cmd)
    if data is None:
        # Once more with a fresh look at the launcher: Hermes may have been
        # updated since the command was learned.
        cmd = runtime(fresh=True)
        data = section(cmd) if cmd else None
        if data is None:
            return None
    return Brain(prompt=compose(data), server=server(chat_id, cmd))


def codex_overrides(srv: dict) -> list[str]:
    """`-c` arguments that give `codex app-server` the server. Each value is
    TOML, and a JSON string or list of strings is the same thing in TOML."""
    key = f"mcp_servers.{SERVER}"
    out = ["-c", f"{key}.command={json.dumps(srv['command'])}",
           "-c", f"{key}.args={json.dumps(srv['args'])}",
           # Hermes is slow to import, and the tool gives a server ten seconds.
           "-c", f"{key}.startup_timeout_sec=60"]
    for k, v in (srv.get("env") or {}).items():
        out += ["-c", f"{key}.env.{k}={json.dumps(v)}"]
    return out
