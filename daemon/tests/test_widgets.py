"""Every chat gets the widgets server, and the server draws only what it can.

The cards themselves are drawn by the clients from the tool call's input
(`app/src/components/widget.tsx`, `web/src/components/Widget.tsx`); what the
daemon owns is that the server is there for both tools, asked about by
nobody, and that a call it says "shown" to has an input a card can be drawn
from.
"""
import asyncio
import json
import subprocess
import sys
import tomllib

from divan import widgets
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider

RECIPE = {"title": "Menemen", "servings": 2,
          "ingredients": [{"name": "egg", "amount": 3}, {"name": "salt"}],
          "steps": [{"text": "Cook the peppers.", "timer_seconds": 300}, {"text": "Add the eggs."}]}


def _cfg(tmp_path, **kw) -> ProviderConfig:
    return ProviderConfig(model="sonnet", effort=None, perm_mode="ask", cwd=str(tmp_path),
                          session_id=None, chat_id="chat-1", **kw)


async def _emit(*a, **k):
    pass


def test_the_schema_refuses_what_a_card_cannot_be_drawn_from():
    assert widgets.check("recipe_display_v0", RECIPE) is None
    bad = {
        "recipe_display_v0": {"title": "x", "ingredients": [], "steps": [{"text": "a"}]},
        "chart_display_v0": {"type": "line", "labels": ["a", "b"], "series": [{"values": [1]}]},
        "quiz_display_v0": {"questions": [{"question": "q", "options": ["a", "b"], "answer": 2}]},
        "options_card_display_v0": {"options": [{"label": "only one"}]},
        "message_compose_v1": {"to": ["a@b.c"]},
        "weather_display_v0": {"location": "Izmir", "current": {"temp": "warm"}},
        "comparison_card_display_v0": {"criteria": ["price"], "items": [{"name": "a", "values": []},
                                                                        {"name": "b", "values": ["1"]}]},
        "nope_display_v0": {},
    }
    for name, args in bad.items():
        assert widgets.check(name, args), name
        text, failed = widgets.call(name, args)
        assert failed and text.startswith("Not shown"), name
    # every tool's schema is itself a valid one, and the list stays small:
    # it is paid for in every chat's context
    from jsonschema import Draft202012Validator
    for _desc, schema in widgets.TOOLS.values():
        Draft202012Validator.check_schema(schema)
    listed = widgets.answer({"id": 1, "method": "tools/list"})["result"]["tools"]
    assert len(json.dumps(listed)) < 12000


def test_the_server_speaks_mcp_over_stdio():
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "recipe_display_v0", "arguments": RECIPE}}]
    srv = widgets.server()
    out = subprocess.run([srv["command"], *srv["args"]], input="".join(json.dumps(m) + "\n" for m in msgs),
                         capture_output=True, text=True, timeout=30, env={**srv["env"]})
    replies = [json.loads(line) for line in out.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3]
    assert replies[0]["result"]["serverInfo"]["name"] == "divan-widgets"
    assert "recipe_display_v0" in {t["name"] for t in replies[1]["result"]["tools"]}
    assert replies[2]["result"]["isError"] is False


def test_a_claude_chat_gets_the_widgets_unasked(tmp_path):
    p = ClaudeProvider(_cfg(tmp_path), _emit, None)
    asyncio.run(p._prepare())
    srv = p._options().mcp_servers[widgets.SERVER]
    assert srv["type"] == "stdio" and srv["args"] == widgets.server()["args"] == ["-P", "-m", "divan.widgets"]
    assert p._session_allow == {f"mcp__divan-widgets__{t}" for t in widgets.TOOLS}


