"""The event loop keeps ticking while a slow command runs for async code.

The phone buries a socket after ten seconds without a pong, so a `subprocess.run`
waited on by the loop itself costs connections. Each case here swaps the real
command for a script that sleeps, runs the daemon's own async path to it, and
asks `looplag.LoopWatch`, the instrument that caught these stalls in the field,
how late the loop woke meanwhile.
"""
from __future__ import annotations

import asyncio
import io
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import UploadFile

from divan import naming, plane_sync, secret_share, server, tools
from divan.config import Config
from divan.looplag import LoopWatch

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the fake commands are shell scripts")

SLOW_S = 1.5             # how long each fake command takes
LATE_S = SLOW_S / 2      # a loop that waited on it would be this late, and more


def fake(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / "bin" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\nsleep {SLOW_S}\n{body}\n")
    path.chmod(0o755)
    return path


async def loop_free(work):
    """Run `work`, and fail unless the loop kept waking on time all along."""
    watch = LoopWatch(every=0.02, threshold=60)
    watching = asyncio.create_task(watch.run())
    await asyncio.sleep(0)
    began = time.monotonic()
    try:
        result = await work
        took = time.monotonic() - began
        # Time for the watch to wake from the beat a stall would have delayed.
        await asyncio.sleep(0.1)
    finally:
        watching.cancel()
        await asyncio.gather(watching, return_exceptions=True)
    assert took >= SLOW_S, f"the fake command did not run ({took:.2f}s)"
    assert watch.worst < LATE_S, f"the event loop stalled {watch.worst:.2f}s"
    return result


def test_image_upload_shrinks_off_the_loop(tmp_path, monkeypatch):
    # `sips` writes the file named after --out, the last argument.
    fake(tmp_path, "sips", 'for a; do last="$a"; done\nprintf jpeg > "$last"')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}:{Path('/bin')}")
    monkeypatch.setattr(server, "UPLOAD_DIR", tmp_path / "uploads")
    srv = SimpleNamespace(_device=lambda *args: None)
    upload = UploadFile(file=io.BytesIO(b"dummy picture"), filename="photo.heic")

    async def run():
        try:
            return await loop_free(server.Server.upload(srv, upload, "chat", "dummy", None))
        finally:
            upload.file.close()
    result = asyncio.run(run())
    assert result["kind"] == "image" and result["path"].endswith(".jpg")
    assert Path(result["path"]).read_bytes() == b"jpeg"


@pytest.fixture
def slow_cli(tmp_path, monkeypatch):
    cli = fake(tmp_path, "claude", 'echo "9.9.9 (Claude Code)"')
    monkeypatch.setattr(tools, "_cache", {})
    monkeypatch.setattr(tools, "_versions", {})
    monkeypatch.setattr(tools, "_candidates", lambda provider: [str(cli)])
    return cli


def test_finding_a_cli_probes_off_the_loop(slow_cli):
    assert asyncio.run(loop_free(tools.find_cli_async("claude"))) == str(slow_cli)
    tools.forget()
    assert asyncio.run(loop_free(tools.version_async("claude"))) == "9.9.9 (Claude Code)"


def test_naming_finds_its_cli_off_the_loop(slow_cli):
    # The fake answers `--version` only; the question itself fails, which is
    # None, after the probe that used to hold the loop.
    assert asyncio.run(loop_free(naming.call("dummy", "dummy", {}))) is None
    assert tools._cache["claude"] == str(slow_cli)


def test_plane_key_is_read_from_the_keychain_off_the_loop(tmp_path, monkeypatch):
    # `security find-generic-password -g` prints the secret on stderr.
    security = fake(tmp_path, "security", "echo 'password: \"dummy-key\"' >&2")
    run = subprocess.run
    monkeypatch.setattr(secret_share.subprocess, "run",
                        lambda argv, **kw: run([str(security), *argv[1:]], **kw))
    seen = []

    def plane(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-API-Key"))
        return httpx.Response(404)
    cfg = Config()
    cfg.plane = {"url": "http://plane", "workspace": "dummy", "projects": {"x": "dummy-project"}}
    sync = plane_sync.PlaneSync(cfg, repos_for=lambda slug: [], is_allowed=lambda p: True,
                                state_path=tmp_path / "state.json", add=lambda spec: None,
                                status_of=lambda n: None, transport=httpx.MockTransport(plane))
    asyncio.run(loop_free(sync.run_once()))
    assert seen and set(seen) == {"dummy-key"}
