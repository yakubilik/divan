"""Only policies that restart a clean exit promise a normal restart."""
import os

import pytest

from divan import supervisor


@pytest.mark.parametrize("policy,expected", [
    ("always", True), ("on-success", True), ("on-failure", False),
    ("on-abnormal", False), ("on-abort", False), ("on-watchdog", False),
    ("no", False), ("", False), ("unknown", False),
])
def test_systemd_clean_exit_policy(monkeypatch, policy, expected):
    monkeypatch.setattr(supervisor, "_run", lambda *args: (
        0, f"MainPID={os.getpid()}\nRestart={policy}\n"))
    result = supervisor._systemd()
    assert result["supervised"] is expected
    assert result["how"] == "systemd:divan"
    if not expected:
        assert "clean exit" in result["detail"]


def test_systemd_does_not_claim_another_process(monkeypatch):
    asked: list[tuple[str, ...]] = []

    def fake_run(*args: str) -> tuple[int, str]:
        asked.append(args)
        return 0, "LoadState=not-found\nMainPID=0\nRestart=no\n"

    monkeypatch.delenv("INVOCATION_ID", raising=False)
    monkeypatch.setattr(supervisor.os, "getppid", lambda: 4242)
    monkeypatch.setattr(supervisor, "_run", fake_run)
    missing = supervisor._systemd()
    assert "--property=LoadState" in asked[0]
    assert missing["supervised"] is False
    assert "unit exists" not in missing["detail"]

    monkeypatch.setattr(supervisor, "_run", lambda *args: (
        0, "LoadState=loaded\nMainPID=0\nRestart=always\n"))
    assert supervisor._systemd()["supervised"] is False

    # Under init or another systemd unit, supervision is unknown rather than absent.
    monkeypatch.setenv("INVOCATION_ID", "unit-123")
    assert supervisor._systemd()["supervised"] is None
    monkeypatch.delenv("INVOCATION_ID")
    monkeypatch.setattr(supervisor.os, "getppid", lambda: 1)
    assert supervisor._systemd()["supervised"] is None
