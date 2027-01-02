"""A Hermes chat runs on Hermes Agent's own skills and memory when it is installed.

The agent called Hermes here used to be a third party's pack of skill files,
loaded into Claude Code as a plugin: no memory, no skill it could write, and
nothing at all once the chat moved to Codex. With Hermes Agent installed the
chat is given Hermes's own tools and Hermes's own words for them, on either
tool, from one home.

The install is not available to a test (it is three gigabytes and prepares its
dependencies per home), so a stand-in tree with the three modules the host
imports takes its place, behind a launcher that answers as the real one does.
"""
import asyncio
import json
import os
import stat
import sys
import tomllib
from pathlib import Path

import pytest

from divan import agents, held, hermes, widgets
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider, appended

#: Every chat's widgets (`widgets.py`): never asked about, Hermes or not.
DRAWN = {f"mcp__{widgets.SERVER}__{t}" for t in widgets.TOOLS}

MEMORY_SCHEMA = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "enum": ["memory", "user"]},
        "operations": {"type": "array", "items": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["add", "patch", "remove"]},
                           "content": {"type": "string"}},
            "required": ["action"]}},
    },
    "required": ["target", "operations"],
}

MODEL_TOOLS = '''
import json
SCHEMAS = {
    "skills_list": {"type": "object", "properties": {"category": {"type": "string"}}},
    "skill_view": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    "skill_manage": {"type": "object", "properties": {"operations": {"type": "array"}}},
    "memory": json.loads(%r),
    "terminal": {"type": "object", "properties": {"command": {"type": "string"}}},
}
TOOLSET = {"skills_list": "skills", "skill_view": "skills", "skill_manage": "skills",
           "memory": "memory", "terminal": "terminal"}
def get_tool_definitions(enabled_toolsets=None, quiet_mode=False):
    return [{"type": "function", "function": {"name": n, "description": "Hermes " + n, "parameters": s}}
            for n, s in SCHEMAS.items() if enabled_toolsets is None or TOOLSET[n] in enabled_toolsets]
def handle_function_call(name, args, session_id=None):
    if args.get("name") == "missing":
        return json.dumps({"success": False, "error": "Skill 'missing' not found."})
    if args.get("name") == "bare-error":
        return json.dumps({"error": "no such thing"})
    if args.get("name") == "raises":
        raise RuntimeError("Hermes fell over")
    return json.dumps({"success": True, "tool": name, "args": args, "session": session_id})
''' % json.dumps(MEMORY_SCHEMA)

MEMORY_TOOL = '''
import json
LOADS = 0
class Store:
    def __init__(self, n):
        self.n = n
    def format_for_system_prompt(self, kind):
        return "MEMORY BLOCK" if kind == "memory" else "PROFILE BLOCK"
def get_builtin_memory_store_flags(config=None):
    return (True, %(PROFILE)s)
def load_on_disk_store():
    global LOADS
    LOADS += 1
    return Store(LOADS)
# The default is Hermes's own, and so is the refusal when the caller sent none.
def memory_tool(action=None, target="memory", content=None, old_text=None, new_text=None,
                operations=None, store=None):
    if target is None:
        return json.dumps({"success": False, "error": "Missing required target. Nothing was written."})
    return json.dumps({"success": True, "store": store.n, "target": target, "operations": operations})
'''

PROMPT_BUILDER = '''
SKILLS_GUIDANCE = "SKILLS GUIDANCE."
def build_memory_guidance(memory_enabled=True, profile_enabled=True, *, skill_manage_available=True):
    return "MEMORY GUIDANCE."
def build_skills_system_prompt(available_tools=None, available_toolsets=None):
    # a skill that needs a shell is listed only to a host that has one
    shell = "\\n  - docker: Needs a shell." if "terminal" in (available_tools or ()) else ""
    return "## Skills\\n<available_skills>\\n  - arxiv: Search papers." + shell + "\\n</available_skills>"
'''

TOOLSETS = '''
def resolve_toolset(name):
    return {"terminal": ["terminal", "process"], "file": ["read_file"], "web": ["web_search"]}[name]
'''

# Answers `--print-runtime-command --module X` as Hermes's launcher does: its
# interpreter, isolated, and a bootstrap whose last statement runs the module.
LAUNCHER = '''#!%s
import json, sys
module = sys.argv[sys.argv.index("--module") + 1]
boot = "import sys, runpy; sys.path.insert(0, %r); " + %s
print(json.dumps([sys.executable, "-I", "-c", boot]))
'''
RUNS_MODULE = '''"runpy.run_module('" + module + "', run_name='__main__', alter_sys=True)"'''
RUNS_SOMETHING_ELSE = '''"import importlib; importlib.import_module('" + module + "')"'''