def test_a_codex_chat_gets_the_widgets_unasked(tmp_path, monkeypatch):
    """The overrides the app-server is started with, read back as Codex reads them."""
    from divan.providers import codex

    seen = {}

    async def spawn(*argv, **kw):
        seen["argv"] = list(argv)
        raise RuntimeError("stop here")

    monkeypatch.setenv("DIVAN_CODEX_CLI", sys.executable)
    monkeypatch.setattr(codex.held, "enabled", lambda: False)
    monkeypatch.setattr(codex.asyncio, "create_subprocess_exec", spawn)
    p = codex.CodexProvider(_cfg(tmp_path), _emit, None)
    try:
        asyncio.run(p._ensure())
    except RuntimeError:
        pass
    argv = seen["argv"]
    given = {}
    for flag, pair in zip(argv[2::2], argv[3::2]):
        assert flag == "-c"
        key, _, value = pair.partition("=")
        given[key] = tomllib.loads(f"v = {value}")["v"]
    assert given["mcp_servers.divan-widgets.args"] == widgets.server()["args"] == ["-P", "-m", "divan.widgets"]
    assert given["mcp_servers.divan-widgets.default_tools_approval_mode"] == "approve"


def test_a_codex_widget_call_reaches_the_clients_as_claude_names_it(tmp_path):
    from divan.providers import codex

    events = []

    async def emit(kind, data, persist):
        events.append((kind, data))

    p = codex.CodexProvider(_cfg(tmp_path), emit, None)
    p._started_items, p._seg_text, p._segment, p._streamed, p._carried = set(), [], 0, 0, False
    item = {"type": "mcpToolCall", "id": "i1", "server": "divan-widgets", "tool": "recipe_display_v0",
            "arguments": RECIPE}
    asyncio.run(p._item(item, started=True))
    assert ("tool.use", {"id": "i1", "tool": "mcp__divan-widgets__recipe_display_v0", "input": RECIPE}) in events


def test_every_chat_is_told_the_widgets_are_there(tmp_path):
    from divan import preamble
    from divan.config import Config

    for tool in ("claude", "codex"):
        text = preamble.build(Config(), _cfg(tmp_path), tool)
        assert text.count(preamble.WIDGETS_LINE) == 1, tool


def test_the_server_reads_and_writes_utf8_whatever_the_locale():
    """A Windows console's code page cannot decode every UTF-8 byte (0x81 is
    nothing in cp1252): a draft with one such letter used to end the server."""
    srv = widgets.server()
    body = "Ma\u0101ori draft"  # UTF-8 C4 81: 0x81 is no character in cp1252
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
           "params": {"name": "nope_display_v0", "arguments": {"body": body}}}
    out = subprocess.run([srv["command"], *srv["args"]], input=(json.dumps(msg, ensure_ascii=False) + "\n").encode(),
                         capture_output=True, timeout=30, env={**srv["env"], "PYTHONIOENCODING": "cp1252"})
    reply = json.loads(out.stdout.decode("utf-8"))
    assert reply["id"] == 1 and reply["result"]["isError"] is True, out.stderr


def test_a_reader_without_cards_gets_the_card_as_text(tmp_path, monkeypatch):
    """Another agent reading the chat through the bridge sees what the card said,
    and nothing of a call the server refused."""
    import sqlite3
    from divan import mcp_bridge as mb

    monkeypatch.setenv("DIVAN_HOME", str(tmp_path))
    db = sqlite3.connect(tmp_path / "db.sqlite")
    db.executescript("""
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT, provider TEXT, status TEXT,
          archived INTEGER, cwd TEXT, task TEXT, done TEXT, last_preview TEXT,
          created_at REAL, updated_at REAL, project_id TEXT);
        CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT,
          type TEXT, payload TEXT, ts REAL);
        INSERT INTO chats VALUES ('wid00001', 'dinner', 'claude', 'idle', 0, '/x', '', '', '', 1, 2, NULL);
    """)
    rows = [("message.user", {"text": "a recipe please"}),
            ("tool.use", {"id": "t1", "tool": f"mcp__{widgets.SERVER}__recipe_display_v0", "input": RECIPE}),
            ("tool.use", {"id": "t0", "tool": f"mcp__{widgets.SERVER}__recipe_display_v0", "input": {"title": "Refused"}}),
            ("tool.result", {"id": "t0", "output": "Not shown", "is_error": True}),
            ("tool.use", {"id": "t2", "tool": "Bash", "input": {"command": "ls"}}),
            ("message.assistant", {"text": "Menemen, the card is above."}),
            ("turn.done", {})]
    for i, (typ, data) in enumerate(rows):
        db.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                   ("wid00001", typ, json.dumps(data), i + 1))
    db.commit()
    db.close()
    texts = [m["text"] for m in mb.read_chat("wid00001")["messages"]]
    # the call the server refused is not read as a card
    assert len(texts) == 3 and texts[1].startswith("[recipe card: Menemen]") and "egg" in texts[1]
    answer = mb.chat_result("wid00001")["answer"]
    assert answer.startswith("[recipe card: Menemen]") and "Refused" not in answer


