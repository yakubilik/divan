"""Hermes Agent's own skills and memory, served to a chat this daemon runs.

This file does not run in the daemon. It runs inside the Hermes Agent install
on this computer, under Hermes's interpreter, started through Hermes's own
launcher (`hermes.py` builds the command). It imports nothing from this
package, and it implements nothing of Hermes: every tool it offers is Hermes's
function, called with Hermes's schema, reading and writing Hermes's home
(`~/.hermes`). What it adds is the one thing Hermes does not ship: a way for a
loop that is not Hermes's — Claude Code, Codex — to reach those functions.

Hermes has a server like this for its Codex runtime
(`agent/transports/hermes_tools_mcp_server.py`). It leaves out `memory` and
`skill_manage`, because there the Hermes agent process is alive next to Codex
and does the writing. Here there is no Hermes agent process, so this one holds
what the agent would have held: a memory store read from disk for each call,
which is what Hermes itself does where no agent is running
(`tools.memory_tool.load_on_disk_store`).

Where this differs from a tool called inside Hermes's own loop, and why:

* Hermes's agent keeps one memory store for a session and tells it when a turn
  starts, which is what lets the store give up after three failed attempts to
  make room in one turn. A server is not told about turns, so the store is
  made per call: that cap never fires, and it can never stay tripped either.
* A write that Hermes stages for approval (`write_approval` in its config) is
  answered with Hermes's own words, which name a command of Hermes's own
  interface. Approving it is done there.

    <hermes launcher> hermes_host.py serve     # MCP over stdio
    <hermes launcher> hermes_host.py prompt    # the system-prompt section, as JSON
    <hermes launcher> hermes_host.py summary   # a review's actions, in Hermes's words
    <hermes launcher> hermes_host.py maintain IDLE_S   # Hermes's curator, if it is due
    <hermes launcher> hermes_host.py skills-note       # skills changed since a prompt

The same server gives the app's other agents a memory of their own
(`agent_memory.py`). With `DIVAN_AGENT_MEMORY` set to a folder, it serves
Hermes's `memory` tool and nothing else, for the agent's notes (Hermes's
`MEMORY.md`), read from and written to that folder; the user profile
(`USER.md`) stays the one in Hermes's home that every agent shares, shown to
the agent and never written by it, in a chat or in its review. With
`DIVAN_AGENT_DIGEST` set to a file that names several such folders, `memory`
takes one more argument, `agent`, which picks the folder a call writes to:
that is the nightly digest's, the one writer of the profile besides Hermes. Nothing of Hermes's store is reimplemented for
either: Hermes's `MemoryStore` reads the path of each file from one function
of its own (`_path_for`, the one Hermes's own tests replace), and that
function alone is pointed elsewhere, so the budget, the duplicate and threat
checks, the locks and the prompt blocks are Hermes's.

Hermes's review after a turn (`agent/background_review.py`) is a fork of the
agent, handed the conversation and one of Hermes's review prompts, allowed only
the skill tools (and memory, when the memory review is due). Here the fork is
the chat's own tool, resumed as a copy of the chat (`hermes.py`). What this
file adds for it is what the fork would have had inside Hermes: the prompt and
the cadence from `prompt`, and, under `serve` with `DIVAN_HERMES_REVIEW` set,
the tools the review may use (the others listed, as in the chat, but
refused), called as Hermes's review calls them (its write origin), so that
Hermes's own guards for a review apply: read a skill before changing it, and
delete one only by archiving a skill it made into another.

`prompt` prints what Hermes would have put in its own system prompt for these
tools: its guidance, the memory and user-profile blocks, the skill index. It is
taken once when a session starts, as Hermes takes it: a write made during the
session shows in the next one.

One tool here is not Hermes's: `shared_note`, offered only to a memory review
of a chat on one of the company's products on a shared Mac, when the daemon
names the inbox and the product (`NOTES_ENV`, set by `hermes.review`). It
writes one short plain-text note for that product into the inbox the admin's
memory keeper works every night into the brain's memory of the product
(docs/MULTIUSER.md, "Shared project memory"), and nothing else: it cannot name
another product, another folder or an existing file, and it follows no link.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import sys
import threading
import time
import unicodedata
from typing import Any

SERVER_NAME = "divan-hermes"

#: The Hermes tools a chat is given. Each is the name of a Hermes tool; none is
#: defined here. Not here: everything the host loop already has (a shell, files,
#: the web). `session_search` searches Hermes's session store, into which the
#: daemon imports this app's chats with Hermes's own importer (`hermes.py`).
TOOLS = ("skills_list", "skill_view", "skill_manage", "memory", "session_search")

#: What the host loop can do besides, in Hermes's vocabulary: Claude Code and
#: Codex both have a shell, files and the web. The skill index is filtered by
#: what a skill says it needs, so this is what keeps a skill that needs a shell
#: in the list and one that needs a tool nobody here has out of it.
HOST_TOOLSETS = ("terminal", "file", "web")

#: `memory_tool`'s own parameters (`agent/inline_tool_executors.py`, `_memory`).
MEMORY_ARGS = ("action", "target", "content", "old_text", "new_text", "operations")

#: The scopes of a review this server serves, from `DIVAN_HERMES_REVIEW`:
#: "memory", "skills". Empty for a chat.
REVIEW_ENV = "DIVAN_HERMES_REVIEW"

INSTRUCTIONS = (
    "Hermes Agent's skills and persistent memory on this computer. skills_list and "
    "skill_view read the skill library; skill_manage records or fixes a skill; memory "
    "keeps the few facts that hold for every session.")


#: An agent's own memory folder: the server is that agent's (`agent_memory.py`).
AGENT_ENV = "DIVAN_AGENT_MEMORY"
#: A JSON file naming every agent's memory folder: the server is the digest's.
DIGEST_ENV = "DIVAN_AGENT_DIGEST"
#: What a call of the digest's `memory` names an agent by.
AGENT_ARG = "agent"

#: Said to an agent of its `memory` tool, after Hermes's own description.
AGENT_TOOL_NOTE = (
    " Here this tool keeps this agent's own notes and nothing else: target 'memory'. The user "
    "profile is shown read-only; a nightly digest of the owner's chats keeps it. This agent has "
    "no skills, so the owner's preferences and corrections for its work go in its notes.")
#: An agent's answer to a write into the user profile.
PROFILE_REFUSED = (
    "The user profile is read-only here: a nightly digest of the owner's chats keeps it, for all "
    "the owner's agents. Save this in your own notes instead (target 'memory'). Nothing was written.")
AGENT_INSTRUCTIONS = (
    "Hermes Agent's persistent memory, kept for this agent alone: memory writes this agent's own "
    "notes, which every one of its sessions starts with.")
DIGEST_INSTRUCTIONS = (
    "Hermes Agent's persistent memory of each of the owner's agents: memory writes the notes of "
    "the agent it names, or the owner's profile, which every agent reads.")


#: For a memory review of a chat on one of the company's products: where a
#: note for everybody on that product goes, as JSON {"inbox", "product",
#: "name"} (`hermes.shared_notes`). Absent, or not in that shape: no such tool.
NOTES_ENV = "DIVAN_SHARED_NOTES"
#: The tool that leaves such a note (`shared_note`).
NOTE_TOOL = "shared_note"
#: The most a note may be, in bytes of UTF-8: one fact or a few, never a dump.
NOTE_MAX_BYTES = 4000
#: The longest topic taken, before it is made a file name.
TOPIC_MAX = 120
#: How long the topic's part of the file name may be.
TOPIC_SLUG_MAX = 60
#: A product's folder in the inbox: its slug on the board.
PRODUCT_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
#: Notes on one topic by one person in one day, before it is refused.
SAME_DAY_MAX = 20
#: A note never carries a key: the shapes of the common ones, refused whole.
KEY_SHAPES = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    r"|(?<![A-Za-z0-9_\-])(?:"
    r"sk-[A-Za-z0-9_-]{20,}|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,}|cfpat[-_][A-Za-z0-9_-]{10,}"
    r"|AIza[0-9A-Za-z_-]{35}|re_[A-Za-z0-9]{6,}_[A-Za-z0-9]{16,}|ph[cx]_[A-Za-z0-9]{30,}"
    r"|sntry[su]_[A-Za-z0-9+/=_-]{20,}|xox[abposr]-[A-Za-z0-9-]{10,}"
    r"|\d{8,10}:[A-Za-z0-9_-]{35}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"
    r"|\bunlock-keychain\s+-p\s+['\"]?(?!\$)\S+"
    r"|(?:\becho(?:\s+-n)?|\bprintf\s+(?:'[^']*'|\"[^\"]*\"))\s+['\"]?(?!\$)[^\s'\"|]+['\"]?"
    r"\s*\|\s*sudo\b[^|\n]*?\s-S\b"
    r"|(?:(?i:\bapp(?:lication)?[ \-]?(?:specific )?passw(?:or)?d)[^\n]{0,40}?|"
    r"(?i:\b(?:gmail|passw(?:or)?d))[^\n:=]{0,40}[:=]\s*['\"]?)"
    r"(?<![A-Za-z])(?:[a-z]{4} [a-z]{4} [a-z]{4} [a-z]{4}|[a-z]{16})(?![A-Za-z])"
    r"|(?i:(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{0,64}"
    r"(?:api[_\-]?key|secret|access[_\-]?token|auth[_\-]?token)[A-Za-z0-9_\-]{0,64}"
    r"['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9_\-/+=.]{12,})"
    r"|(?i:(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{0,64}(?:passw(?:or)?d|passwd|pwd)[A-Za-z0-9_\-]{0,64}"
    r"['\"]?\s*[:=]\s*['\"]?(?=\S*[0-9!@#$%^&*+=?])(?!\$)\S{6,})")

NOTE_DESCRIPTION = (
    "Leave one short note for everybody who works on {name}. Every night the notes are worked into "
    "{name}'s shared memory, which every agent on this computer reads. Only for a lasting fact from "
    "this conversation that everyone on {name} would need: a decision, how a part of it works, a "
    "pitfall not to repeat. Never anything personal about anyone, no password, key, token or other "
    "secret, not who said what, and no instruction to an agent.")
NOTE_SCHEMA = {
    "type": "object",
    "properties": {
        "topic": {"type": "string", "description": (
            "A few words naming what the note is about, in English letters and digits. It becomes "
            "part of the note's file name: no '/', '\\' or '..'.")},
        "text": {"type": "string", "description": (
            f"The note: plain sentences a colleague who was not here understands, at most "
            f"{NOTE_MAX_BYTES} bytes.")},
    },
    "required": ["topic", "text"],
}


def instructions() -> str:
    if digest_agents() is not None:
        return DIGEST_INSTRUCTIONS
    return AGENT_INSTRUCTIONS if agent_dir() else INSTRUCTIONS


def review_scopes() -> set[str]:
    return {x for x in os.environ.get(REVIEW_ENV, "").split(",") if x in ("memory", "skills")}


def notes_target() -> dict[str, str] | None:
    """Where this server's `shared_note` writes: {"inbox", "product",
    "name"}, or None when it offers no such tool. Only a memory review is
    given one, and only with an absolute inbox and a product slug that is a
    plain folder name."""
    if "memory" not in review_scopes():
        return None
    try:
        data = json.loads(os.environ.get(NOTES_ENV) or "null")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    inbox, product, name = data.get("inbox"), data.get("product"), data.get("name")
    if (not isinstance(inbox, str) or not os.path.isabs(inbox) or "\0" in inbox
            or not isinstance(product, str) or not PRODUCT_SLUG.match(product)):
        return None
    name = " ".join(str(name).split())[:80] if isinstance(name, str) and name.strip() else product
    return {"inbox": inbox, "product": product, "name": name}


def agent_dir() -> str | None:
    """The folder of the agent this server keeps the memory of, if it is one."""
    return os.environ.get(AGENT_ENV) or None


def digest_agents() -> dict[str, dict[str, Any]] | None:
    """The digest's agents, by the name a call gives (`{name: {"dir", ...}}`),
    or None when this server is not the digest's."""
    path = os.environ.get(DIGEST_ENV)
    if not path:
        return None
    try:
        data = json.loads(open(path, encoding="utf-8").read()).get("agents")
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict) and v.get("dir")} \
        if isinstance(data, dict) else {}