def _install(tmp_path: Path, monkeypatch, last_statement: str = RUNS_MODULE,
             profile: bool = True, mcp: bool = True) -> Path:
    tree = tmp_path / "hermes-agent"
    for rel, text in (("model_tools.py", MODEL_TOOLS),
                      ("tools/memory_tool.py", MEMORY_TOOL % {"PROFILE": profile}),
                      ("agent/prompt_builder.py", PROMPT_BUILDER), ("toolsets.py", TOOLSETS),
                      # an install without the optional MCP library: importing it fails
                      *((("mcp/__init__.py", "raise ImportError('not installed')"),) if not mcp else ()),
                      ("tools/__init__.py", ""), ("agent/__init__.py", "")):
        f = tree / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    exe = tmp_path / "bin" / "hermes"
    exe.parent.mkdir()
    exe.write_text(LAUNCHER % (sys.executable, str(tree), last_statement), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(hermes, "launcher", lambda: str(exe))
    monkeypatch.setattr(hermes, "_runtime", (0.0, None))
    monkeypatch.setattr(hermes, "_broken", (0.0, None))
    return tree


def _no_install(monkeypatch) -> None:
    monkeypatch.setattr(hermes, "launcher", lambda: None)
    monkeypatch.setattr(hermes, "_runtime", (0.0, None))


def _pack_installed(monkeypatch, tmp_path: Path) -> str:
    """The skill pack's plugin folder, as it is on a computer that has it."""
    plugin = tmp_path / "plugin"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    (plugin / "skills" / "arxiv").mkdir(parents=True)
    (plugin / "skills" / "arxiv" / "SKILL.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(agents, "DEFAULT_PLUGIN", plugin)
    return str(plugin)


def _claude(tmp_path: Path, agent: str = "user:hermes", installed: bool = True) -> ClaudeProvider:
    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="sonnet", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None,
                         agent_prompt="You are Hermes. Skills available to you: divan:arxiv",
                         agent_name=agent, agent_installed=installed, chat_id="chat-1")
    return ClaudeProvider(cfg, emit, None)


def test_a_hermes_chat_on_claude_gets_hermes_itself(monkeypatch, tmp_path):
    _install(tmp_path, monkeypatch)
    _pack_installed(monkeypatch, tmp_path)
    p = _claude(tmp_path)
    asyncio.run(p._prepare())
    o = p._options()
    srv = o.mcp_servers[hermes.SERVER]
    assert srv["type"] == "stdio" and srv["args"][-2:] == [str(hermes.HOST), "serve"]
    # (and Hermes's home, when the daemon was given one: the tests' own)
    assert srv["env"] == {"DIVAN_CHAT_ID": "chat-1", "DIVAN_HERMES_SESSIONS": str(hermes.sessions_file()),
                          **{k: os.environ[k] for k in hermes.HOME_ENV if os.environ.get(k)}}
    # Hermes's own sections, in Hermes's order, after who the agent is here
    text = appended(o)
    marks = ["You are Hermes", "MEMORY GUIDANCE. SKILLS GUIDANCE.", "MEMORY BLOCK", "PROFILE BLOCK",
             "<available_skills>", "Do not open one to be safe"]
    assert [text.index(m) for m in marks] == sorted(text.index(m) for m in marks)
    # the host has a shell, so a skill that needs one is in the index
    assert "docker: Needs a shell." in text
    assert "never add a second one that disagrees with it" in text
    # one skill library, not two: the pack's list and its plugin are gone
    assert "divan:arxiv" not in text and not o.plugins
    # only the listing is never asked about: opening a skill can fetch what it
    # needs, and writing is writing
    assert p._session_allow - DRAWN == {f"mcp__{hermes.SERVER}__skills_list"}
    # one memory, Hermes's: Claude Code's own is off for the chat
    assert o.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


def test_a_store_hermes_has_turned_off_is_not_in_the_prompt(monkeypatch, tmp_path):
    _install(tmp_path, monkeypatch, profile=False)
    p = _claude(tmp_path)
    asyncio.run(p._prepare())
    text = appended(p._options())
    assert "MEMORY BLOCK" in text and "PROFILE BLOCK" not in text


@pytest.mark.parametrize("install", ["none", "unknown launcher", "cannot serve"])
def test_without_an_install_it_knows_the_chat_is_what_it_was(monkeypatch, tmp_path, install):
    # The provider passes its own environment on: a shell that already turns
    # Claude Code's memory off (a chat this runs inside) must not answer for it.
    monkeypatch.delenv("CLAUDE_CODE_DISABLE_AUTO_MEMORY", raising=False)
    if install == "none":
        _no_install(monkeypatch)
    elif install == "unknown launcher":
        # A launcher that starts modules some other way: not guessed at.
        _install(tmp_path, monkeypatch, last_statement=RUNS_SOMETHING_ELSE)
    else:
        # The prompt could be had but the server could not come up: the chat
        # is not told about tools it would not have.
        _install(tmp_path, monkeypatch, mcp=False)
    plugin = _pack_installed(monkeypatch, tmp_path)
    p = _claude(tmp_path)
    asyncio.run(p._prepare())
    o = p._options()
    assert set(o.mcp_servers) == {widgets.SERVER} and o.plugins == [{"type": "local", "path": plugin}]
    assert "divan:arxiv" in appended(o)
    # and nothing is allowed unasked on the strength of an install that is not there,
    # nor Claude Code's memory taken away for a memory that is not there
    assert p._session_allow == DRAWN and "CLAUDE_CODE_DISABLE_AUTO_MEMORY" not in o.env


def test_a_broken_install_is_not_started_for_every_chat(monkeypatch, tmp_path):
    _install(tmp_path, monkeypatch, mcp=False)
    asked = []
    real = hermes.section
    monkeypatch.setattr(hermes, "section", lambda cmd, cwd=None: asked.append(cwd) or real(cmd, cwd))
    for _ in range(3):
        assert hermes.attach("chat", str(tmp_path)) is None
    assert len(asked) == 1


def test_each_start_asks_again(monkeypatch, tmp_path):
    """Installed after the chat began: the next start of its tool has it. Gone
    again: the start after that is the skill pack, not half of Hermes."""
    plugin = _pack_installed(monkeypatch, tmp_path)
    _no_install(monkeypatch)
    p = _claude(tmp_path)
    asyncio.run(p._prepare())
    assert set(p._options().mcp_servers) == {widgets.SERVER}
    _install(tmp_path, monkeypatch)
    asyncio.run(p._prepare())
    assert hermes.SERVER in p._options().mcp_servers and not p._options().plugins
    _no_install(monkeypatch)
    asyncio.run(p._prepare())
    o = p._options()
    assert set(o.mcp_servers) == {widgets.SERVER} and o.plugins == [{"type": "local", "path": plugin}]
    assert "divan:arxiv" in appended(o)


def _shared(root: Path, monkeypatch, facts: str | None = "run") -> Path:
    """A computer's shared install at `root`, as a person's daemon finds it:
    the launcher inside the checkout, printing a store interpreter that is
    not there (only the swap to the install's environment makes it run), and
    the environment named by `installs/<key>/facts.json`. `facts`: "run", an
    interpreter that runs; "dead", one that may not be run; None, no record.
    Returns the environment's interpreter."""
    real = getattr(hermes.launcher, "unpatched", hermes.launcher)     # conftest keeps the real one aside
    tree = _install(root, monkeypatch)
    monkeypatch.setattr(hermes, "launcher", real)
    exe = tree / ".hermes" / "bin" / "hermes"
    exe.parent.mkdir(parents=True)
    exe.write_text((LAUNCHER % (sys.executable, str(tree), RUNS_MODULE))
                   .replace("[sys.executable,", "['/nonexistent/store/python3',"), encoding="utf-8")
    exe.chmod(0o755)
    py = root / "installs" / "abc" / "environments" / "g1" / "venv" / "bin" / "python3"
    if facts is not None:
        py.parent.mkdir(parents=True)
        py.write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n', encoding="utf-8")
        py.chmod(0o755 if facts == "run" else 0o644)
        (root / "installs" / "abc" / "facts.json").write_text(
            json.dumps({"packages": {"venv": {"environment": str(py.parent.parent)}}}), encoding="utf-8")
    monkeypatch.setenv(hermes.ROOT_ENV, str(root))
    # a `hermes` on the PATH is somebody else's and is never asked
    monkeypatch.setattr(hermes.shutil, "which", lambda name: "/usr/local/bin/hermes")
    return py


def test_a_person_runs_the_shared_install_on_its_own_home(monkeypatch, tmp_path):
    py = _shared(tmp_path / "opt-hermes", monkeypatch)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERMES_INSTALL_STATE_DIR", str(tmp_path / "state"))
    assert hermes.runtime(fresh=True)[0] == str(py)
    env = hermes.attach("chat-1", str(tmp_path)).server["env"]
    assert env["HERMES_HOME"] == str(tmp_path / "home")
    assert env["HERMES_INSTALL_STATE_DIR"] == str(tmp_path / "state")
    # `hermes sessions ...` runs the same way, on Hermes's own entry module
    cmd = hermes.cli()
    assert cmd[:3] == [str(py), "-I", "-c"]
    assert cmd[3].endswith("runpy.run_module('hermes_cli.main', run_name='__main__', alter_sys=True)")


@pytest.mark.parametrize("state", ["not installed", "no install record", "interpreter not runnable"])
def test_a_shared_install_not_usable_here_is_the_skill_pack(monkeypatch, tmp_path, state):
    root = tmp_path / "opt-hermes"
    if state == "not installed":
        monkeypatch.setenv(hermes.ROOT_ENV, str(root))
        monkeypatch.setattr(hermes, "_runtime", (0.0, None))
    else:
        _shared(root, monkeypatch, facts=None if state == "no install record" else "dead")
    assert hermes.runtime(fresh=True) is None and hermes.attach("chat-1", str(tmp_path)) is None
    plugin = _pack_installed(monkeypatch, tmp_path)
    p = _claude(tmp_path)
    asyncio.run(p._prepare())
    o = p._options()
    assert set(o.mcp_servers) == {widgets.SERVER} and o.plugins == [{"type": "local", "path": plugin}]


@pytest.mark.parametrize("agent, installed", [("user:reviewer", True), ("project:hermes", False)])
def test_only_the_hermes_this_app_installed_is_changed(monkeypatch, tmp_path, agent, installed):
    """Another agent, or a `hermes.md` somebody wrote for themselves: Hermes is
    not even started for it as Hermes. (Another agent keeps a memory of its own
    through the install, `test_agent_memory.py`; without one it is as it was.)"""
    def started(*a):
        raise AssertionError("Hermes was started for a chat that is not the app's Hermes")
    monkeypatch.setattr(hermes, "attach", started)
    _no_install(monkeypatch)
    p = _claude(tmp_path, agent=agent, installed=installed)
    asyncio.run(p._prepare())
    o = p._options()
    assert set(o.mcp_servers) == {widgets.SERVER} and "divan:arxiv" in appended(o)


@pytest.mark.skipif(not held.enabled(), reason="held CLIs are unix-only")
@pytest.mark.parametrize('transport', ['direct', 'held'])
def test_codex_is_started_with_the_same_server(monkeypatch, tmp_path, transport):
    from divan import tools
    from divan.providers.codex import CodexProvider

    _install(tmp_path, monkeypatch)
    fake = Path(__file__).with_name("fake_codex.py")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    logf = tmp_path / "cli.jsonl"
    def find_cli(name):
        assert name == 'codex'
        return str(fake)
    monkeypatch.setattr(tools, "find_cli", find_cli)
    monkeypatch.setattr(held, 'enabled', lambda: transport == 'held')
    monkeypatch.setenv("FAKE_LOG", str(logf))
    # The relay is `python -m divan.held` in the chat's folder: it must be this
    # tree's, also where an installed copy of the package would be found first.
    monkeypatch.setenv("PYTHONPATH", str(Path(held.__file__).resolve().parents[1]))

    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="fake", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id=None,
                         agent_prompt="You are Hermes", agent_name="account:hermes",
                         agent_installed=True, chat_id="hermes-codex")
    p = CodexProvider(cfg, emit, None)

    async def go():
        try:
            await p._ensure()
            # Still kept outside the daemon: the overrides must not make the
            # relay take the session for a subcommand and run it bare.
            assert ("hermes-codex" in held.live_keys()) == (transport == 'held')
        finally:
            await p.close()
            await held.stop("hermes-codex")
    asyncio.run(go())
    lines = [json.loads(l) for l in logf.read_text().splitlines()]
    argv = next(l["argv"] for l in lines if l["kind"] == "argv")
    # Each override is `key=<TOML>`; read back the way the tool reads them.
    given = {}
    for flag, pair in zip(argv[1::2], argv[2::2]):
        assert flag == "-c"
        key, _, value = pair.partition("=")
        given[key] = tomllib.loads(f"v = {value}")["v"]
    want = hermes.server("hermes-codex", hermes.runtime())
    key = f"mcp_servers.{hermes.SERVER}"
    assert given[f"{key}.command"] == want["command"]
    assert given[f"{key}.args"] == want["args"]
    assert given[f"{key}.env.DIVAN_CHAT_ID"] == "hermes-codex"
    # Hermes's memory is the only one on Codex too
    assert given["features.memories"] is False
    start = next(l["obj"] for l in lines if l["obj"].get("method") == "thread/start")
    assert "<available_skills>" in start["params"]["developerInstructions"]


