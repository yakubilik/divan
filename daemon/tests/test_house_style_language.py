"""The house style fixes the reply language to the person's own last message,
not to whatever English text a turn happened to start from.

    .venv/bin/python -m pytest -q tests/test_house_style_language.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import preamble  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.providers.base import ProviderConfig  # noqa: E402


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_reply_language_follows_the_persons_last_own_message():
    style = _flat(preamble.house_style())
    assert "Answer in the language of the person's most recent own message in this chat, every turn" in style
    for source in ("Tool output", "notifications", "system and harness text",
                   "a scheduled wake-up", "captions the app writes for an attachment"):
        assert source in style, source
    assert "never set the language" in style
    # The old rule, which followed whatever a turn was asked in, is gone.
    assert "Answer in the language you were asked in" not in style


def test_the_rule_reaches_the_session_prompt():
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd=tempfile.mkdtemp(), session_id=None)
    for tool in ("claude", "codex"):
        assert "most recent own message in this chat" in _flat(preamble.build(Config(), pc, tool)), tool