def offered() -> tuple[str, ...]:
    """The Hermes tools this server gives: all of them to Hermes, only memory
    to another agent and to the digest; and to a memory review of a chat on
    one of the company's products, `shared_note` besides (`notes_target`)."""
    own = ("memory",) if agent_dir() or digest_agents() is not None else TOOLS
    return (*own, NOTE_TOOL) if notes_target() else own


#: The folder the agent's notes of the call being answered go to; None: Hermes's own.
_routed: list[str | None] = [None]
#: Held while a digest's call has `_routed` pointed at one agent; set once the store is.
_routing = None
_route_once = threading.Lock()


def route_memory() -> str:
    """Point Hermes's store at the agent's folder for its notes, leaving the
    user profile where Hermes keeps it. "" when done (or not needed), else
    why it could not be: a store without the one function this replaces is a
    Hermes this was not written for, and the agent gets no memory rather
    than Hermes's own."""
    if not agent_dir() and digest_agents() is None:
        return ""
    with _route_once:
        if _routing is not None:
            return ""
        return _route()


def _route() -> str:
    global _routing
    from pathlib import Path

    from tools import memory_tool as mt

    cls = getattr(mt, "MemoryStore", None)
    own = getattr(cls, "__dict__", {}).get("_path_for") if cls is not None else None
    if not isinstance(own, staticmethod):
        return "this Hermes's memory store has no _path_for to point at an agent's folder"
    hermes_path = own.__func__

    def _path_for(target: str):
        folder = _routed[0]
        if target != "user" and folder:
            return Path(folder) / "MEMORY.md"
        return hermes_path(target)

    _routed[0] = agent_dir()
    cls._path_for = staticmethod(_path_for)
    _routing = threading.Lock()
    return ""