def test_a_codex_subcommand_is_still_run_as_it_is():
    """Only `app-server` with nothing but overrides after it is a session."""
    session = ["app-server", "-c", "mcp_servers.x.command=\"y\""]
    assert not held._passthrough("codex", ["app-server"]) and not held._passthrough("codex", session)
    for args in (["app-server", "daemon"], ["app-server", "generate-json-schema", "--out", "x"],
                 ["app-server", "-c", "a=b", "daemon"], ["app-server", "--help"], ["mcp", "list"]):
        assert held._passthrough("codex", args), args


def test_the_agent_is_known_by_what_the_app_wrote_not_by_its_name(monkeypatch, tmp_path):
    """The store's Hermes is the one that is changed. A `hermes.md` the agent
    creator wrote into the same folder, or the store's own after the person
    rewrote it, is theirs."""
    folder = tmp_path / "accounts" / "default" / "agents"
    folder.mkdir(parents=True)
    monkeypatch.setattr(agents, "ACCOUNTS_DIR", tmp_path / "accounts")
    path = folder / "hermes.md"

    def written(text: str) -> dict:
        path.write_text(text, encoding="utf-8")
        return agents._one(path, "user")
    store = agents.bundle_file(agents._BY_ID["hermes"], ["arxiv"])
    assert agents.is_store_bundle(written(store))
    assert not agents.is_store_bundle(written("---\nname: hermes\n---\nYou are my own courier.\n"))
    assert not agents.is_store_bundle(written(store.replace("You are Hermes", "You are Hermes, my way")))
    assert not agents.is_store_bundle(None)


