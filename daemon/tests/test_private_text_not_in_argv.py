"""What a chat says and what an agent remembers never goes in a program's arguments.

Anyone on this computer reads every program's arguments with `ps`. So the
words of a chat or a meeting, the owner's profile and an agent's memory reach
a CLI on its stdin, or in a file only this user can read: never in its argv.
"""
from __future__ import annotations

import asyncio
import json
import stat
import sys
import tempfile
from pathlib import Path

import pytest
from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

from divan import config, hermes, naming, tools
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider, appended
from divan.providers.codex import CodexProvider
from divan.providers.gemini import GeminiProvider

HERE = Path(__file__).parent
SAID = "the owner's words about the quarterly numbers"
PROFILE = "USER PROFILE: lives in Ankara, prefers short answers"
MEMORY = "MEMORY: the staging password rotates on Fridays"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="scripted CLIs are shell scripts")


def _nowhere_in(argv: list[str], *texts: str) -> bool:
    return not any(t in a for a in argv for t in texts)


async def _nothing(*_a, **_k):
    pass


def _script(path: Path, body: str) -> str:
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def _named(tmp_path, monkeypatch, provider: str) -> tuple[str | None, dict]:
    seen = tmp_path / "seen.json"
    answer = ('print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Numbers"}}))'
              if provider == "codex" else 'print(json.dumps({"result": "Numbers"}))')
    cli = _script(tmp_path / provider, "import json, os, sys\n"
                  "json.dump({'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd()}, "
                  f"open({str(seen)!r}, 'w'))\n" + answer + "\n")
    monkeypatch.setattr(naming.tools, "find_cli", lambda name: cli)
    got = asyncio.run(naming.call(SAID, "Name this chat.", {"CODEX_HOME": str(tmp_path)}, provider=provider))
    return got, json.loads(seen.read_text())


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_a_title_or_a_meeting_note_is_asked_on_stdin(tmp_path, monkeypatch, provider):
    got, run = _named(tmp_path, monkeypatch, provider)
    assert got == "Numbers" and run["stdin"] == SAID
    assert _nowhere_in(run["argv"], SAID)


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_a_title_is_asked_in_a_folder_of_the_daemons_own_home(tmp_path, monkeypatch, provider):
    # Not the shared temp folder: a CLI reads settings and MCP files from the
    # folders above the one it runs in, and any user may write there.
    _, run = _named(tmp_path, monkeypatch, provider)
    assert Path(run["cwd"]).resolve().parent == (config.CONFIG_DIR / "tmp").resolve()


def test_a_claude_chat_is_told_its_memory_in_a_file_only_its_user_reads(tmp_path):
    cfg = ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id="s1",
                         preamble="You are read on a phone.", agent_prompt=f"{PROFILE}\n\n{MEMORY}")
    p = ClaudeProvider(cfg, _nothing, _nothing)
    srv = {"command": "hermes-python", "args": ["host.py", "serve"], "env": {}}
    for options in (p._options(), p._review_options(srv)):
        options.cli_path = "/usr/bin/true"
        argv = SubprocessCLITransport(prompt="", options=options)._build_command()
        assert _nowhere_in(argv, PROFILE, MEMORY)
        assert "You are read on a phone." in appended(options) and MEMORY in appended(options)
        path = Path(options.extra_args["append-system-prompt-file"])
        i = argv.index("--append-system-prompt-file")
        assert argv[i + 1] == str(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


FAKE_REVIEW = '''import json, sys
seen = {"argv": sys.argv[1:], "requests": []}
for line in sys.stdin:
    m = json.loads(line)
    seen["requests"].append(m)
    json.dump(seen, open(%r, "w"))
    result = {"thread/fork": {"thread": {"id": "fork-1"}}, "turn/start": {"turn": {"id": "t1"}}}
    if "id" in m:
        print(json.dumps({"id": m["id"], "result": result.get(m.get("method"), {})}), flush=True)
    if m.get("method") == "turn/start":
        item = {"type": "mcpToolCall", "id": "c1", "server": %r, "tool": "memory", "status": "completed",
                "arguments": {"action": "add"}, "result": {"content": [{"type": "text", "text": "Saved"}]}}
        print(json.dumps({"method": "item/completed", "params": {"item": item}}), flush=True)
        print(json.dumps({"method": "turn/completed", "params": {"turn": {"id": "t1", "status": "completed"}}}), flush=True)
'''


def test_a_codex_chat_and_its_review_are_told_on_stdin(tmp_path, monkeypatch):
    fake = HERE / "fake_codex.py"
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "cli.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("DIVAN_CODEX_CLI", str(fake))
    monkeypatch.setattr("divan.providers.codex._default_model", lambda: "gpt")
    cfg = ProviderConfig(model="gpt", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id=None,
                         agent_prompt=f"{PROFILE}\n\n{MEMORY}", account_home=str(tmp_path / "codex-home"))
    p = CodexProvider(cfg, _nothing, _nothing)

    async def chat():
        try:
            await p._ensure()
        finally:
            await p.close()
    asyncio.run(chat())
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    argv = next(line["argv"] for line in lines if line["kind"] == "argv")
    start = next(line["obj"]["params"] for line in lines if line["obj"].get("method") == "thread/start")
    assert _nowhere_in(argv, PROFILE, MEMORY) and MEMORY in start["developerInstructions"]

    seen = tmp_path / "review.json"
    review = _script(tmp_path / "codex", FAKE_REVIEW % (str(seen), hermes.SERVER))
    monkeypatch.setattr(tools, "find_cli", lambda name: review)
    srv = {"command": "hermes-python", "args": ["host.py", "serve"], "env": {}}
    messages = asyncio.run(p.review("Review the memory.", srv))
    run = json.loads(seen.read_text())
    fork = next(m["params"] for m in run["requests"] if m.get("method") == "thread/fork")
    assert _nowhere_in(run["argv"], PROFILE, MEMORY)
    assert fork["threadId"] == "th1" and MEMORY in fork["developerInstructions"]
    assert [m["role"] for m in messages] == ["assistant", "tool"]


def test_a_gemini_chat_is_told_on_stdin(tmp_path, monkeypatch):
    fake = HERE / "fake_gemini.py"
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "cli.jsonl"
    monkeypatch.setenv("DIVAN_GEMINI_CLI", str(fake))
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("DIVAN_CLAUDE_HOME", tempfile.mkdtemp(prefix="dv-claude-"))
    home = tmp_path / "gemini-home"
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(
        json.dumps({"token": {"refresh_token": "1//test"}}))
    cwd = tmp_path / "work"
    cwd.mkdir()
    cfg = ProviderConfig(model="gemini-4-neon-low", effort=None, perm_mode="ask", cwd=str(cwd), session_id=None,
                         agent_prompt=f"{PROFILE}\n\n{MEMORY}", account_home=str(home))
    p = GeminiProvider(cfg, _nothing, _nothing)

    async def go():
        try:
            return await asyncio.wait_for(p.run(SAID), 20)
        finally:
            await p.close()
    assert not asyncio.run(go()).is_error
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    new = next(m for m in lines if m.get("method") == "session/new")
    assert _nowhere_in(lines[0]["argv"], SAID, PROFILE, MEMORY)
    assert MEMORY in json.dumps(new["params"]) and SAID in json.dumps(lines)
