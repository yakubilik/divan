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
    monkeypatch.setattr(supervisor, "_run", lambda *args: (0, "MainPID=0\nRestart=always\n"))
    assert supervisor._systemd()["supervised"] is None