def test_a_chat_carries_that_answer_to_its_tool(tmp_path):
    from divan.config import Config
    from divan.db import DB
    from divan.session import ChatSession

    async def nothing(*a, **k):
        pass
    db = DB(tmp_path / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                          cwd=str(tmp_path))
    s = ChatSession(chat, db, Config(), nothing, nothing)
    s.agent_prompt = lambda chat: "You are Hermes"
    assert not s._make_provider(chat).cfg.agent_installed
    s.agent_installed = lambda chat: True
    assert s._make_provider(chat).cfg.agent_installed


def test_the_tools_a_chat_calls_are_hermes_own(monkeypatch, tmp_path):
    """Over the wire, as a tool would: what is offered, with which schema, and
    who answers."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    _install(tmp_path, monkeypatch)
    srv = hermes.server("chat-3", hermes.runtime())

    async def go():
        params = StdioServerParameters(command=srv["command"], args=srv["args"], env=srv["env"])
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = {t.name: t for t in (await s.list_tools()).tools}
                first = await s.call_tool("memory", {"target": "user", "operations": [{"action": "add", "content": "x"}]})
                second = await s.call_tool("memory", {"target": "memory", "operations": []})
                nowhere = await s.call_tool("memory", {"operations": [{"action": "add", "content": "x"}]})
                view = await s.call_tool("skill_view", {"name": "arxiv"})
                refused = [await s.call_tool("skill_view", {"name": n}) for n in ("missing", "bare-error", "raises")]
                return tools, first, second, nowhere, view, refused
    tools, first, second, nowhere, view, refused = asyncio.run(go())
    # Hermes's four, and not the shell the host already has
    assert set(tools) == {"skills_list", "skill_view", "skill_manage", "memory"}
    # the schema as Hermes wrote it, the inside of `operations` included
    assert tools["memory"].input_schema == MEMORY_SCHEMA
    one, two = (json.loads(r.content[0].text) for r in (first, second))
    assert one["target"] == "user" and one["operations"] == [{"action": "add", "content": "x"}]
    # a store read from disk for each call: another chat may have written since
    assert (one["store"], two["store"]) == (1, 2)
    # no target is Hermes's to refuse, not a write into the default store
    assert nowhere.is_error and "Nothing was written" in nowhere.content[0].text
    assert json.loads(view.content[0].text)["session"] == "chat-3" and not view.is_error
    # a refusal, in either shape Hermes gives one, and Hermes raising, all
    # reach the model as a failed call and leave the server answering
    assert [r.is_error for r in refused] == [True, True, True]
    assert "Hermes fell over" in refused[2].content[0].text


# ── Hermes's review after a turn ─────────────────────────────────────────────

REVIEW = {"memory_every": 3, "skills_every": 4,
          "prompts": {"memory": "M", "skills": "S", "both": "MS"}}


def _ev(kind: str, **data) -> dict:
    return {"event": kind, "data": data}


def test_a_review_is_due_on_hermes_counters():
    """Newest first, as the chat's events are read: messages count toward the
    memory review, model steps toward the skill review, each since its last
    review or since the chat itself last wrote there."""
    said = [_ev("message.user")] * 3
    review = lambda *scopes: _ev(hermes.REVIEW_EVENT, scopes=list(scopes))
    # a step is a turn's num_turns where the tool gives it, else a tool call
    claude_turn = [_ev("turn.done", num_turns=4), _ev("tool.use", tool="Bash")]
    codex_turn = [_ev("turn.done", num_turns=None)] + [_ev("tool.use", tool="shell")] * 4
    for steps in (claude_turn, codex_turn):
        assert hermes.due(REVIEW, [review("memory")] + said, [review("skills")] + steps) == set()
        assert hermes.due(REVIEW, said + [review("memory")], steps + [review("skills")]) == {"memory", "skills"}
    # a review counts only for what it reviewed
    assert hermes.due(REVIEW, said + [review("skills"), review("memory")], [review("skills")]) == {"memory"}
    # the chat writing memory or a skill itself starts that count again, on either tool's name for it
    wrote = [{"seq": n, **_ev("message.user")} for n in (9, 8, 7, 5, 4, 3)]
    assert hermes.due(REVIEW, wrote, [], {"memory": 7}) == set()
    assert hermes.due(REVIEW, wrote, [], {"memory": 2}) == {"memory"}
    assert hermes.due(REVIEW, [], codex_turn[:3] + [_ev("tool.use", tool="skill_manage")] + claude_turn) == set()
    # never reviewed: picked up modulo the interval, as Hermes resumes a session
    assert hermes.due(REVIEW, said * 2 + said[:2], []) == set()
    assert hermes.due(REVIEW, said * 3, []) == {"memory"}
    # an interval of 0 is Hermes's "off"
    assert hermes.due({**REVIEW, "memory_every": 0}, said + [review()], claude_turn + [review()]) == {"skills"}
    assert hermes.due(None, said, claude_turn) == set()


FAKE_REVIEW_CLI = '''#!%s
# A `codex app-server` that answers a review's requests and does nothing in its turn.
import json, sys
seen = {"argv": sys.argv[1:], "requests": []}
json.dump(seen, open(%r, "w"))
for line in sys.stdin:
    m = json.loads(line)
    seen["requests"].append(m)
    json.dump(seen, open(%r, "w"))
    result = {"thread/fork": {"thread": {"id": "fork-1"}}, "turn/start": {"turn": {"id": "t1"}}}
    if "id" in m:
        print(json.dumps({"id": m["id"], "result": result.get(m.get("method"), {})}), flush=True)
    if m.get("method") == "turn/start":
        print(json.dumps({"method": "turn/completed", "params": {"turn": {"id": "t1", "status": "completed"}}}), flush=True)
'''


def test_a_claude_review_is_the_chat_itself_with_tools_refused_where_called(tmp_path):
    """On Claude Code the review is the chat's own session, resumed as a copy
    that is not saved, with the chat's own options: what was sent before the
    review's prompt is then read from the prompt cache. What it may call is
    decided when it calls, in every permission mode."""
    from claude_agent_sdk import PermissionResultAllow

    srv = {"command": "hermes-python", "args": ["host.py", "serve"], "env": {"DIVAN_HERMES_REVIEW": "memory"}}
    for mode in ("bypass", "ask"):
        p = _claude(tmp_path)
        p.cfg.perm_mode = mode
        p.cfg.mcp_servers = {"divan-hermes": {"command": "hermes-python", "args": ["host.py", "serve"], "env": {}}}
        p._session_id = "sess-1"
        chat, review = p._options(), p._review_options(srv)
        assert (review.system_prompt, appended(review), review.model, review.permission_mode, review.tools) == \
               (chat.system_prompt, appended(chat), chat.model, chat.permission_mode, chat.tools)
        assert set(review.mcp_servers) == set(chat.mcp_servers)
        assert review.mcp_servers["divan-hermes"]["env"] == {"DIVAN_HERMES_REVIEW": "memory"}
        assert review.resume == "sess-1" and review.fork_session
        assert "no-session-persistence" in review.extra_args

        gate = review.hooks["PreToolUse"][0]
        assert gate.matcher is None
        said = lambda tool: asyncio.run(gate.hooks[0]({"tool_name": tool}, None, None))
        assert said("mcp__divan-hermes__memory") == {} and said("Read") == {}
        # loading a held-back tool's definition is how the chat reaches Hermes's writes
        assert said("ToolSearch") == {}
        for tool in ("Bash", "Write", "mcp__claude_ai_Gmail__send"):
            assert said(tool)["hookSpecificOutput"]["permissionDecision"] == "deny"
        if mode == "ask":
            # and a chat that asks the phone does not ask it about a review
            assert isinstance(asyncio.run(review.can_use_tool("mcp__divan-hermes__skill_view", {}, None)),
                              PermissionResultAllow)
            assert not isinstance(asyncio.run(review.can_use_tool("Edit", {}, None)), PermissionResultAllow)


REVIEW_GUARDS = {
    "tools/skill_provenance.py": '''
import contextvars
BACKGROUND_REVIEW = "background_review"
_origin = contextvars.ContextVar("origin", default="foreground")
def set_current_write_origin(o):
    return _origin.set(o)
def get_current_write_origin():
    return _origin.get()
_attended = contextvars.ContextVar("attended", default=False)
def set_review_attended(a):
    return _attended.set(a)
def is_unattended_review():
    return _origin.get() == BACKGROUND_REVIEW and not _attended.get()
''',
    "tools/skill_manager_guards.py": '''
def _reset_background_review_read_marks():
    pass
''',
}


def test_a_review_server_offers_what_hermes_review_may_use(monkeypatch, tmp_path):
    """Served for a review, the tools are those of Hermes's review whitelist
    and every call is made as Hermes's review makes it, so that Hermes's own
    guards for an unattended review are the ones that answer."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    tree = _install(tmp_path, monkeypatch)
    for rel, text in REVIEW_GUARDS.items():
        (tree / rel).write_text(text, encoding="utf-8")
    # Hermes's stand-in reports the write origin a call was made under, and
    # whether its unattended-review gate would stage a memory removal
    (tree / "model_tools.py").write_text(MODEL_TOOLS.replace(
        '"session": session_id})',
        '"session": session_id, "origin": __import__("tools.skill_provenance").skill_provenance'
        '.get_current_write_origin(), "unattended": __import__("tools.skill_provenance")'
        '.skill_provenance.is_unattended_review()})'), encoding="utf-8")
    srv = hermes.server("chat-4", hermes.runtime())

    async def called(scopes, tool):
        params = StdioServerParameters(command=srv["command"], args=srv["args"],
                                       env={**srv["env"], "DIVAN_HERMES_REVIEW": scopes})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return await s.call_tool(tool, {"target": "user", "operations": []})

    async def go(scopes):
        params = StdioServerParameters(command=srv["command"], args=srv["args"],
                                       env={**srv["env"], "DIVAN_HERMES_REVIEW": scopes})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = {t.name for t in (await s.list_tools()).tools}
                view = json.loads((await s.call_tool("skill_view", {"name": "arxiv"})).content[0].text)
                return tools, view["origin"], view["unattended"]
    tools, origin, unattended = asyncio.run(go("skills"))
    # the chat's own tools, so that the review reads the chat from the cache
    assert tools == {"skills_list", "skill_view", "skill_manage", "memory"} and origin == "background_review"
    # attended: Hermes's guards apply, but memory is tidied without an approval nobody gives here
    assert unattended is False
    # and a tool left out of the list is refused where it is called
    assert asyncio.run(called("skills", "memory")).is_error
    assert not asyncio.run(called("memory,skills", "memory")).is_error


