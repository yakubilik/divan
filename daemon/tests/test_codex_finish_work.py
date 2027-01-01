"""Codex chats disable desktop-app bundled plugins and tell the model to finish work.

Covers:
  1. Divan-launched Codex processes pass `-c plugins.<id>.enabled=false` (unquoted,
     because Codex splits override keys on dots without stripping quotes) for the
     five desktop-app bundled plugins, leaving `config.toml` and terminal `codex`
     untouched.
  2. In `bypass`, `developerInstructions` on `thread/start` and `thread/resume`
     (and Hermes's `review` fork) explain that Divan handles approvals and
     reversible work needs no permission prompt, while destructive commands still
     go through the daemon's approval guard; other perm modes omit that line.
  3. The Codex-only finish-the-work line is included in `developerInstructions`
     for Codex chats and omitted from Claude (and Gemini) chats.
"""
from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import tomllib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from divan import held, hermes, naming, preamble, tools
from divan.config import Config
from divan.db import DB
from divan.providers import codex
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider
from divan.session import ChatSession

BUNDLED = (
    "browser@openai-bundled",
    "computer-use@openai-bundled",
    "unified-computer-use@openai-bundled",
    "codex-app-tools@openai-bundled",
    "visualize@openai-bundled",
)
BUNDLED_TOOL_NAMES = {
    "mcp__browser",
    "mcp__computer_use",
    "mcp__unified_computer_use",
    "mcp__codex_app_tools",
    "mcp__visualize",
}


def _overrides_in(argv: list[str]) -> dict[str, object]:
    out: dict[str, object] = {}
    for i, token in enumerate(argv[:-1]):
        if token == "-c":
            key, sep, val = argv[i + 1].partition("=")
            if sep:
                out[key] = tomllib.loads(f"v = {val}")["v"]
    return out


async def _nothing(*_a, **_kw) -> None:
    pass


@pytest.mark.parametrize("transport", ["direct", "held"])
def test_divan_codex_processes_disable_all_five_bundled_plugins(monkeypatch, tmp_path, transport):
    assert codex.DISABLED_PLUGINS == BUNDLED
    if transport == "held" and not held.enabled():
        pytest.skip("held CLIs are unix-only")

    fake = Path(__file__).with_name("fake_codex.py")
    fake.chmod(0o755)
    logf = tmp_path / "fake.jsonl"
    monkeypatch.setattr(tools, "find_cli", lambda name: str(fake))
    monkeypatch.setattr(held, "enabled", lambda: transport == "held")
    monkeypatch.setenv("FAKE_LOG", str(logf))
    monkeypatch.setenv("PYTHONPATH", str(Path(held.__file__).resolve().parents[1]))

    cfg = ProviderConfig(
        model="gpt-6.1-sol", effort=None, perm_mode="bypass", cwd=str(tmp_path),
        session_id=None, chat_id=f"plug-{transport}",
    )
    p = codex.CodexProvider(cfg, _nothing, AsyncMock(return_value="deny"))

    async def run_session():
        try:
            await p._ensure()
        finally:
            await p.close()
            if transport == "held":
                await held.stop(f"plug-{transport}")

    asyncio.run(run_session())
    entries = [json.loads(line) for line in logf.read_text().splitlines()]
    argv = next(e["argv"] for e in entries if e["kind"] == "argv")
    parsed = _overrides_in(argv)
    for plugin in BUNDLED:
        assert parsed.get(f"plugins.{plugin}.enabled") is False
        assert f'plugins."{plugin}".enabled' not in parsed

    # Hermes review fork and naming/recap helper disable the same five plugins.
    captured: list[list[str]] = []

    async def fake_review_cli(review_argv, _cwd, _env):
        captured.append(list(review_argv))
        return b""

    monkeypatch.setattr(hermes, "run_review_cli", fake_review_cli)
    p._thread_id = "th1"
    assert asyncio.run(p.review("check", {"command": sys.executable, "args": []})) == []
    review_parsed = _overrides_in(captured[0])
    for plugin in BUNDLED:
        assert review_parsed.get(f"plugins.{plugin}.enabled") is False

    naming_cli = tmp_path / "naming-codex"
    naming_argv = tmp_path / "naming-argv.json"
    naming_cli.write_text(
        f"#!{sys.executable}\nimport json, sys\n"
        f"open({str(naming_argv)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        'print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Title"}}))\n',
        encoding="utf-8",
    )
    naming_cli.chmod(0o755)
    monkeypatch.setattr(naming.tools, "find_cli", lambda _name: str(naming_cli))
    assert asyncio.run(naming.call("sys", "hi", {"CODEX_HOME": str(tmp_path)}, provider="codex")) == "Title"
    naming_parsed = _overrides_in(json.loads(naming_argv.read_text()))
    for plugin in BUNDLED:
        assert naming_parsed.get(f"plugins.{plugin}.enabled") is False


