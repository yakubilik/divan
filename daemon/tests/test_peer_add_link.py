"""`divan peer add` takes its pairing link, a lasting token, from stdin: an
argument is readable by every user of the computer while the command runs."""
from __future__ import annotations

import argparse
import io
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("DIVAN_HOME", tempfile.mkdtemp(prefix="divan-peer-add-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import __main__ as cli, fleet  # noqa: E402

LINK = "divan://pair?host=100.64.0.2&port=8790&token=T0KEN&name=Other&device_id=abc"


def _add(monkeypatch, target: str, stdin: str) -> list[str]:
    seen: list[str] = []

    async def register(text, self_fp=""):
        seen.append(text)
        raise fleet.PeerError("unreachable", "stopped here")
    monkeypatch.setattr(fleet, "register", register)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    with pytest.raises(SystemExit):
        cli.cmd_peer(argparse.Namespace(what="add", target=target, owner=None, replace=None))
    return seen


def test_peer_add_reads_the_link_from_stdin(monkeypatch):
    assert _add(monkeypatch, "-", LINK + "\n") == [LINK]
    assert _add(monkeypatch, "", LINK + "\n") == [LINK]


def test_peer_add_with_nothing_on_stdin_is_refused_before_anything_is_dialled(monkeypatch):
    assert _add(monkeypatch, "", "") == []