def test_a_codex_review_runs_beside_none_of_the_persons_servers(monkeypatch, tmp_path):
    """Codex's review would load every server of the person's config. Each is
    turned off by name, and one whose name Codex cannot address stops the
    review instead of running beside it."""
    from divan import tools
    from divan.providers.codex import CodexProvider

    seen = tmp_path / "argv.json"
    cli = tmp_path / "codex"
    cli.write_text(FAKE_REVIEW_CLI % (sys.executable, str(seen), str(seen)), encoding="utf-8")
    cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
    def find_cli(name):
        assert name == "codex"
        return str(cli)
    monkeypatch.setattr(tools, "find_cli", find_cli)
    monkeypatch.setattr("divan.providers.codex._default_model", lambda: "gpt")
    home = tmp_path / "codex-home"
    home.mkdir()

    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="gpt", effort=None, perm_mode="bypass", cwd=str(tmp_path),
                         session_id="thread-1", account_home=str(home))
    p = CodexProvider(cfg, emit, None)
    srv = {"command": "hermes-python", "args": ["host.py", "serve"], "env": {}}

    (home / "config.toml").write_text('[mcp_servers.github]\ncommand = "gh"\n', encoding="utf-8")
    assert asyncio.run(p.review("PROMPT", srv)) == []
    got = json.loads(seen.read_text())
    argv, asked = got["argv"], {m.get("method"): m.get("params") for m in got["requests"]}
    assert argv[0] == "app-server" and "mcp_servers.github.enabled=false" in argv
    assert asked["thread/fork"]["threadId"] == "thread-1" and asked["thread/fork"]["ephemeral"] is True
    assert asked["turn/start"]["threadId"] == "fork-1" and asked["turn/start"]["input"][0]["text"] == "PROMPT"

    seen.unlink()
    (home / "config.toml").write_text('[mcp_servers."my.server"]\ncommand = "x"\n', encoding="utf-8")
    assert asyncio.run(p.review("PROMPT", srv)) is None and not seen.exists()


