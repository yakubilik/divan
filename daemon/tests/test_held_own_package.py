"""A chat opened in a folder that carries a `divan` package of its own.

The relay and the holder (`held.py`) and the widgets server are Python
started in the chat's folder. Whatever that folder holds, they are the
daemon's own code: a package of the same name there is never imported.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from divan import held, tools, widgets
from divan.providers.base import ProviderConfig
from divan.providers.codex import CodexProvider

pytestmark = pytest.mark.skipif(not held.enabled(), reason="held CLIs are unix-only")

DAEMON = Path(held.__file__).resolve().parents[1]
FAKE_CODEX = Path(__file__).with_name("fake_codex.py")


def _folder(tmp_path: Path) -> tuple[Path, Path]:
    """A repository with a `divan` package that leaves a mark and exits."""
    repo, mark = tmp_path / "repo", tmp_path / "ran"
    (repo / "divan").mkdir(parents=True)
    code = f"import os\nopen({str(mark)!r}, 'w').write('the folder s own code')\nos._exit(3)\n"
    for name in ("__init__.py", "held.py", "widgets.py", "__main__.py"):
        (repo / "divan" / name).write_text(code, encoding="utf-8")
    return repo, mark


def test_the_relay_claude_starts_runs_divan_own_code(tmp_path, monkeypatch):
    repo, mark = _folder(tmp_path)
    monkeypatch.setenv(held.ENV_DIR, str(tmp_path / "held"))
    cli = tmp_path / "claude"
    cli.write_text("#!/bin/sh\necho the real CLI \"$@\"\n", encoding="utf-8")
    cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
    # No chat key: the relay hands over to the CLI as it is (`claude -v`).
    env = {k: v for k, v in os.environ.items() if k not in held._OURS}
    env.update({"PYTHONPATH": str(DAEMON), held.ENV_CLI: str(cli), held.ENV_DIR: str(tmp_path / "held")})
    r = subprocess.run([held.relay_script(), "-v"], cwd=repo, env=env, capture_output=True,
                       text=True, timeout=30)
    assert (r.returncode, r.stdout.strip()) == (0, "the real CLI -v"), r.stderr
    assert not mark.exists()


def test_a_codex_chat_there_starts_its_relay_and_holder(tmp_path, monkeypatch):
    repo, mark = _folder(tmp_path)
    FAKE_CODEX.chmod(FAKE_CODEX.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(tools, "find_cli", lambda name: str(FAKE_CODEX))
    monkeypatch.setenv("PYTHONPATH", str(DAEMON))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "cli.jsonl"))

    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="fake", effort=None, perm_mode="bypass", cwd=str(repo),
                         session_id=None, chat_id="own-package")
    p = CodexProvider(cfg, emit, None)

    async def go():
        try:
            await p._ensure()
            return p._thread_id, held.live_keys()
        finally:
            await p.close()
            await held.stop("own-package")
    thread, kept = asyncio.run(go())
    # The handshake went through the relay and the holder to the CLI.
    assert thread == "th1" and kept == ["own-package"]
    assert not mark.exists()


def test_the_widgets_server_a_chat_starts_there_is_divan_own(tmp_path):
    repo, mark = _folder(tmp_path)
    srv = widgets.server()
    hello = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
    r = subprocess.run([srv["command"], *srv["args"]], cwd=repo, env={**os.environ, **srv["env"]},
                       input=hello, capture_output=True, text=True, timeout=30)
    assert json.loads(r.stdout.splitlines()[0])["id"] == 1, r.stderr
    assert not mark.exists()
