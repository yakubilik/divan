"""The `divan` commands a chat's agent is told to run are this computer's, from
whatever folder the chat is in: a `divan` package in that folder is not what runs."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("DIVAN_HOME", tempfile.mkdtemp(prefix="divan-command-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import preamble  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.providers.base import ProviderConfig  # noqa: E402


def test_every_divan_command_in_the_session_context_runs_the_installed_package(tmp_path):
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None)
    text = preamble.build(Config(sudo_secret=""), pc, "claude")
    told = re.findall(re.escape(sys.executable) + r"((?: -\w+)*) -m divan\b", text)
    assert len(told) >= 5, told                      # secret, handover, chat, routine, resident
    assert set(told) == {" -P"}, told

    shadow = tmp_path / "divan"
    shadow.mkdir()
    (shadow / "__init__.py").write_text("")
    (shadow / "__main__.py").write_text("open('ran', 'w').close()\n")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    command = preamble.divan_cli()
    assert command.startswith(sys.executable + " ")
    argv = [sys.executable, *command[len(sys.executable):].split(), "chat", "--help"]
    out = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert not (tmp_path / "ran").exists()
