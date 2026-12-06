"""After every tool call a Claude chat is reminded of the person's language.

    uv run python -m pytest -q tests/test_mid_turn_language.py

The house style asks for the person's language, but far from where a line is
written; after an English tool result the next line drifted to English. A
PostToolUse hook now adds one line naming the language of the person's last
own message, and nothing when that message is English or there is none.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.db import DB  # noqa: E402
from divan.providers.base import ProviderConfig  # noqa: E402
from divan.providers.claude import ClaudeProvider, person_language  # noqa: E402

# audit: language-data — Turkish messages a person sends, as the hook reads them
TURKISH = "Kanka şu dört dosyayı oku ve özetle"
TURKISH_ASCII = "kanka bunu bi bak, sonra daha kisa yap"
# audit: end-language-data


async def _nothing(*_a, **_k) -> None:
    pass


def _provider(tmp_path, said):
    cfg = ProviderConfig(model="m", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id=None)
    p = ClaudeProvider(cfg, _nothing, _nothing)
    p.last_said = said
    return p


def _hook(p, tool="Read"):
    return asyncio.run(p._post_tool_hook({"hook_event_name": "PostToolUse", "tool_name": tool,
                                          "tool_input": {}, "tool_response": "ok"}, "t1", None))


def test_a_turkish_last_message_gets_a_line_naming_turkish_after_every_tool(tmp_path):
    p = _provider(tmp_path, lambda: TURKISH)
    for tool in ("Read", "Bash", "Grep", "mcp__x__y"):
        out = _hook(p, tool)
        spec = out["hookSpecificOutput"]
        assert spec["hookEventName"] == "PostToolUse"
        line = spec["additionalContext"]
        assert "Turkish" in line and "\n" not in line and len(line) < 160


def test_turkish_typed_without_its_letters_is_still_turkish():
    assert person_language(TURKISH_ASCII) == "Turkish"


def test_english_or_no_message_adds_nothing(tmp_path):
    for said in ("Read these four files and summarize them", "", None,
                 "var x = 1; is this a bug?"):
        assert _hook(_provider(tmp_path, lambda s=said: s)) == {}, said
    assert _hook(_provider(tmp_path, None)) == {}


def test_a_failing_lookup_adds_nothing(tmp_path):
    def broken():
        raise RuntimeError("db closed")
    assert _hook(_provider(tmp_path, broken)) == {}


def test_both_hooks_are_installed_and_the_bash_gate_is_unchanged(tmp_path):
    p = _provider(tmp_path, lambda: TURKISH)
    hooks = p._options().hooks
    (pre,) = hooks["PreToolUse"]
    assert pre.matcher == "Bash" and pre.hooks == [p._pre_tool_hook]
    (post,) = hooks["PostToolUse"]
    assert post.matcher is None and post.hooks == [p._post_tool_hook]


def test_the_last_message_is_the_persons_newest_own_one(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                          cwd=str(tmp_path))
    cid = chat["id"]
    assert db.last_user_text(cid) is None
    db.append_event(cid, "message.user", {"text": "hello"})
    db.append_event(cid, "message.user", {"text": TURKISH})
    db.append_event(cid, "message.assistant", {"text": "Done, here it is."})
    assert db.last_user_text(cid) == TURKISH
