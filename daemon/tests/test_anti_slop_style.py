"""House style stays free of the AI-slop punctuation it forbids, sits last in
every provider's system prompt, loads local language style packs, avoids
re-appending systemPrompt on Gemini resume, reminds Gemini on every turn, and
keeps Hermes attached on added accounts even when a stale bundle exists in
~/.claude/agents/hermes.md.

    .venv/bin/python -m pytest -q tests/test_anti_slop_style.py
"""
from __future__ import annotations

import asyncio
import json
import re
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import accounts, agents, lang, preamble  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.db import DB  # noqa: E402
from divan.providers.base import ProviderConfig  # noqa: E402
from divan.providers.claude import ClaudeProvider  # noqa: E402
from divan.providers.codex import CodexProvider  # noqa: E402
from divan.providers.gemini import GeminiProvider  # noqa: E402
from divan.session import ChatSession  # noqa: E402


async def _nothing(*_a, **_k) -> None:
    pass


def test_house_style_does_not_model_the_formatting_it_forbids():
    text = preamble.house_style()
    assert text
    assert "\u2014" not in text, "house_style.md must not use em-dashes"
    assert "\u2013" not in text, "house_style.md must not use en-dashes"
    assert ";" not in text, "house_style.md must not use semicolons"
    assert "**" not in text, "house_style.md must not use bold markdown"
    assert not re.search(r"(?m)^[-*]\s+\*\*[^*]+\*\*", text)


def test_style_block_and_reminder_load_language_pack_and_fall_back(tmp_path, monkeypatch):
    pack_dir = tmp_path / "lang" / "tr" / "daemon"
    pack_dir.mkdir(parents=True)
    (pack_dir / "style.json").write_text(json.dumps({
        "prompt": "LOCAL STYLE GUIDE FOR PACK",
        "reminder": "Write plain everyday prose.\nNo dashes.",
    }), encoding="utf-8")
    monkeypatch.setenv("DIVAN_LANG_DIR", str(tmp_path / "lang"))
    lang.reset()
    try:
        cfg = Config()
        cfg.language = "tr"
        block = preamble.style_block(cfg)
        assert block.startswith("<house-style>") and block.endswith("</house-style>")
        assert "LOCAL STYLE GUIDE FOR PACK" in block
        assert block.index("Lead with the answer") < block.index("LOCAL STYLE GUIDE FOR PACK")

        rem = preamble.style_reminder("tr")
        assert rem == "Write plain everyday prose. No dashes." and "\n" not in rem

        # Missing pack or English falls back cleanly.
        assert "German" in preamble.style_reminder("de")
        assert "plain spoken" in preamble.style_reminder("")
        assert "Turkish" in preamble.style_reminder("", "Turkish")
        cfg_en = Config()
        cfg_en.language = "en"
        assert "LOCAL STYLE GUIDE FOR PACK" not in preamble.style_block(cfg_en)
    finally:
        lang.reset()


def test_every_provider_places_style_after_context_agent_and_instructions(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "machine_instructions", lambda: "MACHINE-RULES-BLOCK")
    (tmp_path / "CLAUDE.md").write_text("PROJECT-RULES-BLOCK", encoding="utf-8")

    pc = ProviderConfig(
        model="m", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id=None,
        preamble="CONTEXT-BLOCK", agent_prompt="AGENT-BLOCK", style="<house-style>STYLE-BLOCK</house-style>",
    )

    claude_append = (ClaudeProvider(pc, _nothing, _nothing)._options().system_prompt or {}).get("append", "")
    assert claude_append.index("CONTEXT-BLOCK") < claude_append.index("AGENT-BLOCK") < claude_append.index("STYLE-BLOCK")

    codex_inst = CodexProvider(pc, _nothing, _nothing)._developer_instructions()
    assert codex_inst.index("CONTEXT-BLOCK") < codex_inst.index("AGENT-BLOCK") < codex_inst.index("STYLE-BLOCK")

    gem_inst = GeminiProvider(pc, _nothing, _nothing)._instructions()
    assert (gem_inst.index("CONTEXT-BLOCK") < gem_inst.index("AGENT-BLOCK")
            < gem_inst.index("MACHINE-RULES-BLOCK") < gem_inst.index("PROJECT-RULES-BLOCK")
            < gem_inst.index("STYLE-BLOCK"))


