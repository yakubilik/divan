"""Every agent has a memory of its own, kept by Hermes Agent's memory machinery.

The install is not available to a test (`test_hermes_brain.py` says why), so a
stand-in tree takes its place behind a launcher that answers as Hermes's does.
Its memory store keeps real files under a budget and reads the path of each
from `MemoryStore._path_for`, as Hermes's own does, so what the host points
elsewhere is what a real store would write. `test_a_real_install_keeps_them_apart`
runs the same writes on the real install when asked to
(`DIVAN_TEST_REAL_HERMES=1`).
"""
import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from divan import agent_memory, hermes, residents
from divan.db import DB
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider

#: The stand-in's budget for an agent's notes, from its config.
NOTES_LIMIT = 200

MODEL_TOOLS = '''
import json
SCHEMAS = {
    "skills_list": {"type": "object", "properties": {}},
    "skill_view": {"type": "object", "properties": {"name": {"type": "string"}}},
    "skill_manage": {"type": "object", "properties": {}},
    "memory": {"type": "object", "properties": {"target": {"type": "string"}, "operations": {"type": "array"}},
               "required": ["target", "operations"]},
}
TOOLSET = {"skills_list": "skills", "skill_view": "skills", "skill_manage": "skills", "memory": "memory"}
def get_tool_definitions(enabled_toolsets=None, quiet_mode=False):
    return [{"type": "function", "function": {"name": n, "description": "Hermes " + n, "parameters": s}}
            for n, s in SCHEMAS.items() if enabled_toolsets is None or TOOLSET[n] in enabled_toolsets]
def handle_function_call(name, args, session_id=None):
    return json.dumps({"success": True, "tool": name})
'''

# Hermes's store, in small: entries in MEMORY.md / USER.md joined by "§",
# a character budget per file that refuses what would pass it and hands back
# the entries to consolidate, and every path read from `_path_for`.
MEMORY_TOOL = '''
import json, os
from pathlib import Path
DELIM = "\\n\\u00a7\\n"
def get_memory_dir():
    return Path(os.environ["HERMES_HOME"]) / "memories"
def get_builtin_memory_config(config=None):
    from hermes_cli.config import load_config_readonly
    return (load_config_readonly() or {}).get("memory") or {}
def get_builtin_memory_store_flags(config=None):
    return (True, True)
class MemoryStore:
    def __init__(self, memory_char_limit=2200, user_char_limit=1375):
        self.limits = {"memory": memory_char_limit, "user": user_char_limit}
        self.entries = {"memory": [], "user": []}
    @staticmethod
    def _path_for(target):
        from tools import memory_tool
        return memory_tool.get_memory_dir() / ("USER.md" if target == "user" else "MEMORY.md")
    def load_from_disk(self):
        for t in ("memory", "user"):
            p = self._path_for(t)
            self.entries[t] = [e for e in p.read_text().split(DELIM) if e] if p.exists() else []
    def format_for_system_prompt(self, t):
        if not self.entries[t]:
            return None
        head = "MEMORY (your personal notes)" if t == "memory" else "USER PROFILE (who the user is)"
        return f"{head} [{len(DELIM.join(self.entries[t]))}/{self.limits[t]} chars]\\n" + DELIM.join(self.entries[t])
    def apply(self, t, ops):
        entries = list(self.entries[t])
        for op in ops:
            if op["action"] == "add":
                entries.append(op["content"])
            elif op["action"] == "remove":
                entries = [e for e in entries if op["old_text"] not in e]
            elif op["action"] == "patch":
                entries = [e.replace(op["old_text"], op["content"]) for e in entries]
        n = len(DELIM.join(entries))
        if n > self.limits[t]:
            return {"success": False, "error": f"Memory would be {n}/{self.limits[t]} chars, over the limit. "
                    "Remove or shorten (patch) stale entries in the same batch.",
                    "current_entries": self.entries[t]}
        p = self._path_for(t)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(DELIM.join(entries))
        self.entries[t] = entries
        return {"success": True, "target": t, "usage": f"{n}/{self.limits[t]}"}
def load_on_disk_store():
    cfg = get_builtin_memory_config()
    s = MemoryStore(int(cfg.get("memory_char_limit", 2200)), int(cfg.get("user_char_limit", 1375)))
    s.load_from_disk()
    return s
def memory_tool(action=None, target="memory", content=None, old_text=None, new_text=None,
                operations=None, store=None):
    if target is None:
        return json.dumps({"success": False, "error": "Missing required target. Nothing was written."})
    ops = operations or [{"action": action, "content": content, "old_text": old_text}]
    return json.dumps(store.apply(target, ops))
'''

