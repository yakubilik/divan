"""Every agent's own memory, kept by Hermes Agent's memory machinery.

Hermes (`hermes.py`) has had a memory of its own since Hermes Agent could be
installed: notes it keeps for itself and a profile of the person, both in the
system prompt of every chat, a `memory` tool to change them, and a review
after a turn that tends them. The app's other agents had only Claude Code's
memory, which is per folder and shared by every agent and every sign-in, and
nothing ever looked back over their turns.

Now each of them has the same, through the same install and the same server
(`hermes_host.py`, `divan-hermes`):

* **its own notes**, in a folder of this daemon's home that is its own
  (`<home>/agent-memory/<name>/MEMORY.md`), read and written by Hermes's
  `MemoryStore` under Hermes's budget (`memory.memory_char_limit`);
* **the owner's profile**, Hermes's `USER.md`: one person, so one profile,
  shared by Hermes and every agent;
* **the `memory` tool** and nothing else of Hermes's: a write goes into its
  own notes or the profile, never another agent's;
* **the review after a turn**, on Hermes's counters and with Hermes's memory
  review prompt (`hermes.due`, `hermes.review`), writing to the same places.

Agents are told apart by the name of their definition file, as Hermes is
(`hermes.is_agent`): a chat moved to another sign-in finds the same agent in
another scope (`account:x`, `user:x`) and must keep its memory.

**The nightly digest.** Reviews see one chat. Once a day (`digest_at`, 23:00
by default) a background run reads what the owner said in every chat since
the last digest, and writes into each agent's notes what matters for that
agent's job, and into the profile what holds for the owner everywhere. It is
a routine of the scheduler (`residents.py`), so it fires once per day, and a
night the computer was off past the grace window is skipped with one row,
never replayed; it is kept out of the owner's lists like an agent's settling
in. It says nothing when it worked and one message when it did not.

Without Hermes Agent installed none of this exists: agents run as they did,
on Claude Code's memory, and no digest is armed.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import hermes, lang as langmod

log = logging.getLogger("rac.agent_memory")

#: The agent the digest's routine and its run chat belong to. Not an agent
#: file: the run is given its prompt and its server here (`attach_digest`).
DIGEST_ID = "divan:memory-digest"
DIGEST_TITLE = "Memory digest"
#: Its schedule's default, as `residents.parse_schedule` reads it.
DIGEST_AT = "23:00"
#: The longest stretch a first digest reads back, and the most it is shown.
FIRST_LOOKBACK_S = 24 * 3600.0
DIGEST_CHARS = 120_000
USER_CHARS = 2000
REPLY_CHARS = 600
#: Agents a digest writes for, at most (each named in the tool's schema).
MAX_AGENTS = 40

#: The agent creator writes agents; it is not one with a job to remember.
_CREATOR = "builtin:agent-creator"

AGENT = """Your memory here is Hermes Agent's memory tool, on the `{SERVER}` \
server: the notes under MEMORY are yours alone, kept for you as this agent \
across every chat and model you run on; the USER PROFILE is the owner's, \
shared with the owner's other agents. Save to it what you will need next \
time; the memory the tool you run in keeps for itself is turned off, so \
nothing else is remembered."""


@dataclass(frozen=True)
class Digest:
    """What one digest run is given: its message, and the end of what it read."""
    prompt: str | None
    until: float
    agents: int = 0
    chats: int = 0


def name_of(agent_id: str | None) -> str | None:
    """The name an agent's memory is kept under: its definition file's, the
    same in every scope. None for a chat that has no memory of its own here."""
    if not agent_id or agent_id in (_CREATOR, DIGEST_ID) or hermes.is_agent(agent_id):
        return None
    stem = agent_id.rsplit(":", 1)[-1].strip().lower()
    stem = re.sub(r"[^a-z0-9._-]+", "-", stem).strip(".-")
    return stem[:80] or None


def has_own(agent_id: str | None) -> bool:
    return name_of(agent_id) is not None


def root() -> Path:
    from .config import CONFIG_DIR
    return CONFIG_DIR / "agent-memory"


