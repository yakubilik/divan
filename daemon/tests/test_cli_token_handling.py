"""A command hands its token only to this user's own daemon, and the panel's
address, which carries a lasting token, is never a program's argument."""
from __future__ import annotations

import asyncio
import os
import socket
import stat
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path

import pytest

os.environ.setdefault("DIVAN_HOME", tempfile.mkdtemp(prefix="divan-cli-token-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import __main__ as cli  # noqa: E402
from divan.config import Config  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX users")

URL = "http://127.0.0.1:8790/#t=LASTING-TOKEN&d=abc123"


def _proc(tmp_path: Path, rows: list[tuple[int, str, int]]) -> str:
    (tmp_path / "net").mkdir(parents=True)
    head = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    lines = [f"   {i}: 0100007F:{port:04X} 00000000:0000 {st} 00000000:00000000 00:00000000 00000000 {uid} 0 1"
             for i, (port, st, uid) in enumerate(rows)]
    (tmp_path / "net" / "tcp").write_text(head + "\n".join(lines) + "\n")
    return str(tmp_path)


def test_a_listener_of_another_user_is_told_apart_from_ones_own(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    me = os.getuid()
    assert cli._listener_mine(8790, _proc(tmp_path / "a", [(8790, "0A", me + 1)])) is False
    assert cli._listener_mine(8790, _proc(tmp_path / "b", [(8790, "0A", me)])) is True
    assert cli._listener_mine(8790, _proc(tmp_path / "c", [(8790, "01", me + 1)])) is None


@pytest.mark.skipif(not (sys.platform == "darwin" or sys.platform.startswith("linux")), reason="lsof or /proc")
def test_a_port_this_process_listens_on_is_its_own():
    with socket.create_server(("127.0.0.1", 0)) as s:
        assert cli._listener_mine(s.getsockname()[1]) is True


def test_no_token_is_minted_for_a_daemon_port_another_user_holds(monkeypatch):
    cfg = Config.load()
    before = set(Config.load().devices)
    monkeypatch.setattr(cli, "_listener_mine", lambda port: False)
    with pytest.raises(SystemExit, match="not this user's daemon"):
        asyncio.run(cli._protocol(cfg, "project.list", {}))
    assert set(Config.load().devices) == before


def test_the_panel_address_reaches_the_browser_in_no_programs_arguments(tmp_path, monkeypatch):
    argv: list[list[str]] = []
    fed: list[str] = []

    def run(cmd, input=None, **kw):
        argv.append(list(cmd))
        fed.append(input or "")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "platform", "darwin")
    cli._open_panel(URL)
    assert "LASTING-TOKEN" not in " ".join(argv[-1]) and URL in fed[-1]

    opened: list[str] = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(webbrowser, "open", lambda where: opened.append(where))
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: argv.append(list(cmd)))
    cli._open_panel(URL)
    assert "LASTING-TOKEN" not in opened[0] and "LASTING-TOKEN" not in " ".join(argv[-1])
    page = Path(opened[0].removeprefix("file://"))
    assert page.is_relative_to(tmp_path) and stat.S_IMODE(page.stat().st_mode) == 0o600
    assert "LASTING-TOKEN" in page.read_text()