def test_session_splits_preamble_and_style_for_every_provider(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    cfg = Config()
    cfg.allowed_roots = [str(tmp_path)]
    for prov in ("claude", "codex", "gemini"):
        chat = db.create_chat(provider=prov, model="m", effort=None, perm_mode="bypass", cwd=str(tmp_path))
        s = ChatSession(chat, db, cfg, _nothing, _nothing)
        pc = s._make_provider(chat).cfg
        assert "<session-context>" in (pc.preamble or "")
        assert "<house-style>" not in (pc.preamble or "")
        assert "<house-style>" in (pc.style or "")


def test_claude_prompt_hook_adds_plain_prose_cue_when_style_is_set(tmp_path):
    pc = ProviderConfig(model="m", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id=None,
                        language="tr", style="<house-style>STYLE</house-style>")
    p = ClaudeProvider(pc, _nothing, _nothing)
    out = asyncio.run(p._prompt_hook({"hook_event_name": "UserPromptSubmit"}, None, None))
    line = out["hookSpecificOutput"]["additionalContext"]
    assert "Turkish" in line and "no em-dashes, semicolons or bold" in line
    assert "\n" not in line and len(line) < 160


def test_gemini_resume_does_not_reappend_system_prompt_and_turn_gets_style_reminder(tmp_path, monkeypatch):
    fake = Path(__file__).with_name("fake_gemini.py")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    logf = tmp_path / "cli.jsonl"
    monkeypatch.setenv("DIVAN_LANG_DIR", str(tmp_path / "no-lang"))
    monkeypatch.setenv("DIVAN_CLAUDE_HOME", str(tmp_path / "claude-home"))
    (tmp_path / "claude-home").mkdir()
    lang.reset()
    monkeypatch.setenv("FAKE_LOG", str(logf))
    monkeypatch.setenv("DIVAN_GEMINI_CLI", str(fake))

    gem_home = tmp_path / "gem-home"
    (gem_home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (gem_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(
        json.dumps({"token": {"refresh_token": "1//test"}}), encoding="utf-8")

    async def allow(*_a, **_k):
        return "allow"

    def make(session_id):
        pc = ProviderConfig(
            model="gemini-4-neon-high", effort=None, perm_mode="ask", cwd=str(tmp_path),
            session_id=session_id, preamble="PREAMBLE", style="<house-style>STYLE-END</house-style>",
            language="tr", account_home=str(gem_home),
        )
        return GeminiProvider(pc, _nothing, allow)

    async def go():
        p1 = make(None)
        res1 = await asyncio.wait_for(p1.run("hello"), 20)
        assert not res1.is_error, res1.error
        await p1.close()

        sent1 = [json.loads(l) for l in logf.read_text().splitlines()]
        new_req = next(m for m in sent1 if m.get("method") == "session/new")
        assert new_req["params"]["_meta"]["antigravity"]["systemPrompt"]["append"].endswith("STYLE-END</house-style>")
        prompt1 = next(m for m in sent1 if m.get("method") == "session/prompt")
        blocks = prompt1["params"]["prompt"]
        assert blocks[0]["text"] == "hello"
        assert len(blocks) == 2 and blocks[1]["text"].startswith("<style-reminder>")
        assert "Turkish" in blocks[1]["text"]

        p2 = make(res1.session_id)
        res2 = await asyncio.wait_for(p2.run("next"), 20)
        assert not res2.is_error, res2.error
        await p2.close()

        sent2 = [json.loads(l) for l in logf.read_text().splitlines()][len(sent1):]
        resume_req = next(m for m in sent2 if m.get("method") == "session/resume")
        assert "_meta" not in resume_req["params"], "session/resume must not re-append systemPrompt"

    try:
        asyncio.run(go())
    finally:
        lang.reset()


def test_added_account_uses_installed_hermes_over_stale_machine_bundle(tmp_path, monkeypatch):
    accts = tmp_path / "accounts"
    default_agents = accts / "default" / "agents"
    default_agents.mkdir(parents=True)
    machine_claude = tmp_path / "machine-claude"
    (machine_claude / "agents").mkdir(parents=True)
    added_home = accts / "gemini-123"
    added_home.mkdir(parents=True)

    monkeypatch.setattr(agents, "ACCOUNTS_DIR", accts)
    monkeypatch.setattr(agents, "DEFAULT_AGENTS", default_agents)
    monkeypatch.setattr(agents, "PANEL_AGENTS", tmp_path / "panel-agents")
    monkeypatch.setattr(agents, "machine_home", lambda p: machine_claude)

    store_text = agents.bundle_file(agents._BY_ID["hermes"], ["arxiv"])
    (default_agents / "hermes.md").write_text(store_text, encoding="utf-8")
    # Stale bundle left in ~/.claude/agents/hermes.md must not hide the app-installed Hermes.
    (machine_claude / "agents" / "hermes.md").write_text(store_text, encoding="utf-8")

    found = agents.find("user:hermes", str(added_home), str(tmp_path))
    assert found is not None
    assert found["installed"] is True
    assert agents.is_store_bundle(found) is True
    assert Path(found["path"]).resolve() == (default_agents / "hermes.md").resolve()

    # Added Claude accounts symlink <account_home>/agents or <account_home>/agents/hermes.md
    # to ~/.claude/agents; both symlink shapes must still resolve to DEFAULT_AGENTS/hermes.md.
    dir_link_home = accts / "claude-dirlink"
    dir_link_home.mkdir()
    (dir_link_home / "agents").symlink_to(machine_claude / "agents", target_is_directory=True)
    found_dir = agents.find("user:hermes", str(dir_link_home), str(tmp_path))
    assert found_dir and found_dir["installed"] is True and agents.is_store_bundle(found_dir)
    assert Path(found_dir["path"]).resolve() == (default_agents / "hermes.md").resolve()

    file_link_home = accts / "claude-filelink"
    (file_link_home / "agents").mkdir(parents=True)
    (file_link_home / "agents" / "hermes.md").symlink_to(machine_claude / "agents" / "hermes.md")
    found_file = agents.find("user:hermes", str(file_link_home), str(tmp_path))
    assert found_file and found_file["installed"] is True and agents.is_store_bundle(found_file)
    assert Path(found_file["path"]).resolve() == (default_agents / "hermes.md").resolve()

    # Built-in account when cwd is $HOME hits ~/.claude/agents before DEFAULT_AGENTS;
    # a stale store bundle there must still yield to DEFAULT_AGENTS/hermes.md.
    fake_home = tmp_path / "fake-home"
    (fake_home / ".claude" / "agents").mkdir(parents=True)
    (fake_home / ".claude" / "agents" / "hermes.md").write_text(store_text, encoding="utf-8")
    monkeypatch.setattr(agents, "machine_home", lambda p: fake_home / ".claude")
    found_home = agents.find("user:hermes", None, str(fake_home))
    assert found_home and found_home["installed"] is True and agents.is_store_bundle(found_home)
    assert Path(found_home["path"]).resolve() == (default_agents / "hermes.md").resolve()
    monkeypatch.setattr(agents, "machine_home", lambda p: machine_claude)

    # A custom user-authored ~/.claude/agents/hermes.md is still respected.
    (machine_claude / "agents" / "hermes.md").write_text(
        "---\nname: hermes\n---\nYou are my own custom courier.\n", encoding="utf-8")
    custom = agents.find("user:hermes", str(added_home), str(tmp_path))
    assert custom is not None
    assert custom["installed"] is False
    assert agents.is_store_bundle(custom) is False
    assert Path(custom["path"]).resolve() == (machine_claude / "agents" / "hermes.md").resolve()
