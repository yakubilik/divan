"""What the history scrub reads, what it rewrites, and how.

    .venv312/bin/python -m pytest -q tests/test_scrub_scope.py

A chat's scratch folder is the agent's own work, not a record: only the
transcript the daemon copied there for another tool is masked. The quick
look that decides whether a line is worth the detector misses nothing the
detector finds. And a log a running process keeps open is written over in
place, so the lines it writes next still land in the file its path names.
Every key is made up; the keychain is a dict.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import scrub, secrets  # noqa: E402

TOKEN = "Vx7Lm2Qp9Rt4Wy6Bn3Kd"


class Keychain:
    def __init__(self):
        self.stored: dict[str, str] = {}

    def store(self, service, value):
        self.stored[service] = value


def scrubbed(home: Path, *files: Path) -> None:
    latest = max(f.stat().st_mtime for f in files)
    scrub.run(home, apply=True, keychain=Keychain(), now=latest + 3600)


def test_a_chats_scratch_folder_is_left_alone_but_its_handoff(tmp_path):
    chat = tmp_path / ".divan" / "scratch" / "abc123"
    work = chat / "repo" / "fixtures.jsonl"
    work.parent.mkdir(parents=True)
    row = json.dumps({"token": TOKEN}) + "\n"
    work.write_text(row)
    handoff = chat / "handoff-claude-s1.jsonl"
    handoff.write_text(row)
    loose = chat / "build.log"
    loose.write_text(f"token={TOKEN}\n")
    scrubbed(tmp_path, work, handoff, loose)
    assert work.read_text() == row
    assert loose.read_text() == f"token={TOKEN}\n"
    assert TOKEN not in handoff.read_text()


@pytest.mark.parametrize("said", ["pass=Hunter2!x", "pw: Hunter2!x", "gmail: abcd efgh ijkl mnop"])
def test_the_quick_look_misses_nothing_the_detector_finds(tmp_path, said):
    log = tmp_path / ".claude" / "projects" / "p" / "s.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({"text": f"here: {said}"}) + "\n")
    values = [h.value for h in secrets.find(said)]
    scrubbed(tmp_path, log)
    for value in values:
        assert value not in log.read_text()


def test_a_log_held_open_keeps_its_writer(tmp_path):
    log = tmp_path / ".divan" / "logs" / "daemon.log"
    log.parent.mkdir(parents=True)
    with open(log, "a", encoding="utf-8") as writer:     # as the daemon's handler holds it
        writer.write(f"request failed: token={TOKEN}\n")
        writer.flush()
        inode = os.stat(log).st_ino
        scrubbed(tmp_path, log)
        writer.write("a later line\n")
        writer.flush()
    text = log.read_text()
    assert os.stat(log).st_ino == inode
    assert TOKEN not in text and "request failed: token=" in text
    assert text.endswith("a later line\n")