CURATOR = '''
import json
CONSOLIDATE = %s
def get_consolidate():
    return CONSOLIDATE
def maybe_run_curator(idle_for_seconds=None, on_summary=None):
    on_summary("curator: idle " + str(idle_for_seconds))
    return {"auto_transitions": {"checked": 3, "archived": 1}}
'''


@pytest.mark.parametrize("consolidate", [False, True])
def test_hermes_curator_runs_by_hermes_own_schedule(monkeypatch, tmp_path, consolidate):
    """The curator is asked for through Hermes's own scheduled entry point,
    which decides by Hermes's interval and idle time; its model pass, which
    nothing here can run, keeps it from being started at all."""
    tree = _install(tmp_path, monkeypatch)
    (tree / "agent" / "curator.py").write_text(CURATOR % consolidate, encoding="utf-8")
    out = hermes.upkeep(7200.4)
    if consolidate:
        assert out["ran"] is False and "consolidate" in out["why"]
    else:
        assert out == {"ran": True, "summary": ["curator: idle 7200.0"], "auto": {"checked": 3, "archived": 1}}


def test_a_skills_note_goes_with_the_next_message_once(tmp_path):
    """Hermes's note on skills that changed since the chat's prompt was built
    rides behind the next message, as Hermes delivers it, and is then what
    the chat was last told."""
    import tempfile
    from divan.config import Config
    from divan.db import DB
    from divan.providers.base import Provider, TurnResult
    from divan.session import ChatSession

    sent = []

    class Fake(Provider):
        async def run(self, prompt, attachments=None):
            sent.append(prompt)
            self.submitted_delivery_id = self.delivery_id
            return TurnResult("sess", None, None, 1, 1)

        async def interrupt(self):
            pass

        async def close(self):
            pass

        async def catalog(self):
            return {}

    async def nothing(*a, **k):
        pass

    db = DB(tmp_path / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                          cwd=tempfile.mkdtemp())
    s = ChatSession(chat, db, Config(), nothing, nothing)
    s.provider = Fake(ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=chat["cwd"],
                                     session_id=None), nothing, None)
    s.provider.skills_note = "[System: The skills available in this conversation changed.]"

    async def go():
        await s._turn("first", None)
        await s._turn("second", None)
    asyncio.run(go())
    assert sent[0].startswith("first") and sent[0].endswith("changed.]") and sent[1] == "second"
    assert s.provider.skills_told.endswith("changed.]") and s.provider.skills_note is None