CONFIG = '''
def load_config_readonly():
    return {"memory": {"nudge_interval": 2, "memory_char_limit": %d, "user_char_limit": 300}}
load_config = load_config_readonly
''' % NOTES_LIMIT

PROMPT_BUILDER = '''
SKILLS_GUIDANCE = "SKILLS GUIDANCE."
def build_memory_guidance(memory_enabled=True, profile_enabled=True, *, skill_manage_available=True):
    return "MEMORY GUIDANCE (skills %s)." % ("on" if skill_manage_available else "off")
def build_skills_system_prompt(available_tools=None, available_toolsets=None):
    return "## Skills\\n<available_skills>\\n  - arxiv: Search papers.\\n</available_skills>"
'''

BACKGROUND_REVIEW = '''
import json
MEMORY_REVIEW = "HERMES MEMORY REVIEW PROMPT"
SKILLS_REVIEW = "HERMES SKILLS REVIEW PROMPT"
BOTH_REVIEW = "HERMES COMBINED REVIEW PROMPT"
_PROMPT_NAME_BY_SCOPE = {(True, False): "MEMORY_REVIEW", (False, True): "SKILLS_REVIEW",
                         (True, True): "BOTH_REVIEW"}
def load_background_review_settings():
    return True, None
def summarize_background_review_actions(messages, _prior, notify="on"):
    out = []
    for m in messages:
        if m.get("role") == "tool" and json.loads(m["content"]).get("success"):
            out.append("User profile updated" if json.loads(m["content"])["target"] == "user" else "Memory updated")
    return out
'''

FILES = {
    "model_tools.py": MODEL_TOOLS,
    "tools/__init__.py": "",
    "tools/memory_tool.py": MEMORY_TOOL,
    "tools/skill_provenance.py": '''
BACKGROUND_REVIEW = "background_review"
def set_current_write_origin(o):
    pass
def set_review_attended(a):
    pass
''',
    "tools/skill_manager_guards.py": "def _reset_background_review_read_marks():\n    pass\n",
    "toolsets.py": "def resolve_toolset(name):\n    return {'terminal': ['terminal'], 'file': ['read_file'], 'web': ['web_search']}[name]\n",
    "agent/__init__.py": "",
    "agent/prompt_builder.py": PROMPT_BUILDER,
    "agent/background_review.py": BACKGROUND_REVIEW,
    "hermes_cli/__init__.py": "",
    "hermes_cli/config.py": CONFIG,
}

LAUNCHER = '''#!%s
import json, sys
module = sys.argv[sys.argv.index("--module") + 1]
boot = "import sys, runpy; sys.path.insert(0, %r); " + "runpy.run_module('" + module + "', run_name='__main__', alter_sys=True)"
print(json.dumps([sys.executable, "-I", "-c", boot]))
'''


@pytest.fixture
def install(tmp_path, monkeypatch):
    """The stand-in install, Hermes's home and the agents' memory, each in
    the test's own folder."""
    tree = tmp_path / "hermes-agent"
    for rel, text in FILES.items():
        f = tree / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    exe = tmp_path / "bin" / "hermes"
    exe.parent.mkdir()
    exe.write_text(LAUNCHER % (sys.executable, str(tree)), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(hermes, "launcher", lambda: str(exe))
    monkeypatch.setattr(hermes, "_runtime", (0.0, None))
    monkeypatch.setattr(hermes, "_broken", (0.0, None))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    monkeypatch.setattr(agent_memory, "root", lambda: tmp_path / "agent-memory")
    return tmp_path


def _claude(tmp_path: Path, agent: str, prompt: str, chat: str = "chat-1") -> ClaudeProvider:
    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="sonnet", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None,
                         agent_prompt=prompt, agent_name=agent, agent_installed=False, chat_id=chat)
    return ClaudeProvider(cfg, emit, None)