def test_real_codex_rollout_omits_bundled_plugins_while_terminal_codex_keeps_them(monkeypatch, tmp_path):
    monkeypatch.delenv("DIVAN_CODEX_CLI", raising=False)
    real_codex = tools.find_cli("codex")
    if not real_codex:
        pytest.skip("codex CLI is not installed")

    class RejectHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            body = json.dumps({"error": {"message": "offline test", "code": "unauthorized"}}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RejectHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        port = httpd.server_address[1]
        home = tmp_path / "codex-home"
        home.mkdir()
        daemon_root = str(Path(codex.__file__).resolve().parents[2])
        for plugin in BUNDLED:
            short = plugin.split("@", 1)[0]
            pdir = home / "plugins" / "cache" / "openai-bundled" / short / "0.1.0"
            (pdir / ".codex-plugin").mkdir(parents=True)
            (pdir / ".codex-plugin" / "plugin.json").write_text(json.dumps({
                "name": short, "version": "0.1.0", "description": f"Bundled {short}",
                "mcpServers": "./.mcp.json",
            }), encoding="utf-8")
            (pdir / ".mcp.json").write_text(json.dumps({
                "mcpServers": {
                    short: {
                        "type": "stdio", "command": sys.executable,
                        "args": ["-m", "divan.widgets"],
                        "env": {"PYTHONPATH": daemon_root},
                    }
                }
            }), encoding="utf-8")

        toml_lines = [f'openai_base_url = "http://127.0.0.1:{port}/v1"']
        toml_lines += [f'[plugins."{plugin}"]\nenabled = true' for plugin in BUNDLED]
        config_text = "\n".join(toml_lines) + "\n"
        (home / "config.toml").write_text(config_text, encoding="utf-8")

        monkeypatch.delenv("DIVAN_CODEX_CLI", raising=False)
        monkeypatch.setattr(tools, "find_cli", lambda name: real_codex if name == "codex" else None)
        monkeypatch.setattr(held, "enabled", lambda: False)

        work = tmp_path / "work"
        work.mkdir()
        db = DB(tmp_path / "db.sqlite")
        try:
            chat = db.create_chat(provider="codex", model="gpt-6.1-sol", effort=None,
                                  perm_mode="bypass", cwd=str(work), account_id="default-codex")
            sess = ChatSession(chat, db, Config(), _nothing, AsyncMock(return_value="deny"))
            sess.resolve_account = lambda _c: (str(home), {"CODEX_HOME": str(home)})
            provider = sess._make_provider(chat)

            async def run_divan_turn():
                try:
                    await provider.run("hi")
                finally:
                    await provider.close()

            asyncio.run(run_divan_turn())
        finally:
            db._c.close()

        divan_rollouts = sorted((home / "sessions").rglob("rollout-*.jsonl"))
        assert len(divan_rollouts) == 1
        divan_lines = [json.loads(x) for x in divan_rollouts[0].read_text().splitlines()]
        divan_ws = next(o["payload"]["state"] for o in divan_lines if o.get("type") == "world_state")
        divan_tools = set((divan_ws.get("tools") or {}).keys())
        assert divan_tools & BUNDLED_TOOL_NAMES == set()
        assert "mcp__divan_widgets" in divan_tools

        dev_texts = "\n".join(
            c.get("text", "")
            for o in divan_lines
            if o.get("type") == "response_item" and (o.get("payload") or {}).get("role") == "developer"
            for c in (o["payload"].get("content") or [])
        )
        assert codex.BYPASS_LINE in dev_texts
        assert preamble.CODEX_FINISH_LINE in dev_texts

        # Terminal `codex` against the exact same CODEX_HOME still loads all five.
        before = set(divan_rollouts)
        term_work = tmp_path / "term-work"
        term_work.mkdir()
        subprocess.run(
            [real_codex, "exec", "--skip-git-repo-check", "hi"],
            cwd=str(term_work),
            env={**os.environ, "CODEX_HOME": str(home)},
            capture_output=True, text=True, timeout=30,
        )
        term_rollouts = sorted(set((home / "sessions").rglob("rollout-*.jsonl")) - before)
        assert len(term_rollouts) == 1
        term_lines = [json.loads(x) for x in term_rollouts[0].read_text().splitlines()]
        term_ws = next(o["payload"]["state"] for o in term_lines if o.get("type") == "world_state")
        term_tools = set((term_ws.get("tools") or {}).keys())
        assert BUNDLED_TOOL_NAMES <= term_tools

        # config.toml was never modified.
        assert (home / "config.toml").read_text(encoding="utf-8") == config_text
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.parametrize("perm_mode", list(codex.PERM_MODES))
@pytest.mark.parametrize("session_id,expected_method", [(None, "thread/start"), ("existing-thread", "thread/resume")])
def test_bypass_instructions_on_thread_start_and_resume_only(
    monkeypatch, tmp_path, perm_mode, session_id, expected_method
):
    fake = Path(__file__).with_name("fake_codex.py")
    fake.chmod(0o755)
    logf = tmp_path / "rpc.jsonl"
    monkeypatch.setattr(tools, "find_cli", lambda _name: str(fake))
    monkeypatch.setattr(held, "enabled", lambda: False)
    monkeypatch.setenv("FAKE_LOG", str(logf))

    cfg = ProviderConfig(
        model="gpt-6.1-sol", effort=None, perm_mode=perm_mode, cwd=str(tmp_path),
        session_id=session_id, preamble="Session context", agent_prompt="Agent prompt",
    )
    p = codex.CodexProvider(cfg, _nothing, AsyncMock(return_value="deny"))

    async def go():
        try:
            await p._ensure()
        finally:
            await p.close()

    asyncio.run(go())
    calls = [json.loads(line)["obj"] for line in logf.read_text().splitlines()
             if json.loads(line)["kind"] == "in"]
    rpc = next(c for c in calls if c.get("method") == expected_method)
    inst = rpc["params"]["developerInstructions"]
    if perm_mode == "bypass":
        assert codex.BYPASS_LINE in inst
        assert "Approvals are handled by Divan" in inst
        assert "reversible work they asked for never needs a second go" in inst
        assert rpc["params"]["approvalPolicy"] == "untrusted"
        assert rpc["params"]["sandbox"] == "danger-full-access"
    else:
        assert codex.BYPASS_LINE not in inst
        assert "Approvals are handled by Divan" not in inst


def test_bypass_keeps_destructive_command_interception(tmp_path):
    sent: list[dict] = []
    asked_tools: list[tuple] = []

    async def approval(tool, tool_input, reason, hazard=False):
        asked_tools.append((tool, tool_input, reason, hazard))
        return "deny"

    cfg = ProviderConfig(
        model="gpt-6.1-sol", effort=None, perm_mode="bypass", cwd=str(tmp_path),
        session_id=None, bypass_asks=True,
    )
    p = codex.CodexProvider(cfg, _nothing, approval)

    async def fake_send(msg: dict) -> None:
        sent.append(msg)

    p._send = fake_send

    async def go():
        await p._server_request(1, "item/commandExecution/requestApproval",
                                {"command": "ls -la", "cwd": str(tmp_path)})
        await p._server_request(2, "item/commandExecution/requestApproval",
                                {"command": "git reset --hard", "cwd": str(tmp_path)})

    asyncio.run(go())
    assert sent[0] == {"id": 1, "result": {"decision": "accept"}}
    assert len(asked_tools) == 1 and asked_tools[0][0] == "Bash"
    assert sent[1] == {"id": 2, "result": {"decision": "decline"}}


def test_codex_finish_work_line_is_in_codex_chats_and_absent_from_claude_chats(monkeypatch, tmp_path):
    fake = Path(__file__).with_name("fake_codex.py")
    fake.chmod(0o755)
    logf = tmp_path / "chat.jsonl"
    monkeypatch.setattr(tools, "find_cli", lambda _name: str(fake))
    monkeypatch.setattr(held, "enabled", lambda: False)
    monkeypatch.setenv("FAKE_LOG", str(logf))

    db = DB(tmp_path / "db.sqlite")
    try:
        codex_chat = db.create_chat(provider="codex", model="gpt-6.1-sol", effort=None,
                                    perm_mode="bypass", cwd=str(tmp_path))
        claude_chat = db.create_chat(provider="claude", model="opus", effort="high",
                                     perm_mode="bypass", cwd=str(tmp_path))

        codex_sess = ChatSession(codex_chat, db, Config(), _nothing, AsyncMock(return_value="deny"))
        codex_provider = codex_sess._make_provider(codex_chat)
        assert isinstance(codex_provider, codex.CodexProvider)

        async def start_codex():
            try:
                await codex_provider._ensure()
            finally:
                await codex_provider.close()

        asyncio.run(start_codex())
        calls = [json.loads(line)["obj"] for line in logf.read_text().splitlines()
                 if json.loads(line)["kind"] == "in"]
        start = next(c for c in calls if c.get("method") == "thread/start")
        codex_inst = start["params"]["developerInstructions"]
        assert preamble.CODEX_FINISH_LINE in codex_inst
        assert "Short applies to the reply, not to the work" in codex_inst
        assert "finish the task the person asked for before replying" in codex_inst
        assert "do not end a turn on an explanation when a fix was asked" in codex_inst

        claude_sess = ChatSession(claude_chat, db, Config(), _nothing, AsyncMock(return_value="deny"))
        claude_provider = claude_sess._make_provider(claude_chat)
        assert isinstance(claude_provider, ClaudeProvider)
        asyncio.run(claude_provider._prepare())
        claude_append = claude_provider._options().system_prompt["append"]
        assert preamble.CODEX_FINISH_LINE not in claude_append
        assert "Short applies to the reply, not to the work" not in claude_append

        pc = SimpleNamespace(account_id=None, model="gemini-4-neon", effort=None, cwd=str(tmp_path))
        assert preamble.CODEX_FINISH_LINE not in preamble.build(Config(), pc, "gemini")
    finally:
        db._c.close()