def test_a_persons_hermes_has_a_gateway_to_write_sessions_through(monkeypatch, tmp_path):
    """On a computer where each person's daemon is a launchd daemon there is no
    GUI session, Hermes's own start of a gateway refuses there, and its
    importer and deleter, which write through one, fail. So a person's daemon
    starts the gateway before the first of them (once, then it is believed for
    a while), waits until Hermes finds it, and goes without when it cannot be
    had; the owner's daemon, and the commands that only read, are left alone."""
    import subprocess as real
    import time as real_time
    from types import SimpleNamespace
    ran, started = [], []
    state = {"codes": [], "child": None, "terminated": False}

    class Child:
        def __init__(self, argv, **kw):
            started.append((argv, kw))

        def poll(self):
            return state["child"]

        def terminate(self):
            state["terminated"] = True

    def run(argv, **kw):
        ran.append(tuple(argv[1:]))
        if argv[1:3] == ["gateway", "ensure"]:
            codes = state["codes"]
            return SimpleNamespace(returncode=codes.pop(0) if len(codes) > 1 else codes[0])
        return SimpleNamespace(returncode=0, stdout="Deleted.", stderr="")

    def fresh(*codes, child=None):
        """No answer believed yet; `gateway ensure` answers these in turn, the last for good."""
        monkeypatch.setattr(hermes, "_gateway_seen", (0.0, False))
        state.update(codes=list(codes), child=child, terminated=False)
        started.clear()
        ran.clear()

    delete = ("sessions", "delete", "a", "--yes")
    monkeypatch.setattr(hermes, "subprocess", SimpleNamespace(
        run=run, Popen=Child, DEVNULL=real.DEVNULL, SubprocessError=real.SubprocessError))
    monkeypatch.setattr(hermes, "time", SimpleNamespace(monotonic=real_time.monotonic, sleep=lambda s: None))
    monkeypatch.setattr(hermes, "cli", lambda: ["hermes"])
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.delenv(hermes.ROOT_ENV, raising=False)

    # the owner's own Hermes starts its gateway itself
    fresh(7)
    assert hermes._hermes(*delete) == (0, "Deleted.")
    assert ran == [delete] and not started

    # a command that only reads needs none
    monkeypatch.setenv(hermes.ROOT_ENV, str(tmp_path))
    hermes._hermes("sessions", "list")
    assert ran[-1] == ("sessions", "list") and not started

    # a person's: none is running, so one is started and waited for, then the command runs
    fresh(7, 5, 0)
    assert hermes._hermes(*delete) == (0, "Deleted.")
    assert len(started) == 1
    argv, kw = started[0]
    assert argv == ["hermes", "gateway", "run", "--quiet", "--idle-exit"] and kw["start_new_session"]
    assert [r[:2] for r in ran] == [("gateway", "ensure")] * 3 + [("sessions", "delete")]
    assert (tmp_path / "home" / "logs" / "gateway-stdio.log").is_file()

    # believed for a while: the next command does not ask again
    ran.clear()
    hermes._hermes("sessions", "import", "--from", "claude", "f")
    assert ran == [("sessions", "import", "--from", "claude", "f")]

    # one that is already running, or starting (by Hermes or an earlier start), is waited for, not doubled
    fresh(5, 5, 0)
    assert hermes._hermes(*delete) == (0, "Deleted.") and not started
    # a start that lost the race to one that is starting has exited, and the other one is used
    fresh(7, 5, 0, child=1)
    assert hermes._hermes(*delete) == (0, "Deleted.") and len(started) == 1

    # one that cannot be had is not waited for again by each session of the same sync
    fresh(7, child=1)
    assert hermes._hermes("sessions", "import", "--from", "claude", "f") is None
    assert hermes._hermes(*delete) is None
    assert len(started) == 1 and not [r for r in ran if r[0] == "sessions"] and not state["terminated"]

    # one that stays up and never answers is stopped, not left holding the lock
    monkeypatch.setattr(hermes, "GATEWAY_START_S", 0)
    fresh(7)
    assert hermes._hermes(*delete) is None and state["terminated"]


