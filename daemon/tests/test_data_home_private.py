"""The data home a first command makes is private, whatever the umask: it keeps
the chats' database and the logs, and nobody else on the computer reads them."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and umask")
def test_the_first_command_makes_the_data_home_private(tmp_path):
    home = tmp_path / "people" / "ada" / ".divan"
    env = {**os.environ, "DIVAN_HOME": str(home), "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    out = subprocess.run([sys.executable, "-m", "divan", "devices"], env=env, capture_output=True, text=True,
                         timeout=60, preexec_fn=lambda: os.umask(0o022))
    assert out.returncode == 0, out.stderr
    assert (home / "logs").is_dir() and (home / "config.toml").is_file()
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
