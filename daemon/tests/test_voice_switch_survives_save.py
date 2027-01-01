"""Turning dictation back on by hand in config.toml survives the running daemon's
next save.

    uv run python -m pytest -q

23 Nov 2026: `voice = true` was written into config.toml while the daemon ran
with `voice = false` in memory; its next save (every `hello` saves) put
`false` back, and dictation was still off after the next restart.
"""
from __future__ import annotations

import errno
import os
import sys
import tempfile
from pathlib import Path

import pytest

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


def test_a_setting_written_by_hand_while_the_daemon_runs_survives_its_save():
    Config.load()
    running = Config.load()
    _set("host_name", '"studio"')
    _set("talk_engine", '"gemini"')
    running.pool = {"order": ["a"]}      # what the daemon changed itself
    running.save()
    again = Config.load()
    assert again.host_name == "studio"
    assert again.talk_engine == "gemini"
    assert again.pool == {"order": ["a"]}


def test_a_change_whose_save_could_not_be_written_is_written_by_the_next_save(monkeypatch):
    Config.load()
    running = Config.load()
    running.pool = {"order": ["after-a-full-disk"]}    # switched from the phone

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(cfgmod.os, "replace", full)
    with pytest.raises(OSError):
        running.save()
    monkeypatch.undo()
    running.save()                        # a later save, with room on the disk again
    assert Config.load().pool == {"order": ["after-a-full-disk"]}


def test_naming_an_engine_turns_calls_on_after_a_save_and_voice_off_is_not_for_good():
    cfgmod.CONFIG_PATH.unlink(missing_ok=True)
    Config.load()                         # a new install's first file
    Config.load().save()                  # and a save before anybody named an engine
    assert "talk =" not in cfgmod.CONFIG_PATH.read_text()
    _set("talk_engine", '"/tmp/talk.sock"')
    assert Config.load().talk is True

    _set("talk", "true")
    _set("voice", "false")
    paused = Config.load()
    assert paused.talk is False           # no speech at all while voice is off
    paused.save()
    _set("voice", "true")
    assert Config.load().talk is True     # and calls are back with it


def test_a_config_toml_that_cannot_be_read_is_left_alone_and_the_old_settings_kept():
    Config.load()
    _set("owner_name", '"Ada"')
    running = Config.load()
    _set("default_lang", '"tr')           # one quote missing in a hand edit
    broken = cfgmod.CONFIG_PATH.read_text()
    running.record()                      # what a phone connecting does
    running.save()
    assert cfgmod.CONFIG_PATH.read_text() == broken
    assert running.owner_name == "Ada"
    _set("default_lang", '"tr"')
    running.save()                        # readable again: the edit is kept, and saves go on
    again = Config.load()
    assert again.default_lang == "tr" and again.owner_name == "Ada"