def folder(agent_id: str) -> Path:
    """The folder an agent's notes are kept in. Raises for one with none."""
    name = name_of(agent_id)
    if name is None:
        raise ValueError(f"{agent_id!r} has no memory of its own here")
    return root() / name


def server(cmd: list[str], chat_id: str | None, env: dict[str, str]) -> dict:
    srv = hermes.server(chat_id, cmd)
    srv["env"] = {**(srv.get("env") or {}), **env}
    return srv


def _section(cmd: list[str], env: dict[str, str], cwd: str | None) -> dict | None:
    """What the install says for a server started with `env`: Hermes's
    `prompt`, answered for an agent's memory or for the digest."""
    import os
    import subprocess
    try:
        r = subprocess.run([*cmd, "prompt"], capture_output=True, text=True,
                           timeout=hermes.PROMPT_TIMEOUT_S, stdin=subprocess.DEVNULL,
                           env={**os.environ, **env},
                           cwd=cwd if cwd and os.path.isdir(cwd) else None)
        data = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("agent memory: no prompt section from the install: %s", exc)
        return None
    if not isinstance(data, dict) or "memory" not in (data.get("tools") or ()):
        log.warning("agent memory: the install offers no memory here (%s)",
                    (data.get("cannot_serve") if isinstance(data, dict) else None) or r.stderr.strip()[-300:])
        return None
    if data.get("cannot_serve"):
        log.warning("agent memory: the install cannot serve it: %s", data["cannot_serve"])
        return None
    return data


def attach(agent_id: str, chat_id: str | None, cwd: str | None = None) -> hermes.Brain | None:
    """An agent's memory for one start of its chat, or None when there is no
    install that can keep it (the chat is then exactly what it was).
    Blocking; never raises."""
    try:
        if not has_own(agent_id):
            return None
        cmd = hermes.runtime()
        if cmd is None:
            return None
        where = folder(agent_id)
        where.mkdir(parents=True, exist_ok=True)
        env = {"DIVAN_AGENT_MEMORY": str(where)}
        # As few Hermes interpreters starting at once as for Hermes's own chats.
        with hermes._starting:
            data = _section(cmd, env, cwd)
        if data is None:
            return None
        memory = [b for b in (data.get("memory") or []) if isinstance(b, str) and b.strip()]
        parts = [AGENT.replace("{SERVER}", hermes.SERVER), data.get("guidance"), *memory]
        prompt = "\n\n".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
        return hermes.Brain(prompt=prompt, server=server(cmd, chat_id, env),
                            review=hermes._settings(data.get("review")), memory=True,
                            agent=name_of(agent_id))
    except Exception:
        log.exception("agent memory: could not attach %s", agent_id)
        return None


# ── the nightly digest ───────────────────────────────────────────────────

def plan_file() -> Path:
    """Which agents the digest that runs now writes for: written by
    `digest_prompt`, read by `attach_digest` and by the server."""
    return root() / "digest.json"


DIGEST_SYSTEM = """You keep the memory of the owner's agents. Once a day you \
read what the owner said in all their chats that day, and you make sure each \
agent remembers what it should next time.

You have one tool, `memory` on the `{SERVER}` server. A write with target \
'memory' goes into the notes of the agent named by `agent`; a write with \
target 'user' goes into the owner's profile, which every agent reads.

{GUIDANCE}

The agents, what each is for, and what each already remembers:

{AGENTS}

The owner's profile as it is now:

{USER}"""