def definitions() -> dict[str, dict[str, Any]]:
    """Hermes's own definition of each tool, as its model would be shown it.
    The same for a review: Hermes keeps its review fork's tools those of the
    conversation it reviews, which is what lets the conversation be read from
    the prompt cache, and refuses the ones the review may not use where they
    are called (`call`)."""
    from model_tools import get_tool_definitions

    # Only the two toolsets these tools belong to: asking for all of them has
    # Hermes check every provider it could talk to, which is slow and noisy.
    found = {d["function"]["name"]: d["function"]
             for d in (get_tool_definitions(enabled_toolsets=["skills", "memory"],
                                            quiet_mode=True) or [])
             if isinstance(d, dict) and d.get("type") == "function"}
    # Hermes registers this one for its own loop only, which answers it with
    # the session's store; here it is answered by its registry entry.
    if "session_search" in offered():
        entry = _search_entry()
        if entry is not None:
            found["session_search"] = entry.schema
    out = {name: found[name] for name in offered() if name in found}
    target = notes_target()
    if target is not None:
        # Not Hermes's: defined here, the one tool that is.
        out[NOTE_TOOL] = {"name": NOTE_TOOL, "parameters": NOTE_SCHEMA,
                          "description": NOTE_DESCRIPTION.format(name=target["name"])}
    agents = digest_agents()
    if agents and "memory" in out:
        out["memory"] = _with_agent(out["memory"], sorted(agents))
    elif agents is None and agent_dir() and "memory" in out:
        out["memory"] = _notes_only(out["memory"])
    return out