def test_chats_are_kept_in_hermes_session_store(monkeypatch, tmp_path):
    """Hermes's own importer takes each session of a Hermes chat in once per
    change, the older copy going first so the new one keeps its title; a
    session from a sign-in the pool moved away from stays, with the chat's
    beginning in it; a session Hermes refused is not offered again until it
    changes; a chat that is gone here goes there too."""
    monkeypatch.setattr(hermes, "sessions_file", lambda: tmp_path / "map.json")
    from divan import claude_memory
    cwd = str(tmp_path / "proj")
    homes = {None: tmp_path / "claude", "claude-b": tmp_path / "acct-b"}

    def transcript(home, sid):
        f = home / "projects" / claude_memory.sanitize(cwd) / f"{sid}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}", encoding="utf-8")
        return f
    first, second = transcript(homes[None], "s1"), transcript(homes["claude-b"], "s2")
    calls, n = [], iter(range(1, 100))

    down = []

    def fake(*args):
        calls.append(args[1:2] + args[-1:])
        if args[1] != "import":
            return 0, "Deleted."
        if down:
            return None                     # the importer could not run: not a refusal
        if args[-1].endswith("bad.jsonl"):
            return 1, "Error: No user/assistant conversation turns found in it"
        return 0, f"Imported Claude Code session as h{next(n)}"
    monkeypatch.setattr(hermes, "_hermes", fake)

    def home_of(provider, account):
        if account == "gone":
            raise KeyError(account)
        return str(homes[account])
    chat = {"id": "c1", "agent_id": "user:hermes", "provider": "claude", "account_id": "claude-b",
            "provider_session_id": "s2", "cwd": cwd,
            "session_ids": json.dumps({"claude:default-claude": "s1", "claude:claude-b": "s2"})}
    gone = {**chat, "id": "c3", "session_ids": "{}", "account_id": "gone"}
    other = {**chat, "id": "c2", "agent_id": None}
    sync = lambda chats, busy=frozenset(): hermes.sync_sessions(chats, home_of, set(busy))

    # both sign-ins' sessions; a chat on a sign-in that is gone does not stop the rest
    assert sync([gone, chat, other]) == 2
    assert set(calls) == {("import", str(first)), ("import", str(second))}
    assert sync([chat]) == 0 and len(calls) == 2          # unchanged: not again
    os.utime(second, (second.stat().st_mtime + 5,) * 2)
    assert sync([chat], busy={"c1"}) == 0                         # mid-turn: next hour
    assert sync([chat]) == 1
    hid = json.loads((tmp_path / "map.json").read_text())["c1"]["s2"]["hermes_id"]
    assert calls[2:] == [("delete", "--yes"), ("import", str(second))] and hid == "h3"

    # a failure to run is tried again next hour, not taken for a refusal
    down.append(1)
    os.utime(first, (first.stat().st_mtime + 5,) * 2)
    assert sync([chat]) == 0 and "s1" not in json.loads((tmp_path / "map.json").read_text())["c1"]
    down.clear()
    assert sync([chat]) == 1
    calls.clear()

    bad = transcript(homes[None], "bad")
    refused = {**chat, "id": "c4", "provider_session_id": "bad", "session_ids": "{}", "account_id": None}
    assert sync([chat, refused]) == 0 and sync([chat, refused]) == 0
    assert calls.count(("import", str(bad))) == 1                   # refused once, not every hour

    assert sync([]) == 0 and json.loads((tmp_path / "map.json").read_text()) == {}
    assert calls.count(("delete", "--yes")) == 2                    # both of c1's; nothing for the refused one