def attach_digest(chat_id: str | None, cwd: str | None = None) -> hermes.Brain | None:
    """The digest run's prompt and server, for the agents `digest_prompt`
    wrote down. None without an install (the run then fails, and says so)."""
    try:
        cmd = hermes.runtime()
        if cmd is None:
            return None
        plan = json.loads(plan_file().read_text(encoding="utf-8"))
        env = {"DIVAN_AGENT_DIGEST": str(plan_file())}
        with hermes._starting:
            data = _section(cmd, env, cwd)
        if data is None:
            return None
        blocks = data.get("agents") if isinstance(data.get("agents"), dict) else {}
        lines = []
        for name, spec in sorted((plan.get("agents") or {}).items()):
            about = f": {spec.get('about')}" if spec.get("about") else ""
            lines.append(f"### {name} ({spec.get('label') or name}{about})\n"
                         + (str(blocks.get(name) or "").strip() or "(nothing yet)"))
        prompt = (DIGEST_SYSTEM.replace("{SERVER}", hermes.SERVER)
                  .replace("{GUIDANCE}", str(data.get("guidance") or "").strip())
                  .replace("{AGENTS}", "\n\n".join(lines) or "(no agents)")
                  .replace("{USER}", str(data.get("user") or "").strip() or "(empty)"))
        return hermes.Brain(prompt=prompt, server=server(cmd, chat_id, env), review=None,
                            memory=True, agent=DIGEST_ID)
    except Exception:
        log.exception("agent memory: could not attach the digest")
        return None


DIGEST_TASK = """[This is the nightly memory digest. It is {WHEN}, local time. \
Nobody reads your answer unless something went wrong.

Below is what was said in the owner's chats since {SINCE}: the owner's \
words, and the start of each answer. Go through it and keep, with the \
`memory` tool:

- in an agent's notes (target 'memory', `agent` set to it): the corrections \
the owner made to that agent or about its kind of work, the preferences that \
shape how it should do its job, and the facts it will need again. Only what \
matters to that agent's job; nothing it can look up, nothing true only today.
- in the owner's profile (target 'user'): what holds for the owner whatever \
agent they talk to: who they are, how they want to be spoken to, standing \
preferences and corrections.

Each store has a budget, shown beside it as a percentage. Consolidate rather \
than append: fold a new fact into the entry it belongs with (patch), replace \
what it makes stale, remove what no longer holds, and never write the same \
thing twice. When a store is near or over its budget, tidy it before adding. \
Do not use any other tool. Most days most agents need nothing.

End with one short line saying what you changed, or that nothing needed \
changing. If you could not do the job, put [FAILED] alone on the first line \
of your last message, then say why in a sentence.]

{CHATS}"""


def collect(db, since: float, until: float, limit: int = DIGEST_CHARS) -> tuple[str, int]:
    """What the owner said in every chat between `since` and `until`, and
    how many chats: by chat, oldest first, each message cut short and the
    whole cut at `limit`, the newest kept. A chat the owner said nothing in
    (a routine's run, a review) is not the owner's day."""
    from . import secrets
    by_chat: dict[str, list[dict]] = {}
    for e in db.spoken_between(since, until):
        by_chat.setdefault(e["chat_id"], []).append(e)
    chats = {c["id"]: c for c in db.list_chats(include_archived=True)}
    parts: list[str] = []
    for cid, events in sorted(by_chat.items(), key=lambda kv: kv[1][0]["ts"]):
        if not any(e["event"] == "message.user" for e in events):
            continue
        chat = chats.get(cid) or {}
        if chat.get("agent_id") == DIGEST_ID:
            continue
        who = chat.get("agent_id") or "no agent"
        head = f"## Chat \"{chat.get('title') or cid}\" (agent: {who}; folder: {chat.get('cwd') or '?'})"
        lines = [head]
        for e in events:
            text = secrets.shown(str((e.get("data") or {}).get("text") or "")).strip()
            if not text:
                continue
            at = time.strftime("%H:%M", time.localtime(e["ts"]))
            if e["event"] == "message.user":
                lines.append(f"[{at}] Owner: {text[:USER_CHARS]}")
            else:
                lines.append(f"[{at}] Agent: {text[:REPLY_CHARS]}" + (" …" if len(text) > REPLY_CHARS else ""))
        parts.append("\n".join(lines))
    text, n = "", 0
    for part in reversed(parts):          # the newest first, while there is room
        if len(text) + len(part) + 2 > limit:
            break
        text, n = part + "\n\n" + text, n + 1
    return text.strip(), n


