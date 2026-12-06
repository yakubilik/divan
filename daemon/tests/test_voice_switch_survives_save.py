"""Turning dictation back on by hand in config.toml survives the running daemon's
next save.

    uv run python -m pytest -q

23 Nov 2026: `voice = true` was written into config.toml while the daemon ran
with `voice = false` in memory; its next save (every `hello` saves) put
`false` back, and dictation was still off after the next restart.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["DIVAN_HOME"] = tempfile.mkdtemp(prefix="divan-voice-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import config as cfgmod  # noqa: E402
from divan.config import Config  # noqa: E402


def _set(key: str, value: str) -> None:
    p = cfgmod.CONFIG_PATH
    lines = [l for l in p.read_text().splitlines() if not l.startswith(f"{key} =")]
    # top-level keys must come before the first table
    lines.insert(0, f"{key} = {value}")
    p.write_text("\n".join(lines) + "\n")


def test_hand_edit_of_voice_is_not_undone_by_a_save():
    Config.load()                        # writes a first config.toml
    _set("voice", "false")
    _set("talk", "false")
    running = Config.load()              # the daemon starts with both off
    assert running.voice is False

    _set("voice", "true")
    _set("talk", "true")
    running.save()                       # the running daemon, still on its old copy
    again = Config.load()
    assert again.voice is True
    assert again.talk is True


def test_owner_name_set_by_hand_survives_a_save():
    Config.load()
    running = Config.load()              # started before the name was written
    _set("owner_name", '"Ada"')
    running.save()
    assert running.owner_name == "Ada"   # host_info sends it without a restart
    assert Config.load().owner_name == "Ada"

    lines = [l for l in cfgmod.CONFIG_PATH.read_text().splitlines() if not l.startswith("owner_name =")]
    cfgmod.CONFIG_PATH.write_text("\n".join(lines) + "\n")
    running.save()                       # the line deleted by hand clears it
    assert Config.load().owner_name == ""


def test_call_transcript_switched_on_by_hand_survives_a_save():
    """3 Dec 2026: `talk_transcript = true` went into the file, the running
    daemon's next save wrote its `false` back, and the restart came up off."""
    Config.load()
    running = Config.load()              # started with the transcript off
    _set("talk_transcript", "true")
    running.save()
    assert running.talk_transcript is True   # the next call records, no restart
    assert Config.load().talk_transcript is True


def test_default_lang_set_by_hand_survives_a_save():
    Config.load()
    running = Config.load()
    _set("default_lang", '"tr"')
    running.save()
    assert running.default_lang == "tr"  # host_info sends it without a restart
    assert Config.load().default_lang == "tr"
