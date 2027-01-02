"""A chat is named after what it turned out to be about.

The first message is a poor name. Often it is a greeting, or "test", or the
name of the agent the chat was opened with; the thing the chat is for arrives
two or three messages in. A list of chats named after their first lines is a
list nobody can find anything in.

So the title is asked for again as the chat goes on: after the first turn,
and at a few later points in case the purpose only showed up then, or moved.
Not every turn — a name that keeps changing is as hard to find as one that
says nothing. A title a person typed is theirs and is never touched.

The asking is one short call on the chat's provider and account: Haiku for
Claude, the selected model for Codex. Project instructions and tools are left out.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
from pathlib import Path
import tomllib

from . import tools
from .config import private_tmp
from .processes import owned

log = logging.getLogger("rac.naming")

# How many messages the person has sent when the name is looked at again.
CHECKPOINTS = (1, 3, 6, 12, 25)
MODEL = "haiku"
TIMEOUT_S = 45
TITLE_WORDS = 8
UNCLEAR = "UNCLEAR"

# What the model is shown of each message. A title needs the gist of what was
# asked, not the stack trace pasted under it.
_USER_CHARS = 400
_REPLY_CHARS = 500
_FIRST, _LAST = 3, 5

SYSTEM = f"""You name conversations for the sidebar of a chat app.

You are given what a person said to a coding assistant, oldest first, and the \
title the conversation has now. Answer with one line and nothing else: a title \
of three to six words that says what this conversation is for — the task or \
the subject — concretely enough to tell it apart from the same person's other \
conversations about the same project.

Rules:
- Write the title in the language the person writes in.
- No project name, no assistant or agent name, no quotes, no full stop, no emoji.
- Name the goal, not the first step and not the latest small request.
- If the current title already says it, answer with the current title unchanged.
- If the messages do not yet say what the conversation is for (a greeting, a \
test, "continue"), answer exactly {UNCLEAR}."""


def due(said: int, named_at: int) -> bool:
    """Whether a checkpoint was passed since the name was last looked at."""
    return any(named_at < c <= said for c in CHECKPOINTS)


def _cut(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n].rstrip() + "…"


def brief(events: list[dict], current: str, project: str | None = None) -> str:
    """What the model reads: how the chat began, where it is now, its title.

    `events` are the chat's `message.user` and `message.assistant` events,
    oldest first. The opening messages are where a purpose is usually stated
    and the latest ones are where it has moved to, so the middle of a long
    chat is left out.
    """
    said = [e["data"].get("text") or "" for e in events if e["event"] == "message.user"]
    said = [t for t in said if t.strip()]
    replies = [e["data"].get("text") or "" for e in events if e["event"] == "message.assistant"]
    kept = said if len(said) <= _FIRST + _LAST else said[:_FIRST] + ["[…]"] + said[-_LAST:]
    lines = [f"Current title: {current}"]
    if project:
        # It is drawn in front of the title already; said twice it is the
        # half of the row that gets read.
        lines.append(f"Project, to be left out of the title: {project}")
    lines += ["", "The person said:"]
    lines += [f"- {t if t == '[…]' else _cut(t, _USER_CHARS)}" for t in kept]
    if replies:
        lines += ["", "The assistant's latest reply:", _cut(replies[-1], _REPLY_CHARS)]
    return "\n".join(lines)


def parse(answer: str) -> str | None:
    """The title in the model's answer, or None where it gave none worth using."""
    for line in (answer or "").splitlines():
        line = line.strip().strip("\"'“”‘’`*#").strip().rstrip(".").strip()
        if not line:
            continue
        if line.upper().startswith(UNCLEAR) or len(line.split()) > TITLE_WORDS:
            return None
        return line
    return None


async def ask(text: str, env: dict[str, str], *, provider: str = "claude", model: str | None = None) -> str | None:
    """Ask the model for a title. None on any failure: a chat keeps the name
    it has, and nothing about a turn depends on this."""
    answer = await call(text, SYSTEM, env, provider=provider, model=model)
    return parse(answer) if answer is not None else None


async def call(text: str, system: str, env: dict[str, str], *,
               provider: str = "claude", model: str | None = None) -> str | None:
    """One short question on the selected provider. None on any failure,
    never a fallback to another provider. `recap` asks through here too."""
    if provider not in ("claude", "codex"):
        return None
    cli = await tools.find_cli_async(provider)
    if not cli:
        return None
    # An empty folder to run in: a project's CLAUDE.md is no part of the
    # question, nor a file another user left in a folder above it.
    with tempfile.TemporaryDirectory(prefix="rac-name-", dir=private_tmp(), ignore_cleanup_errors=True) as cwd:
        if provider == "codex":
            # Keep the selected login, but load neither project instructions
            # nor any of its MCP servers for a sidebar label. Config overrides
            # merge tables, so disable each account server explicitly.
            home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
            try:
                servers = tomllib.loads((home / "config.toml").read_text()).get("mcp_servers", {})
            except (OSError, ValueError):
                servers = {}
            if any(not re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in servers):
                return None
            from .providers.codex import PLUGIN_OVERRIDES
            argv = [cli, "exec", "--ephemeral", "--json", "--skip-git-repo-check",
                    "--sandbox", "read-only", "-c", 'approval_policy="never"',
                    "-c", 'model_reasoning_effort="low"',
                    "-c", "features.shell_tool=false", "-c", "features.memories=false",
                    "-c", "developer_instructions=" + json.dumps(system),
                    *PLUGIN_OVERRIDES,
                    *[arg for name in servers for arg in ("-c", f"mcp_servers.{name}.enabled=false")],
                    *(["--model", model] if model else []), "-"]
        else:
            argv = [cli, "-p", "--model", MODEL, "--output-format", "json",
                    "--system-prompt", system, "--setting-sources", "", "--strict-mcp-config",
                    "--tools", "", "--disable-slash-commands", "--no-session-persistence"]
        try:
            async with owned(
                *argv,
                # No thinking: it is a one-line answer, and thought about it
                # takes eighteen seconds instead of two.
                cwd=cwd, env=({**env, "MAX_THINKING_TOKENS": "0"} if provider == "claude"
                              else {k: v for k, v in env.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}),
                # The question goes in on stdin, never as an argument: it
                # quotes the chat or the meeting, and anyone on this computer
                # reads a program's arguments with `ps`.
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL) as proc:
                out, _ = await asyncio.wait_for(proc.communicate(text.encode("utf-8")), TIMEOUT_S)
        except OSError as exc:
            log.info("naming: could not start the CLI: %s", exc)
            return None
        except asyncio.TimeoutError:
            return None
    if proc.returncode != 0:
        return None
    if provider == "codex":
        replies = []
        for line in out.decode("utf-8", "replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") in ("error", "turn.failed"):
                return None
            item = event.get("item") or {}
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                replies.append(item.get("text") or "")
        return replies[-1] if replies else None
    try:
        reply = json.loads(out.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(reply, dict) or reply.get("is_error"):
        return None
    return str(reply.get("result") or "")