def digest_prompt(db, agents: list[dict], since: float | None, now: float) -> Digest:
    """The message of one digest run, from what the owner said since the
    last one (`since`; the last day for the first), and the plan of whose
    notes it may write (`plan_file`). `agents`: `{"id", "label", "about"}`.
    A Digest without a prompt when there was nothing to read."""
    since = float(since) if since else now - FIRST_LOOKBACK_S
    chats, n = collect(db, since, now)
    if not chats:
        return Digest(None, now)
    plan: dict[str, dict] = {}
    for a in agents:
        name = name_of(a.get("id"))
        if name and name not in plan and len(plan) < MAX_AGENTS:
            where = root() / name
            where.mkdir(parents=True, exist_ok=True)
            plan[name] = {"dir": str(where), "id": a["id"], "label": a.get("label") or name,
                          "about": (a.get("about") or "")[:300]}
    root().mkdir(parents=True, exist_ok=True)
    tmp = plan_file().with_suffix(".tmp")
    tmp.write_text(json.dumps({"agents": plan}), encoding="utf-8")
    tmp.replace(plan_file())
    fmt = "%A %Y-%m-%d %H:%M"
    prompt = (DIGEST_TASK.replace("{WHEN}", time.strftime(fmt, time.localtime(now)))
              .replace("{SINCE}", time.strftime(fmt, time.localtime(since)))
              .replace("{CHATS}", chats))
    return Digest(prompt, now, len(plan), n)


def schedule(at: str | None) -> str | None:
    """The digest's schedule from the setting (`HH:MM`), None when it is off."""
    s = str(at if at is not None else DIGEST_AT).strip().lower()
    if s in ("", "off", "none", "false"):
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        log.warning("memory_digest %r is not a time of day; the digest runs at %s", at, DIGEST_AT)
        return f"daily {DIGEST_AT}"
    return f"daily {int(m.group(1)):02d}:{m.group(2)}"


def arm(store, setting: str | None, installed: bool, provider: str, account_id: str | None,
        cwd: str, now: float | None = None) -> dict | None:
    """The digest as a routine of the scheduler (`residents.Store`), on an
    agent of its own (`DIGEST_ID`) that no list shows: made when Hermes Agent
    is installed, moved when the time in the setting changes, and taken away
    when the setting is off (`None` or "off") or there is no install. The
    sign-in it runs on is the one given when it is first made. The routine,
    or None."""
    from . import residents
    mine = [r for r in store.routines(DIGEST_ID) if r["created_by"] == "digest"]
    when = schedule(setting) if setting is not None else None
    if when is None or not installed:
        for r in mine:
            store.remove_routine(r["id"])
        return None
    if len(mine) == 1 and mine[0]["schedule"] == when and mine[0]["enabled"]:
        return mine[0]
    res = store.resident(DIGEST_ID) or store.put_resident(
        DIGEST_ID, provider=provider, account_id=account_id, cwd=cwd)
    for r in mine[1:]:
        store.remove_routine(r["id"])
    now = time.time() if now is None else now
    sched = residents.parse_schedule(when, now)
    fields = {"schedule": sched.text, "enabled": 1, "next_run_at": sched.next_after(now)}
    if mine:
        return store.set_routine(mine[0]["id"], **fields)
    return store.add_routine(agent_id=DIGEST_ID, title=DIGEST_TITLE,
                             prompt="Keep each agent's memory up to date with the owner's day.",
                             kind="task", cwd=res.get("cwd"), created_by="digest", **fields)


#: What the owner is told when a digest fails, in English; a language pack
#: (`<lang>/daemon/memory.json`, key `digest_failed`) may say it otherwise.
FAILED_TEXT = "Last night's memory digest did not run through: {why}"


def failed_text(lang: str | None, why: str) -> str:
    words = FAILED_TEXT
    if lang and lang != "en":
        pack = langmod.load(lang, "daemon/memory")
        if isinstance(pack.get("digest_failed"), str) and "{why}" in pack["digest_failed"]:
            words = pack["digest_failed"]
    return words.replace("{why}", str(why).strip()[:300])