def _started(tmp_path, agent, prompt, chat="chat-1"):
    p = _claude(tmp_path, agent, prompt, chat)
    asyncio.run(p._prepare())
    return p, p._options()


def _call(srv: dict, calls: list[tuple[str, dict]], extra_env: dict | None = None):
    """Call the server as a chat's tool would, over MCP: the tools it lists,
    and each call's answer as Hermes gave it."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def go():
        params = StdioServerParameters(command=srv["command"], args=srv["args"],
                                       env={**srv["env"], **(extra_env or {})})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = {t.name: t for t in (await s.list_tools()).tools}
                out = []
                for name, args in calls:
                    res = await s.call_tool(name, args)
                    out.append(json.loads(res.content[0].text))
                return tools, out
    return asyncio.run(go())


def _add(text: str, target: str = "memory", **more) -> tuple[str, dict]:
    return "memory", {"target": target, "operations": [{"action": "add", "content": text}], **more}


def _hermes_files(tmp_path) -> dict[str, str]:
    d = tmp_path / "hermes-home" / "memories"
    return {f.name: f.read_text() for f in d.glob("*.md")} if d.is_dir() else {}


# ── 1. a memory of its own ──────────────────────────────────────────────────

def test_each_agent_keeps_its_own_memory_and_shares_the_owner_profile(install):
    tmp = install
    p, o = _started(tmp, "user:alpha", "You are Alpha, the owner's bookkeeper.")
    srv = o.mcp_servers[hermes.SERVER]
    assert srv["env"]["DIVAN_AGENT_MEMORY"] == str(tmp / "agent-memory" / "alpha")
    text = o.system_prompt["append"]
    # the agent's own definition first, then its memory, Hermes's guidance for it
    assert text.index("You are Alpha") < text.index("Hermes Agent's memory tool") \
        < text.index("MEMORY GUIDANCE (skills off).")
    # one memory: Claude Code's own is off, and nothing of Hermes's skills
    assert o.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1" and "<available_skills>" not in text
    # a write is asked about, as Hermes's is
    assert f"mcp__{hermes.SERVER}__memory" not in p._session_allow

    tools, out = _call(srv, [_add("Alpha: invoices go out on the 1st."), _add("Owner is vegetarian.", "user")])
    assert set(tools) == {"memory"} and all(r["success"] for r in out)

    _, alpha_next = _started(tmp, "user:alpha", "You are Alpha, the owner's bookkeeper.", "chat-2")
    _, beta = _started(tmp, "project:beta", "You are Beta, the owner's coach.", "chat-3")
    a_text, b_text = alpha_next.system_prompt["append"], beta.system_prompt["append"]
    assert "invoices go out on the 1st" in a_text and "Owner is vegetarian." in a_text
    assert "invoices go out on the 1st" not in b_text and "Owner is vegetarian." in b_text
    assert beta.mcp_servers[hermes.SERVER]["env"]["DIVAN_AGENT_MEMORY"] == str(tmp / "agent-memory" / "beta")

    # Beta's writes are Beta's; Hermes's own notes are untouched by either
    _call(beta.mcp_servers[hermes.SERVER], [_add("Beta: runs on Tuesdays.")])
    assert "Tuesdays" not in (tmp / "agent-memory" / "alpha" / "MEMORY.md").read_text()
    assert "invoices" not in (tmp / "agent-memory" / "beta" / "MEMORY.md").read_text()
    assert set(_hermes_files(tmp)) == {"USER.md"}


def test_an_agent_found_in_another_scope_is_the_same_agent():
    assert agent_memory.name_of("user:alpha") == agent_memory.name_of("account:alpha") == "alpha"
    # Hermes keeps Hermes's; the agent creator and a chat with no agent keep none
    for none in ("user:hermes", "account:hermes", agent_memory._CREATOR, agent_memory.DIGEST_ID, None, ""):
        assert agent_memory.name_of(none) is None


# ── 2. the review after a turn ──────────────────────────────────────────────

def test_the_review_after_a_turn_runs_for_any_agent_and_writes_only_its_own(install):
    from divan.config import Config
    from divan.providers.base import Provider, TurnResult
    from divan.session import ChatSession

    tmp = install
    brain = agent_memory.attach("user:alpha", "chat-a", str(tmp))
    hermes_brain = hermes.attach("chat-h", str(tmp))
    # Hermes's counter and Hermes's prompt for memory; no skills to review
    assert brain.review["memory_every"] == hermes_brain.review["memory_every"] == 2
    assert brain.review["prompts"]["memory"] == hermes_brain.review["prompts"]["memory"]
    assert brain.review["skills_every"] == 0 and hermes_brain.review["skills_every"] > 0

    asked = []

    class Fake(Provider):
        async def run(self, prompt, attachments=None):
            return TurnResult("sess", None, None, 1, 1)

        async def interrupt(self):
            pass

        async def close(self):
            pass

        async def catalog(self):
            return {}

        async def review(self, prompt, server):
            # the copy of the chat calls the memory tool the review gave it
            asked.append((prompt, server))
            args = _add("Alpha: the owner wants totals in euros.")[1]
            _, out = await asyncio.to_thread(_call, server, [("memory", args)])
            return hermes.message_pair("call-1", f"mcp__{hermes.SERVER}__memory", args, json.dumps(out[0]))

    async def nothing(*a, **k):
        pass

    db = DB(tmp / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass", cwd=str(tmp),
                          agent_id="user:alpha")
    s = ChatSession(chat, db, Config(), nothing, nothing)
    s.provider = Fake(ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=str(tmp),
                                     session_id=None), nothing, None)
    s.provider.brain = brain

    async def turn_ends():
        s._review_if_due()
        if s._reviewing:
            await s._reviewing

    db.append_event(chat["id"], "message.user", {"text": "one"})
    asyncio.run(turn_ends())
    assert not asked                                    # one message: not due
    db.append_event(chat["id"], "message.user", {"text": "two"})
    asyncio.run(turn_ends())
    assert len(asked) == 1                              # the second: due, as for Hermes
    prompt, server = asked[0]
    assert prompt.startswith("HERMES MEMORY REVIEW PROMPT")
    assert server["env"]["DIVAN_HERMES_REVIEW"] == "memory"
    assert server["env"]["DIVAN_AGENT_MEMORY"] == str(tmp / "agent-memory" / "alpha")
    shown = db.tail_events(chat["id"], (hermes.REVIEW_EVENT,), 1)[0]["data"]
    assert shown == {"scopes": ["memory"], "actions": ["Memory updated"]}
    assert "euros" in (tmp / "agent-memory" / "alpha" / "MEMORY.md").read_text()
    assert not (tmp / "agent-memory" / "beta").exists() and not _hermes_files(tmp)
    # and counted again from the review, as Hermes counts
    db.append_event(chat["id"], "message.user", {"text": "three"})
    asyncio.run(turn_ends())
    assert len(asked) == 1


# ── 3, 4. the nightly digest ────────────────────────────────────────────────

def _at(day: int, hh: int, mm: int = 0, ss: int = 0) -> float:
    return time.mktime((2026, 12, day, hh, mm, ss, 0, 0, -1))


class DigestHost(residents.Host):
    """The daemon's side of a run, scripted: the digest's prompt is the real
    one, read from the chats in the database; its run is what `script` says."""

    def __init__(self, db, agents):
        self.db, self.agents = db, agents
        self.prompts: list[str] = []
        self.delivered: list[tuple[str, str]] = []
        self.script = []

    async def digest(self, routine, since, now):
        d = agent_memory.digest_prompt(self.db, self.agents, since, now)
        return d.prompt, d.until

    def digest_failed(self, why):
        return agent_memory.failed_text("en", why)

    async def start(self, resident, routine, prompt, opened):
        self.prompts.append(prompt)
        opened(f"run-{len(self.prompts)}")
        return f"run-{len(self.prompts)}"

    async def wait(self, chat_id, timeout):
        step = self.script.pop(0)
        return await step() if callable(step) else step

    async def deliver(self, resident, routine, run, text, status):
        self.delivered.append((status, text))


def _said(db, chat_id, at, text, who="message.user"):
    e = db.append_event(chat_id, who, {"text": text})
    db._c.execute("UPDATE events SET ts=? WHERE seq=?", (at, e["seq"]))
    db._c.commit()


def test_the_nightly_digest(install):
    """Once a day at the set time, on what was said since the last one that
    worked; a night the computer was off is skipped once, not replayed; it
    says nothing when it worked and one message each time it did not."""
    tmp = install
    db = DB(tmp / "db.sqlite")
    clock = [_at(1, 22)]
    host = DigestHost(db, [{"id": "user:alpha", "label": "Alpha", "about": "keeps the books"},
                           {"id": "project:beta", "label": "Beta", "about": "coaches"}])
    sched = residents.Scheduler(db.residents, host, clock=lambda: clock[0], settles=False)

    def tick(at):
        clock[0] = at

        async def go():
            started = sched.tick()
            await asyncio.gather(*list(sched.tasks.values()))
            return started
        return asyncio.run(go())

    digest = agent_memory.arm(db.residents, "23:00", True, "claude", None, str(tmp), now=clock[0])
    assert digest["next_run_at"] == _at(1, 23) and digest["created_by"] == "digest"
    # kept out of the owner's lists, as settling in is
    assert digest["created_by"] in residents.HIDDEN and not db.residents.residents()

    alpha = db.create_chat(provider="claude", model="opus", effort=None, perm_mode="bypass", cwd=str(tmp),
                           agent_id="user:alpha")["id"]
    plain = db.create_chat(provider="claude", model="opus", effort=None, perm_mode="bypass", cwd=str(tmp))["id"]
    run_chat = db.create_chat(provider="claude", model="opus", effort=None, perm_mode="bypass", cwd=str(tmp))["id"]
    _said(db, alpha, _at(1, 10), "Alpha, always write amounts in euros.")
    _said(db, alpha, _at(1, 10, 1), "Noted, euros from now on.", "message.assistant")
    _said(db, plain, _at(1, 12), "By the way I am vegetarian.")
    _said(db, run_chat, _at(1, 13), "A routine's report nobody answered.", "message.assistant")

    async def writes():
        # the run does what its prompt asks, through the digest's own server
        brain = agent_memory.attach_digest("run-1", str(tmp))
        assert "alpha (Alpha: keeps the books)" in brain.prompt and "(nothing yet)" in brain.prompt
        tools, out = await asyncio.to_thread(_call, brain.server, [
            _add("Writes amounts in euros.", agent="alpha"),
            _add("Owner is vegetarian.", "user"),
            _add("Nobody's note.", agent="gamma"),
            _add("No agent named."),
        ])
        assert set(tools) == {"memory"} and "agent" in tools["memory"].input_schema["properties"]
        assert [r["success"] for r in out] == [True, True, False, False]
        return residents.Outcome(text="Alpha: euros. Profile: vegetarian.")

    host.script = [writes]
    assert tick(_at(1, 22, 59)) == []                    # not yet
    assert len(tick(_at(1, 23, 0, 30))) == 1             # at the time
    assert tick(_at(1, 23, 5)) == []                     # and once
    first = host.prompts[0]
    assert "always write amounts in euros" in first and "I am vegetarian" in first
    assert "nobody answered" not in first                # a chat the owner said nothing in
    assert "euros" in (tmp / "agent-memory" / "alpha" / "MEMORY.md").read_text()
    assert "vegetarian" in _hermes_files(tmp)["USER.md"] and "MEMORY.md" not in _hermes_files(tmp)
    assert not (tmp / "agent-memory" / "gamma").exists()
    assert not host.delivered                            # it worked: not a word
    run = db.residents.runs(digest["id"])[0]
    assert (run["status"], run["until"]) == ("quiet", _at(1, 23, 0, 30))
    # the next chat of Alpha's starts with it
    _, alpha_next = _started(tmp, "user:alpha", "You are Alpha.", "chat-9")
    assert "Writes amounts in euros." in alpha_next.system_prompt["append"]

    # the next night reads only what came after
    _said(db, plain, _at(2, 9), "The quarterly deadline moved to Friday.")
    host.script = [residents.Outcome(text="Nothing to keep.")]
    assert len(tick(_at(2, 23, 0, 10))) == 1
    assert "deadline moved to Friday" in host.prompts[1] and "euros" not in host.prompts[1]
    assert not host.delivered

    # the computer was off from before the third night until after its grace
    _said(db, plain, _at(3, 9), "Call me Navi.")
    assert tick(_at(4, 3)) == []
    rows = db.residents.runs(digest["id"])
    assert [r["status"] for r in rows][:1] == ["skipped"] and len(rows) == 3 and len(host.prompts) == 2
    assert db.residents.routine(digest["id"])["next_run_at"] == _at(4, 23)
    assert tick(_at(4, 3, 1)) == [] and len(db.residents.runs(digest["id"])) == 3   # not replayed

    # a failed run says so, once
    host.script = [residents.Outcome(error="the sign-in has expired")]
    assert len(tick(_at(4, 23, 0, 5))) == 1
    assert "Call me Navi" in host.prompts[2]
    assert host.delivered == [("failed", "Last night's memory digest did not run through: the sign-in has expired")]
    # and the next reads on from the last one that worked, not from the failure
    host.script = [residents.Outcome(text="Profile: called Navi.")]
    assert len(tick(_at(5, 23, 0, 5))) == 1
    assert "Call me Navi" in host.prompts[3] and "deadline moved" not in host.prompts[3]
    assert len(host.delivered) == 1

    # a night with nothing said starts nothing and says nothing
    assert len(tick(_at(6, 23, 0, 5))) == 1
    assert len(host.prompts) == 4 and len(host.delivered) == 1
    assert db.residents.runs(digest["id"])[0]["status"] == "quiet"

    # a run that ended without a word is a failure like any other: one message
    _said(db, plain, _at(7, 9), "Something.")
    host.script = [residents.Outcome(text="")]
    tick(_at(7, 23, 0, 5))
    assert len(host.delivered) == 2 and host.delivered[1][0] == "failed"


def test_the_digest_follows_its_setting_and_the_install(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    now = _at(1, 12)
    r = agent_memory.arm(db.residents, "21:30", True, "codex", "acct-1", "/w", now=now)
    assert r["schedule"] == "daily 21:30" and r["next_run_at"] == _at(1, 21, 30)
    assert db.residents.resident(agent_memory.DIGEST_ID)["provider"] == "codex"
    assert agent_memory.arm(db.residents, "21:30", True, "claude", None, "/w", now=now)["id"] == r["id"]
    moved = agent_memory.arm(db.residents, "06:00", True, "claude", None, "/w", now=now)
    assert moved["id"] == r["id"] and moved["next_run_at"] == _at(2, 6)
    assert agent_memory.arm(db.residents, "07:00", False, "claude", None, "/w", now=now) is None
    assert not db.residents.routines(agent_memory.DIGEST_ID)
    agent_memory.arm(db.residents, None, True, "claude", None, "/w", now=now)
    assert not db.residents.routines(agent_memory.DIGEST_ID)
    assert agent_memory.arm(db.residents, "off", True, "claude", None, "/w", now=now) is None
    assert agent_memory.schedule(None) == "daily 23:00" and agent_memory.schedule("7:05") == "daily 07:05"


# ── 5. Hermes as it was, and nothing without an install ─────────────────────

def test_hermes_chats_are_as_they_were(install):
    tmp = install
    brain = hermes.attach("chat-h", str(tmp))
    assert brain.agent is None
    assert set(brain.server["env"]) == {"DIVAN_CHAT_ID", "DIVAN_HERMES_SESSIONS", "HERMES_HOME"}
    tools, out = _call(brain.server, [_add("Hermes's own note.")])
    assert set(tools) == {"skills_list", "skill_view", "skill_manage", "memory"}
    assert out[0]["success"] and "Hermes's own note." in _hermes_files(tmp)["MEMORY.md"]
    assert not (tmp / "agent-memory").exists()
    assert "MEMORY GUIDANCE (skills on)." in brain.prompt and "<available_skills>" in brain.prompt


def test_without_an_install_an_agent_is_what_it_was(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_DISABLE_AUTO_MEMORY", raising=False)
    monkeypatch.setattr(hermes, "launcher", lambda: None)
    monkeypatch.setattr(hermes, "_runtime", (0.0, None))
    p, o = _started(tmp_path, "user:alpha", "You are Alpha.")
    assert p.brain is None and hermes.SERVER not in o.mcp_servers
    assert o.system_prompt["append"].endswith("You are Alpha.")
    assert "CLAUDE_CODE_DISABLE_AUTO_MEMORY" not in o.env
    db = DB(tmp_path / "db.sqlite")
    assert agent_memory.arm(db.residents, "23:00", hermes.launcher() is not None, "claude", None, "/w") is None


# ── 6. a budget, and a digest that consolidates ─────────────────────────────

def test_a_store_keeps_to_its_budget_and_the_digest_is_told_to_consolidate(install):
    tmp = install
    db = DB(tmp / "db.sqlite")
    plain = db.create_chat(provider="claude", model="opus", effort=None, perm_mode="bypass", cwd=str(tmp))["id"]
    _said(db, plain, time.time() - 60, "Alpha, the books close on the 5th now.")
    d = agent_memory.digest_prompt(db, [{"id": "user:alpha", "label": "Alpha"}], None, time.time())
    assert "Consolidate rather than append" in d.prompt and "books close on the 5th" in d.prompt
    srv = agent_memory.attach_digest("run", str(tmp)).server
    long = "x" * 90
    _, out = _call(srv, [_add(f"one {long}", agent="alpha"), _add(f"two {long}", agent="alpha"),
                         _add(f"three {long}", agent="alpha")])
    assert [r["success"] for r in out] == [True, True, False]
    assert len(out[2]["current_entries"]) == 2               # what to fold it into
    kept = (tmp / "agent-memory" / "alpha" / "MEMORY.md").read_text()
    assert len(kept) <= NOTES_LIMIT and "three" not in kept
    # the digest sees each store as full as it is, and folds rather than adds
    assert f"/{NOTES_LIMIT} chars]" in agent_memory.attach_digest("run", str(tmp)).prompt
    _, out = _call(srv, [("memory", {"target": "memory", "agent": "alpha", "operations": [
        {"action": "remove", "old_text": "one "}, {"action": "add", "content": f"three {long}"}]})])
    assert out[0]["success"]
    kept = (tmp / "agent-memory" / "alpha" / "MEMORY.md").read_text()
    assert len(kept) <= NOTES_LIMIT and "three" in kept and "one " not in kept


@pytest.mark.skipif(not os.environ.get("DIVAN_TEST_REAL_HERMES"),
                    reason="the real install prepares ~700 MB for a new home; DIVAN_TEST_REAL_HERMES=1 runs it")
def test_a_real_install_keeps_them_apart(tmp_path, monkeypatch):
    """The same, on Hermes Agent as installed on this computer: its own
    MemoryStore, under its own budget (`memory.memory_char_limit`)."""
    import shutil
    monkeypatch.setattr(hermes, "launcher", lambda: shutil.which("hermes"))
    monkeypatch.setattr(hermes, "_runtime", (0.0, None))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    monkeypatch.setattr(agent_memory, "root", lambda: tmp_path / "agent-memory")
    if hermes.runtime() is None:
        pytest.skip("Hermes Agent is not installed here")
    a = agent_memory.attach("user:alpha", "chat-a", str(tmp_path))
    b = agent_memory.attach("user:beta", "chat-b", str(tmp_path))
    assert a and b and a.review["skills_every"] == 0
    _, out = _call(a.server, [_add("Alpha fact."), _add("Owner prefers short answers.", "user")])
    assert all(r["success"] for r in out)
    big = "Filler " + "z" * 1000
    _, out = _call(b.server, [_add(f"{i} {big}") for i in range(3)])
    assert [r["success"] for r in out] == [True, True, False] and "current_entries" in out[2]
    assert "Alpha fact." in agent_memory.attach("user:alpha", "c", str(tmp_path)).prompt
    beta = agent_memory.attach("user:beta", "c", str(tmp_path)).prompt
    assert "Alpha fact." not in beta and "Owner prefers short answers." in beta
    assert not (tmp_path / "hermes-home" / "memories" / "MEMORY.md").exists()


# ── 3, 4 through the daemon itself ──────────────────────────────────────────

def test_the_daemon_arms_the_digest_and_tells_only_of_a_failure(install, monkeypatch):
    from divan.config import Config
    from divan.server import ResidentHost, Server

    tmp = install
    srv = Server(Config.load())
    told, pushed = [], []

    async def hear(msg):
        told.append(msg)

    async def push(kind, chat):
        pushed.append((kind, chat["id"]))
    srv.broadcast, srv.notify = hear, push
    srv.cfg.memory_digest = "22:45"
    routine = srv.arm_digest()
    assert routine["schedule"] == "daily 22:45" and routine["agent_id"] == agent_memory.DIGEST_ID
    # out of every list the owner sees
    assert agent_memory.DIGEST_ID not in [r["agent_id"] for r in srv.db.residents.residents()]
    listed = asyncio.run(srv.h_routine_list(None, {}))
    assert routine["id"] not in [r["id"] for r in listed["routines"]]

    chat = srv.db.create_chat(account_id=None, agent_id="user:alpha", pool_pinned=0, provider="claude",
                              model="opus", effort=None, perm_mode="bypass", cwd=str(tmp), group_id=None,
                              title="Books", max_turns=None, max_budget_usd=None, owner=None)
    _said(srv.db, chat["id"], time.time() - 120, "Alpha, round every total to whole euros.")
    host = ResidentHost(srv)
    prompt, until = asyncio.run(host.digest(routine, None, time.time()))
    assert "round every total to whole euros" in prompt
    plan = json.loads(agent_memory.plan_file().read_text())["agents"]
    assert list(plan) == ["alpha"] and plan["alpha"]["dir"] == str(tmp / "agent-memory" / "alpha")

    async def end(outcome):
        run_id = srv.db.residents.claim(routine, time.time() + len(told))
        await srv.residents._finish(run_id, routine, outcome)
        return srv.db.residents.run(run_id)

    assert asyncio.run(end(residents.Outcome(text="Alpha: whole euros.")))["status"] == "quiet"
    assert not pushed and srv.db.residents.resident(agent_memory.DIGEST_ID).get("home_chat_id") is None
    run = asyncio.run(end(residents.Outcome(error="the CLI is signed out")))
    assert run["status"] == "failed" and run["delivered"] == 1
    home = srv.db.residents.resident(agent_memory.DIGEST_ID)["home_chat_id"]
    said = srv.db.tail_events(home, ("message.assistant",), 10)
    assert len(said) == 1 and "memory digest" in said[0]["data"]["text"] and "signed out" in said[0]["data"]["text"]
    assert pushed == [("report", home)]
    # a plain chat, not one given every agent's memory
    assert srv.db.get_chat(home)["agent_id"] is None and srv.db.get_chat(home)["title"] == agent_memory.DIGEST_TITLE

    # the run's own chat carries the digest, and its tool comes up as the digest's
    run_chat = asyncio.run(srv.open_as_agent({"provider": "claude", "agent_id": agent_memory.DIGEST_ID,
                                              "cwd": srv.new_chat_cwd(), "title": "Memory digest",
                                              "background": True}))
    assert run_chat["agent_id"] == agent_memory.DIGEST_ID
    p, o = _started(tmp, agent_memory.DIGEST_ID, None, run_chat["id"])
    assert o.mcp_servers[hermes.SERVER]["env"]["DIVAN_AGENT_DIGEST"] == str(agent_memory.plan_file())
    assert "You keep the memory of the owner's agents" in o.system_prompt["append"]
    # the daemon's own job, out of sight: its memory writes wake no phone
    assert f"mcp__{hermes.SERVER}__memory" in p._session_allow
    assert o.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"

    # turned off, or no install: no digest
    srv.cfg.memory_digest = "off"
    assert srv.arm_digest() is None and not srv.db.residents.routines(agent_memory.DIGEST_ID)