def test_a_hermes_review_is_not_given_the_widgets(tmp_path):
    p = ClaudeProvider(_cfg(tmp_path), _emit, None)
    asyncio.run(p._prepare())
    p._session_id = "s1"
    review = p._review_options({"command": "hermes-python", "args": ["host.py", "serve"], "env": {}})
    assert widgets.SERVER not in review.mcp_servers


def test_python_helpers_load_divans_own_modules_in_a_folder_with_a_local_divan(tmp_path, monkeypatch):
    """Opening a chat in a folder that carries its own `divan/` package or
    stdlib-named `.py` file still runs the daemon's own Python helpers."""
    import os
    import shutil
    import tempfile
    from pathlib import Path
    from divan import held
    from divan.providers import codex
    from divan.talk.enginelink import EngineLink

    project = tmp_path / "project"
    (project / "divan").mkdir(parents=True)
    marker = tmp_path / "local_loaded"
    local_code = f"from pathlib import Path\nPath({str(marker)!r}).write_text('local')\nraise SystemExit('local module ran')\n"
    (project / "divan" / "__init__.py").write_text(local_code, encoding="utf-8")
    (project / "divan" / "widgets.py").write_text(local_code, encoding="utf-8")
    (project / "divan" / "held.py").write_text(local_code, encoding="utf-8")
    (project / "json.py").write_text(local_code, encoding="utf-8")

    # 1. Widgets MCP server started with cwd=project.
    srv = widgets.server()
    assert "-P" in srv["args"]
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "recipe_display_v0", "arguments": RECIPE}}
    clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    out = subprocess.run(
        [srv["command"], *srv["args"]],
        input="".join(json.dumps(m) + "\n" for m in (init, call)),
        capture_output=True, text=True, timeout=30, cwd=str(project),
        env={**clean_env, **srv["env"]},
    )
    assert out.returncode == 0, out.stderr
    replies = [json.loads(line) for line in out.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2]
    assert replies[1]["result"]["isError"] is False
    assert not marker.exists()

    # 2. Claude relay script + detached holder started with cwd=project, and original PYTHONPATH restored for CLI.
    monkeypatch.setenv("DIVAN_HELD", "1")
    if held.enabled():
        # Unix socket paths are capped at 104 bytes on macOS; keep the held dir short even under deep TMPDIRs.
        base_held = held.held_dir()
        if len(str(base_held / "w" / "c-claude.sock")) > 90:
            hdir = Path(tempfile.mkdtemp(prefix="dvh-", dir="/tmp"))
        else:
            hdir = base_held / "w"
            hdir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(held.ENV_DIR, str(hdir))
        monkeypatch.delenv("PYTHONPATH", raising=False)
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        cli_dump = tmp_path / "cli_env.json"
        fake_py = tmp_path / "fake_cli_impl.py"
        fake_py.write_text(
            "import json, os, sys\n"
            f"open({str(cli_dump)!r}, 'w', encoding='utf-8').write("
            "json.dumps({'pp': os.environ.get('PYTHONPATH'), 'args': sys.argv[1:]}))\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    if msg.get('type') == 'control_request':\n"
            "        sys.stdout.write(json.dumps({'type': 'control_response', 'response': "
            "{'subtype': 'success', 'request_id': msg.get('request_id'), 'response': {}}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "        break\n"
            "    if msg.get('method') == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'id': msg['id'], 'result': {'capabilities': {}}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "        break\n",
            encoding="utf-8",
        )
        fake_cli = tmp_path / "fake_cli"
        fake_cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake_py}" "$@"\n', encoding="utf-8")
        fake_cli.chmod(0o755)
        try:
            script = held.relay_script()
            renv = {**clean_env, **held.relay_env("c-claude", "claude", str(fake_cli), fresh=True)}
            r_claude = subprocess.run(
                [script, "--input-format", "stream-json"],
                input='{"type":"control_request","request_id":"1","request":{"subtype":"initialize"}}\n',
                capture_output=True, text=True, timeout=30, cwd=str(project), env=renv,
            )
            asyncio.run(held.stop("c-claude"))
            assert r_claude.returncode == 0, r_claude.stderr
            assert "control_response" in r_claude.stdout
            assert json.loads(cli_dump.read_text(encoding="utf-8"))["pp"] is None
            assert not marker.exists()

            # 3. Codex held relay argv started with cwd=project.
            seen_codex: dict = {}

            async def capture_codex(*argv, **kw):
                seen_codex["argv"] = list(argv)
                seen_codex["env"] = dict(kw["env"])
                seen_codex["cwd"] = kw["cwd"]
                raise RuntimeError("captured")

            monkeypatch.setenv("DIVAN_CODEX_CLI", str(fake_cli))
            monkeypatch.setattr(codex.held, "enabled", lambda: True)
            monkeypatch.setattr(codex.asyncio, "create_subprocess_exec", capture_codex)
            cp = codex.CodexProvider(_cfg(project), _emit, None)
            try:
                asyncio.run(cp._ensure())
            except RuntimeError:
                pass
            assert seen_codex["argv"][:4] == [sys.executable, "-P", "-m", "divan.held"]
            assert seen_codex["cwd"] == str(project)
            cli_dump.unlink(missing_ok=True)
            r_codex = subprocess.run(
                seen_codex["argv"],
                input='{"id": 1, "method": "initialize", "params": {}}\n',
                capture_output=True, text=True, timeout=30, cwd=str(project),
                env={k: v for k, v in seen_codex["env"].items()},
            )
            asyncio.run(held.stop("chat-1"))
            assert r_codex.returncode == 0, r_codex.stderr
            assert "capabilities" in r_codex.stdout
            assert json.loads(cli_dump.read_text(encoding="utf-8"))["pp"] is None
            assert not marker.exists()
        finally:
            asyncio.run(held.stop("c-claude"))
            asyncio.run(held.stop("chat-1"))
            shutil.rmtree(hdir, ignore_errors=True)

    # 4. Talk engine helper command runs with -P and Divan's own package path.
    seen_talk: dict = {}

    class _DummyProc:
        pid = 424242
        returncode = 0

    async def capture_talk(*argv, **kw):
        seen_talk["argv"] = list(argv)
        seen_talk["env"] = dict(kw["env"])
        seen_talk["cwd"] = kw.get("cwd")
        return _DummyProc()

    import divan.talk.enginelink as enginelink_mod
    monkeypatch.setattr(enginelink_mod.asyncio, "create_subprocess_exec", capture_talk)
    link = EngineLink(tmp_path / "talk-home")
    asyncio.run(link._start())
    assert seen_talk["argv"][:4] == [sys.executable, "-P", "-m", "divan.talk.engine"]
    r_talk_probe = subprocess.run(
        [sys.executable, "-P", "-c", "import json, divan; print(divan.__file__)"],
        capture_output=True, text=True, timeout=15, cwd=str(project), env=seen_talk["env"],
    )
    assert r_talk_probe.returncode == 0, r_talk_probe.stderr
    assert str(project) not in r_talk_probe.stdout
    assert not marker.exists()
