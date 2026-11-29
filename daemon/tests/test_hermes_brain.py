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
import stat
import sys
import tomllib
from pathlib import Path

import pytest

from divan import agents, hermes
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider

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
def get_tool_definitions(quiet_mode=False):
    return [{"type": "function", "function": {"name": n, "description": "Hermes " + n, "parameters": s}}
            for n, s in SCHEMAS.items()]
def handle_function_call(name, args, session_id=None):
    if args.get("name") == "missing":
        return json.dumps({"success": False, "error": "Skill 'missing' not found."})
    return json.dumps({"success": True, "tool": name, "args": args, "session": session_id})
''' % json.dumps(MEMORY_SCHEMA)

MEMORY_TOOL = '''
import json
LOADS = 0
class Store:
    def __init__(self, n):
        self.n = n
    def format_for_system_prompt(self, kind):
        return "MEMORY BLOCK" if kind == "memory" else None
def load_on_disk_store():
    global LOADS
    LOADS += 1
    return Store(LOADS)
def memory_tool(target="memory", operations=None, store=None, **other):
    return json.dumps({"success": True, "store": store.n, "target": target, "operations": operations})
'''

PROMPT_BUILDER = '''
SKILLS_GUIDANCE = "SKILLS GUIDANCE."
def build_memory_guidance(memory_enabled=True, profile_enabled=True, *, skill_manage_available=True):
    return "MEMORY GUIDANCE."
def build_skills_system_prompt(available_tools=None, available_toolsets=None):
    return "## Skills\\n<available_skills>\\n  - arxiv: Search papers.\\n</available_skills>"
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


def _install(tmp_path: Path, monkeypatch, last_statement: str = RUNS_MODULE) -> Path:
    tree = tmp_path / "hermes-agent"
    for rel, text in (("model_tools.py", MODEL_TOOLS), ("tools/memory_tool.py", MEMORY_TOOL),
                      ("agent/prompt_builder.py", PROMPT_BUILDER),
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


def _claude(tmp_path: Path, agent: str = "user:hermes", perm: str = "ask") -> ClaudeProvider:
    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="sonnet", effort=None, perm_mode=perm, cwd=str(tmp_path), session_id=None,
                         agent_prompt="You are Hermes. Skills available to you: divan:arxiv",
                         agent_name=agent, chat_id="chat-1")
    return ClaudeProvider(cfg, emit, None)


def test_a_hermes_chat_on_claude_gets_hermes_itself(monkeypatch, tmp_path):
    _install(tmp_path, monkeypatch)
    _pack_installed(monkeypatch, tmp_path)
    p = _claude(tmp_path)
    asyncio.run(p._prepare())
    o = p._options()
    srv = o.mcp_servers["hermes"]
    assert srv["type"] == "stdio" and srv["args"][-2:] == [str(hermes.HOST), "serve"]
    assert srv["env"] == {"DIVAN_CHAT_ID": "chat-1"}
    # Hermes's own sections, in Hermes's order, after who the agent is here
    text = o.system_prompt["append"]
    marks = ["You are Hermes", "MEMORY GUIDANCE. SKILLS GUIDANCE.", "MEMORY BLOCK", "<available_skills>"]
    assert [text.index(m) for m in marks] == sorted(text.index(m) for m in marks)
    # one skill library, not two: the pack's list and its plugin are gone
    assert "divan:arxiv" not in text and not o.plugins
    # reading skills is not asked about; writing still is
    assert {"mcp__hermes__skills_list", "mcp__hermes__skill_view"} <= p._session_allow
    assert not {"mcp__hermes__memory", "mcp__hermes__skill_manage"} & p._session_allow


@pytest.mark.parametrize("install", ["none", "unknown launcher"])
def test_without_an_install_it_knows_the_chat_is_what_it_was(monkeypatch, tmp_path, install):
    if install == "none":
        _no_install(monkeypatch)
    else:
        # A launcher that starts modules some other way: not guessed at.
        _install(tmp_path, monkeypatch, last_statement=RUNS_SOMETHING_ELSE)
    plugin = _pack_installed(monkeypatch, tmp_path)
    p = _claude(tmp_path)
    asyncio.run(p._prepare())
    o = p._options()
    assert not o.mcp_servers and o.plugins == [{"type": "local", "path": plugin}]
    assert "divan:arxiv" in o.system_prompt["append"]
    assert not p._session_allow


def test_another_agent_never_starts_hermes(monkeypatch, tmp_path):
    def started(chat_id):
        raise AssertionError("Hermes was started for a chat that is not Hermes's")
    monkeypatch.setattr(hermes, "attach", started)
    p = _claude(tmp_path, agent="user:reviewer")
    asyncio.run(p._prepare())
    assert not p._options().mcp_servers


def test_codex_is_started_with_the_same_server(monkeypatch, tmp_path):
    from divan import tools
    from divan.providers.codex import CodexProvider

    _install(tmp_path, monkeypatch)
    fake = Path(__file__).with_name("fake_codex.py")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    logf = tmp_path / "cli.jsonl"
    monkeypatch.setattr(tools, "find_cli", lambda name: str(fake))
    monkeypatch.setenv("FAKE_LOG", str(logf))
    monkeypatch.setenv("DIVAN_HELD", "0")

    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="fake", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id=None,
                         agent_prompt="You are Hermes", agent_name="account:hermes", chat_id="chat-2")
    p = CodexProvider(cfg, emit, None)

    async def go():
        await p._ensure()
        await p.close()
    asyncio.run(go())
    lines = [json.loads(l) for l in logf.read_text().splitlines()]
    argv = next(l["argv"] for l in lines if l["kind"] == "argv")
    # Each override is `key=<TOML>`; read back the way the tool reads them.
    given = {}
    for flag, pair in zip(argv[1::2], argv[2::2]):
        assert flag == "-c"
        key, _, value = pair.partition("=")
        given[key] = tomllib.loads(f"v = {value}")["v"]
    want = hermes.server("chat-2", hermes.runtime())
    assert given["mcp_servers.hermes.command"] == want["command"]
    assert given["mcp_servers.hermes.args"] == want["args"]
    assert given["mcp_servers.hermes.env.DIVAN_CHAT_ID"] == "chat-2"
    start = next(l["obj"] for l in lines if l["obj"].get("method") == "thread/start")
    assert "<available_skills>" in start["params"]["developerInstructions"]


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
                view = await s.call_tool("skill_view", {"name": "arxiv"})
                missing = await s.call_tool("skill_view", {"name": "missing"})
                return tools, first, second, view, missing
    tools, first, second, view, missing = asyncio.run(go())
    # Hermes's four, and not the shell the host already has
    assert set(tools) == {"skills_list", "skill_view", "skill_manage", "memory"}
    # the schema as Hermes wrote it, the inside of `operations` included
    assert tools["memory"].input_schema == MEMORY_SCHEMA
    one, two = (json.loads(r.content[0].text) for r in (first, second))
    assert one["target"] == "user" and one["operations"] == [{"action": "add", "content": "x"}]
    # a store read from disk for each call: another chat may have written since
    assert (one["store"], two["store"]) == (1, 2)
    assert json.loads(view.content[0].text)["session"] == "chat-3" and not view.is_error
    # Hermes's refusal reaches the model as a failed call, not as a result
    assert missing.is_error