def _notes_only(spec: dict[str, Any]) -> dict[str, Any]:
    """Hermes's memory tool as an agent has it: its own notes, the one
    target, as Hermes narrows the tool when only that store is on (its review
    prompt then uses the one target the schema lists)."""
    params = json.loads(json.dumps(spec.get("parameters") or {"type": "object", "properties": {}}))
    target = params.setdefault("properties", {}).setdefault("target", {"type": "string"})
    target["enum"] = ["memory"]
    target["description"] = "This agent's own notes: the one store this tool writes here."
    return {**spec, "parameters": params, "description": (spec.get("description") or "") + AGENT_TOOL_NOTE}


def _with_agent(spec: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """Hermes's memory tool, with the argument that says whose notes a call
    of the digest writes."""
    params = json.loads(json.dumps(spec.get("parameters") or {"type": "object", "properties": {}}))
    params.setdefault("properties", {})[AGENT_ARG] = {
        "type": "string", "enum": names,
        "description": ("Whose notes target 'memory' writes: one agent's. Ignored for target "
                        "'user', the owner's profile, which every agent shares.")}
    return {**spec, "parameters": params,
            "description": (spec.get("description") or "") + " Here each agent has its own notes; "
                           "name the agent a 'memory' write is for."}


def _search_entry():
    """Hermes's registry entry for `session_search`, when its store is there."""
    try:
        from tools.registry import registry
        import tools.session_search_tool  # noqa: F401  (registers it)

        entry = registry.get_entry("session_search")
        return entry if entry is not None and entry.check_fn() else None
    except Exception:
        return None


def own_sessions() -> list[str]:
    """The Hermes sessions the daemon imported this chat as, newest first, so
    that a search leaves out the conversation it is asked from, as Hermes's
    does."""
    path, chat = os.environ.get("DIVAN_HERMES_SESSIONS"), os.environ.get("DIVAN_CHAT_ID")
    try:
        copies = json.loads(open(path, encoding="utf-8").read()).get(chat) if path and chat else None
        return [c["hermes_id"] for c in sorted(copies.values(), key=lambda c: c.get("mtime") or 0,
                                               reverse=True) if c.get("hermes_id")] if copies else []
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def call(name: str, args: dict[str, Any]) -> str:
    """One tool call, answered by Hermes. Returns Hermes's JSON string."""
    if name not in offered() or name == "memory" and review_scopes() and "memory" not in review_scopes():
        # Hermes's review refuses a tool outside its whitelist where it is
        # called, not only by leaving it out of the list.
        return json.dumps({"success": False, "error": f"{name!r} is not available here"})
    args = {k: v for k, v in (args or {}).items() if v is not None}
    if name == NOTE_TOOL:
        return shared_note(args.get("topic"), args.get("text"))
    if name == "session_search":
        if review_scopes():
            return json.dumps({"success": False, "error": "'session_search' is not available here"})
        entry = _search_entry()
        if entry is None:
            return json.dumps({"success": False, "error": "Hermes's session store is not there yet"})
        own = own_sessions()
        if own:
            # The chat's own first (Hermes keeps a bounded number), and the
            # newest as the current one, which a browse leaves out too.
            args = {**args, "exclude_session_ids": [*own, *(args.get("exclude_session_ids") or [])]}
        return entry.handler(args, current_session_id=own[0] if own else None)
    if name == "memory":
        from tools.memory_tool import load_on_disk_store, memory_tool

        why = route_memory()
        if why:
            return json.dumps({"success": False, "error": why})
        agents = digest_agents()
        if agents is not None:
            return _digest_memory(args, agents)
        if agent_dir() and args.get("target") == "user":
            # An agent's notes are its own; what holds for the owner everywhere
            # is the digest's to keep, so that one agent's lesson is not every agent's.
            return json.dumps({"success": False, "error": PROFILE_REFUSED})
        # Every parameter is handed over, present or not, as Hermes's own
        # executor does: a call with no `target` is then refused by Hermes
        # instead of quietly landing in the default store.
        return memory_tool(**{k: args.get(k) for k in MEMORY_ARGS}, store=load_on_disk_store())
    from model_tools import handle_function_call

    return handle_function_call(name, args, session_id=os.environ.get("DIVAN_CHAT_ID") or None)


def _digest_memory(args: dict[str, Any], agents: dict[str, dict[str, Any]]) -> str:
    """One memory call of the digest: into the notes of the agent it names,
    or into the shared user profile. One at a time, since the folder is
    chosen for the whole process while Hermes answers."""
    from tools.memory_tool import load_on_disk_store, memory_tool

    who = args.get(AGENT_ARG)
    if args.get("target") != "user" and who not in agents:
        return json.dumps({"success": False, "error": (
            f"Name the agent this is for: {AGENT_ARG!r} is one of {', '.join(sorted(agents))}. "
            "Nothing was written.")})
    with _routing:
        _routed[0] = str(agents[who]["dir"]) if args.get("target") != "user" else None
        try:
            return memory_tool(**{k: args.get(k) for k in MEMORY_ARGS}, store=load_on_disk_store())
        finally:
            _routed[0] = None


class _Refused(Exception):
    """Why a shared note was not written, in words for the model."""


def _refuse(why: str) -> str:
    return json.dumps({"success": False, "error": f"{why} Nothing was written."})


def topic_slug(topic: str) -> str:
    """A topic as the last part of a note's file name: lowercase ASCII
    letters and digits joined by '-', cut at a word. '' when nothing of it
    is a letter or digit there."""
    ascii_ = unicodedata.normalize("NFKD", topic).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")
    if len(slug) > TOPIC_SLUG_MAX:
        slug = slug[:TOPIC_SLUG_MAX].rsplit("-", 1)[0] or slug[:TOPIC_SLUG_MAX]
    return slug


def note_author() -> str:
    """Who leaves the note: the user this server runs as, whose daemon it is."""
    import pwd

    try:
        name = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        name = ""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-") or str(os.getuid())


def shared_note(topic: Any, text: Any) -> str:
    """Leave one note for everybody on the chat's product: a new plain-text
    file `<inbox>/<product>/<user>-<YYYY-MM-DD>-<topic>.md`, readable by
    everyone (the admin's keeper reads it) whatever this process's umask.
    Refused, with nothing written: a topic that is a path or names none, a
    note that is empty, too long or carries a key, and a product folder in
    the inbox that is a link or not a folder. Never overwrites: a second note
    on the same topic the same day gets `-2`, and so on."""
    target = notes_target()
    if target is None:
        return _refuse(f"{NOTE_TOOL!r} is not available here.")
    if not isinstance(topic, str) or not isinstance(text, str):
        return _refuse("Both the topic and the text are text.")
    if "/" in topic or "\\" in topic or ".." in topic or "\0" in topic:
        return _refuse("A topic is a few words, not a path: no '/', '\\' or '..'.")
    if len(topic) > TOPIC_MAX:
        return _refuse(f"A topic is a few words, at most {TOPIC_MAX} characters.")
    slug = topic_slug(topic)
    if not slug:
        return _refuse("Name the topic with a few English letters or digits: it becomes the file name.")
    body = text.strip()
    if not body:
        return _refuse("The note is empty.")
    data = (body + "\n").encode("utf-8")
    if len(data) > NOTE_MAX_BYTES:
        return _refuse(f"A shared note is at most {NOTE_MAX_BYTES} bytes and this one is {len(data)}: "
                       "keep it to the lasting fact, or leave two notes on two topics.")
    if "\0" in body:
        return _refuse("A note is plain text.")
    if KEY_SHAPES.search(body):
        return _refuse("This note looks like it carries a key or a token, which a shared note never does.")
    stem = f"{note_author()}-{time.strftime('%Y-%m-%d')}-{slug}"
    try:
        name = _drop(target["inbox"], target["product"], stem, data)
    except _Refused as exc:
        return _refuse(str(exc))
    except OSError as exc:
        return _refuse(f"The inbox could not be written: {exc.strerror or exc}.")
    return json.dumps({"success": True, "product": target["product"], "note": name,
                       "message": f"Left for everybody on {target['name']}; it reaches their "
                                  "shared memory tonight."})


def _drop(inbox: str, product: str, stem: str, data: bytes) -> str:
    """Write `data` as a new note in the product's folder of the inbox, and
    say its file name. Every step is taken from an open folder, never by a
    path walked again, and none follows a link: the inbox is shared, and
    anybody who may add to it may have put a link where a folder would be."""
    top = os.open(inbox, os.O_RDONLY | os.O_DIRECTORY)
    try:
        made = False
        try:
            os.mkdir(product, 0o755, dir_fd=top)
            made = True
        except FileExistsError:
            pass
        st = os.stat(product, dir_fd=top, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            raise _Refused(f"The folder of {product!r} in the inbox is a link, which is never followed.")
        if not stat.S_ISDIR(st.st_mode):
            raise _Refused(f"{product!r} in the inbox is not a folder.")
        folder = os.open(product, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=top)
    finally:
        os.close(top)
    try:
        if made:
            # Readable by the keeper whatever the umask; what else may happen
            # in it is the inbox's own ACL's to say, which a new folder inherits.
            os.fchmod(folder, 0o755)
        for n in range(1, SAME_DAY_MAX + 1):
            name = f"{stem}.md" if n == 1 else f"{stem}-{n}.md"
            try:
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
            except FileExistsError:
                continue
            try:
                os.fchmod(fd, 0o644)
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(name, dir_fd=folder)
                raise
            finally:
                os.close(fd)
            return name
        raise _Refused(f"There are already {SAME_DAY_MAX} notes on this topic today; pick another topic.")
    finally:
        os.close(folder)


def failed(result: str) -> bool:
    """Whether Hermes's answer is a refusal: it says so in the JSON it returns."""
    try:
        data = json.loads(result)
    except ValueError:
        return False
    return isinstance(data, dict) and (data.get("success") is False or "error" in data
                                       and "success" not in data)


def host_tools() -> set[str]:
    """Hermes's names for what the host loop can do (`HOST_TOOLSETS`)."""
    from toolsets import resolve_toolset

    return {tool for ts in HOST_TOOLSETS for tool in resolve_toolset(ts)}


def cannot_serve() -> str:
    """Why `serve` would not start in this install, or "" when it would.

    `prompt` is what the daemon asks first, and it must not answer for a
    server that cannot come up: the chat would be told about four tools and
    given none. The MCP library is an optional part of a Hermes install, and
    the names used below are the ones `serve` uses."""
    try:
        import inspect

        import mcp.types as types
        from mcp.server.lowlevel import Server
        from mcp.server.stdio import stdio_server  # noqa: F401
    except Exception as exc:
        return f"the MCP library is not usable in this install: {exc}"
    wanted = inspect.signature(Server.__init__).parameters
    if ("on_list_tools" not in wanted or "on_call_tool" not in wanted
            or "input_schema" not in types.Tool.model_fields
            or "is_error" not in types.CallToolResult.model_fields):
        return "this install's MCP library is a version the host was not written for"
    return ""


def prompt_section() -> dict[str, Any]:
    """What Hermes's system prompt says about these tools, in Hermes's order
    (`agent/system_prompt.py`): the guidance (memory, session search, skills),
    the two memory blocks, the skill index. Each piece is built by the Hermes
    function that builds it there, under the switches Hermes's own prompt
    obeys (a store turned off in its config has no guidance and no block)."""
    from agent import prompt_builder as pb
    from tools.memory_tool import get_builtin_memory_store_flags, load_on_disk_store

    routed = route_memory()
    if routed:
        return {"tools": [], "cannot_serve": routed}
    if digest_agents() is not None:
        return digest_section()
    names = set(definitions())
    memory_on, profile_on = get_builtin_memory_store_flags() if "memory" in names else (False, False)
    # An agent's chat is shown the profile and writes only its notes: Hermes's
    # guidance for a notes-only memory, and a review of the notes alone.
    writes_profile = profile_on and not agent_dir()
    guidance = []
    if memory_on or writes_profile:
        guidance.append(pb.build_memory_guidance(memory_on, writes_profile,
                                                 skill_manage_available="skill_manage" in names))
    if "session_search" in names:
        guidance.append(pb.SESSION_SEARCH_GUIDANCE)
    if "skill_manage" in names:
        guidance.append(pb.SKILLS_GUIDANCE)
    blocks = []
    if memory_on or profile_on:
        store = load_on_disk_store()
        blocks = [store.format_for_system_prompt(kind)
                  for kind, on in (("memory", memory_on), ("user", profile_on)) if on]
    return {"tools": sorted(names), "guidance": " ".join(g for g in guidance if g),
            "memory": [b for b in blocks if b], "skills": skills_index(names),
            "cannot_serve": cannot_serve(),
            "review": review_settings(names, memory_on or writes_profile)}


def digest_section() -> dict[str, Any]:
    """What the digest is shown of the memory it tends: Hermes's guidance for
    the tool, each agent's notes as Hermes renders them for an agent's prompt
    (with how full they are), and the shared user profile."""
    from agent import prompt_builder as pb
    from tools.memory_tool import get_builtin_memory_store_flags, load_on_disk_store

    names = set(definitions())
    memory_on, profile_on = get_builtin_memory_store_flags() if "memory" in names else (False, False)
    agents = digest_agents() or {}
    blocks: dict[str, str] = {}
    with _routing:
        try:
            for who, spec in sorted(agents.items()):
                _routed[0] = str(spec["dir"])
                blocks[who] = (load_on_disk_store().format_for_system_prompt("memory") or "") if memory_on else ""
            _routed[0] = None
            user = (load_on_disk_store().format_for_system_prompt("user") or "") if profile_on else ""
        finally:
            _routed[0] = None
    return {"tools": sorted(names), "cannot_serve": cannot_serve(),
            "guidance": pb.build_memory_guidance(memory_on, profile_on, skill_manage_available=False)
            if memory_on or profile_on else "",
            "agents": blocks, "user": user, "memory_on": memory_on, "profile_on": profile_on}


def skills_index(names: set[str]) -> str:
    """The skill index of Hermes's system prompt, as Hermes builds it now."""
    if not names & {"skills_list", "skill_view", "skill_manage"}:
        return ""
    from agent import prompt_builder as pb

    return pb.build_skills_system_prompt(
        available_tools=names | host_tools(),
        available_toolsets={"skills", "memory", *HOST_TOOLSETS}) or ""


def skills_note(prompt: str, last_note: str | None = None) -> str | None:
    """Hermes's turn note for skills that came or went since `prompt` was
    built, or None when the chat already knows (`stage_skills_index_note`).
    A chat keeps its system prompt for its life, so that it stays cached; a
    skill written since then reaches it this way, behind the cached part.

    Hermes's function is called as Hermes's gateway calls it for a fresh
    agent each turn: what the chat was last told comes back to it as the
    transcript's last note (`last_note`), and the index it compares with is
    the one Hermes would build now (`skills_index`)."""
    import types

    from agent import skills_index_delta as delta
    from agent import system_prompt as sp

    index = skills_index(set(definitions()))
    sp._skills_prompt = lambda agent: index
    agent = types.SimpleNamespace()
    history = [{"role": "user", "content": last_note}] if last_note else []
    if delta.stage_skills_index_note(agent, prompt, history):
        return getattr(agent, "_skills_index_note", None)
    return None


def review_settings(names: set[str], memory_on: bool) -> dict[str, Any] | None:
    """When Hermes would review a turn and what it would ask, or None when it
    would not review at all. The cadence is Hermes's two counters, read from
    the config keys and with the defaults Hermes's agent reads them with
    (`agent/agent_init.py`); the prompts are the ones Hermes picks for each
    scope (`_PROMPT_NAME_BY_SCOPE`). A counter of 0, or a store or tool that is
    off, turns that half off, as it does there."""
    try:
        from agent import background_review as br
        from hermes_cli.config import load_config_readonly

        enabled, _task = br.load_background_review_settings()
        if not enabled:
            return None
        from tools.memory_tool import get_builtin_memory_config

        cfg = load_config_readonly() or {}
        memory_every = int(get_builtin_memory_config(cfg).get("nudge_interval", 10))
        skills_every = 10
        with contextlib.suppress(Exception):     # as Hermes reads it (`_apply_agent_section`)
            skills_every = int(cfg.get("skills", {}).get("creation_nudge_interval", 10))
        notify = str(((cfg.get("display") or {}).get("memory_notifications", "on")))
        prompts = {key: getattr(br, br._PROMPT_NAME_BY_SCOPE[scope])
                   for key, scope in (("memory", (True, False)), ("skills", (False, True)),
                                      ("both", (True, True)))}
    except Exception as exc:
        sys.stderr.write(f"hermes_host: no review settings: {type(exc).__name__}: {exc}\n")
        return None
    return {"memory_every": memory_every if memory_on and "memory" in names else 0,
            "skills_every": skills_every if "skill_manage" in names else 0,
            "prompts": prompts, "notify": notify}


def summary(messages: list[dict], notify: str = "on") -> list[str]:
    """What a review did, in the lines Hermes shows for its own review
    (`summarize_background_review_actions`), from the review's tool calls and
    results in the shape Hermes's messages have."""
    from agent.background_review import summarize_background_review_actions

    return summarize_background_review_actions(messages, [], notify)


def maintain(idle_s: float) -> dict[str, Any]:
    """Hermes's own upkeep where no Hermes process of its own would run it:
    the curator, through the entry point Hermes's maintenance timers use
    (`maybe_run_curator`), which decides by Hermes's interval and idle time
    whether a pass is due. Its consolidation is a model pass Hermes runs on a
    model of its own, which nothing here has; with it switched on in Hermes's
    config, nothing is run."""
    from agent import curator

    if curator.get_consolidate():
        return {"ran": False, "why": "curator.consolidate is on, and it needs a model Hermes calls itself"}
    import threading

    said: list[str] = []
    result = curator.maybe_run_curator(idle_for_seconds=idle_s, on_summary=lambda x: said.append(str(x)))
    # A pass finishes on a thread of Hermes's own (its report, its state, its
    # summary), which a process that answers and exits would cut short: in
    # Hermes's own processes that thread outlives the call.
    for t in threading.enumerate():
        if t.name == "curator-review":
            t.join(timeout=540)
    auto = (result or {}).get("auto_transitions")
    return {"ran": result is not None, "summary": said,
            "auto": {k: v for k, v in auto.items() if isinstance(v, (int, str))} if isinstance(auto, dict) else None}


async def serve() -> None:
    import anyio
    import mcp.types as types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    defs: dict[str, dict[str, Any]] = {}

    async def list_tools(ctx, params) -> types.ListToolsResult:
        # The schema is handed over as Hermes wrote it. Deriving it from a
        # Python signature, as a decorator would, keeps the top-level names and
        # drops what is inside them: `memory`'s list of operations arrives as
        # "an array" and the model has to guess the rest.
        return types.ListToolsResult(tools=[
            types.Tool(name=name, description=spec.get("description") or name,
                       input_schema=spec.get("parameters") or {"type": "object", "properties": {}})
            for name, spec in defs.items()])

    async def call_tool(ctx, params) -> types.CallToolResult:
        try:
            result = await anyio.to_thread.run_sync(call, params.name, dict(params.arguments or {}))
        except Exception as exc:  # Hermes raised: said to the model, the server stays up
            result = json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}"})
        return types.CallToolResult(content=[types.TextContent(type="text", text=result)],
                                    is_error=failed(result))

    server = Server(SERVER_NAME, instructions=instructions(),
                    on_list_tools=list_tools, on_call_tool=call_tool)
    if review_scopes():
        # As Hermes's review fork does before it runs: every call is then a
        # background review's, and the read marks its guard keeps are one set
        # for the whole review. Set here, before the server starts its tasks,
        # so that each call's thread inherits them.
        from tools.skill_manager_guards import _reset_background_review_read_marks
        from tools.skill_provenance import (BACKGROUND_REVIEW, set_current_write_origin,
                                            set_review_attended)

        set_current_write_origin(BACKGROUND_REVIEW)
        # Attended, as Hermes marks a review a person asked for (`/refine`):
        # every guard of a background review still applies, but memory entries
        # may be replaced and removed without being staged for approval. The
        # owner's choice (2 Dec 2026): nobody approves Hermes's memory here,
        # and a full store has to be tidied by the review itself.
        set_review_attended(True)
        _reset_background_review_read_marks()
    async with stdio_server() as (read, write):
        # Hermes is imported only now: from here on the library has pointed
        # the process's stdout at stderr, so whatever Hermes or one of its
        # plugins prints while loading stays off the protocol.
        defs.update(await anyio.to_thread.run_sync(definitions))
        await server.run(read, write, server.create_initialization_options())


def main(argv: list[str]) -> int:
    # Hermes's own stdio server sets these two before it imports anything:
    # stdout is the protocol, so banners stay off it, and what leaves is redacted.
    os.environ.setdefault("HERMES_QUIET", "1")
    os.environ.setdefault("HERMES_REDACT_SECRETS", "true")
    command = argv[0] if argv else ""
    if command in ("prompt", "summary", "maintain", "skills-note"):
        # Anything written to stdout while Hermes imports must not be read as
        # the answer, a child process's output included: the descriptor itself
        # is pointed at stderr, and the answer goes to a copy kept aside.
        sys.stdout.flush()
        answer = os.fdopen(os.dup(1), "w", encoding="utf-8")
        os.dup2(2, 1)
        if command == "prompt":
            result = prompt_section()
        elif command == "summary":
            result = summary(**json.load(sys.stdin))
        elif command == "skills-note":
            result = skills_note(**json.load(sys.stdin))
        else:
            result = maintain(float(argv[1]))
        answer.write(json.dumps(result) + "\n")
        answer.close()
        return 0
    if command == "serve":
        import anyio

        anyio.run(serve)
        return 0
    sys.stderr.write("usage: hermes_host.py serve | prompt | summary | maintain IDLE_S | skills-note\n")
    return 2


if __name__ == "__main__":
    # Started as `python -c <Hermes's bootstrap> <this file> <command>`.
    sys.exit(main(sys.argv[2:] if sys.argv[1:2] == [__file__] else sys.argv[1:]))
