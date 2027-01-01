"""sudo for a chat's agent through SUDO_ASKPASS, without it holding the password.

    .venv312/bin/python -m pytest -q tests/test_sudo_askpass.py

With `sudo_secret` set, every chat's agent gets SUDO_ASKPASS, pointing at a
script in the daemon's home that prints the named keychain item to sudo. Here
the keychain is a fake `security` and sudo a fake `sudo` that does what the
real one does with `-A`: runs $SUDO_ASKPASS and checks the line it prints. No
real keychain item is read or written; the password is made up.
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import askpass, config, preamble, secret_values, security  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.db import DB  # noqa: E402
from divan.providers.base import ProviderConfig  # noqa: E402
from divan.providers.claude import ClaudeProvider  # noqa: E402
from divan.providers.codex import CodexProvider  # noqa: E402
from divan.session import ChatSession  # noqa: E402

FAKE_PASSWORD = "fake-sudo-pw-1234"     # made up for this test
NAME = "password-test0001"
SERVICE = "rac-secret-" + NAME


@pytest.fixture(autouse=True)
def _clean():
    secret_values.clear()
    yield
    askpass.configure(Config())         # off again for the tests after this one
    secret_values.clear()


def _exe(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _fakes(tmp: Path) -> tuple[Path, Path]:
    """A fake `security` that knows one item, and a fake `sudo` with `-A`."""
    bin_ = tmp / "bin"
    bin_.mkdir()
    security_bin = _exe(bin_ / "security", f"""#!/bin/sh
[ "$1" = find-generic-password ] && [ "$2" = -s ] && [ "$3" = {SERVICE} ] && [ "$4" = -w ] || exit 44
printf '%s\\n' '{FAKE_PASSWORD}'
""")
    _exe(bin_ / "sudo", f"""#!/bin/sh
# What sudo does with -A: run SUDO_ASKPASS and take the first line it prints.
[ "$1" = -A ] || {{ echo "sudo: a password is required" >&2; exit 1; }}
[ -n "$SUDO_ASKPASS" ] || {{ echo "sudo: no askpass program specified" >&2; exit 1; }}
pw=$("$SUDO_ASKPASS" "[sudo] password:") || exit 1
[ "$pw" = '{FAKE_PASSWORD}' ] || {{ echo "Sorry, try again." >&2; exit 1; }}
exit 0
""")
    return bin_, security_bin


def _cfg(sudo_secret: str = "") -> Config:
    cfg = Config()
    cfg.sudo_secret = sudo_secret
    return cfg


def _pc(extra_env: dict) -> ProviderConfig:
    return ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=tempfile.mkdtemp(),
                          session_id=None, chat_id="c1", extra_env=extra_env)


def _sudo_v(env: dict, bin_: Path) -> subprocess.CompletedProcess:
    env = {**env, "PATH": f"{bin_}:{env.get('PATH', '/usr/bin:/bin')}"}
    return subprocess.run(["sudo", "-A", "-v"], env=env, capture_output=True, text=True, timeout=20)


def test_with_sudo_secret_set_the_agent_env_has_askpass_and_sudo_a_succeeds():
    tmp = Path(tempfile.mkdtemp())
    bin_, security_bin = _fakes(tmp)
    extra = askpass.configure(_cfg(NAME), home=tmp / "home", security=str(security_bin))
    assert extra == {"SUDO_ASKPASS": str(tmp / "home" / "askpass")}
    script = Path(extra["SUDO_ASKPASS"])
    assert stat.S_IMODE(script.stat().st_mode) == 0o700
    # The script names the item, never a value.
    assert SERVICE in script.read_text() and FAKE_PASSWORD not in script.read_text()
    for cls in (ClaudeProvider, CodexProvider):
        env = cls(_pc(extra), None, None)._env()
        assert env["SUDO_ASKPASS"] == str(script), cls.__name__
        r = _sudo_v(env, bin_)
        assert r.returncode == 0, (cls.__name__, r.stderr)
    # Without SUDO_ASKPASS the same fake sudo has nothing to ask.
    env = {k: v for k, v in os.environ.items() if k != "SUDO_ASKPASS"}
    assert _sudo_v(env, bin_).returncode != 0
    # The item is watched, so its value is blanked once it is read.
    assert SERVICE in secret_values.watched()


def test_with_sudo_secret_unset_nothing_changes():
    tmp = Path(tempfile.mkdtemp())
    assert askpass.configure(_cfg(""), home=tmp) == {}
    assert not (tmp / "askpass").exists()
    assert askpass.current_service() is None
    for cls in (ClaudeProvider, CodexProvider):
        plain = cls(ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=str(tmp),
                                   session_id=None, chat_id="c1"), None, None)._env()
        withempty = cls(_pc({}), None, None)._env()
        plain.pop("TMPDIR"), withempty.pop("TMPDIR")
        assert plain == withempty
        assert plain.get("SUDO_ASKPASS") == os.environ.get("SUDO_ASKPASS")
    assert askpass.guidance(_cfg("")) is None
    assert not security.prints_secret(f"KEY=$(security find-generic-password -s {SERVICE} -w) cmd")
    assert "sudo -A" not in preamble.build(_cfg(""), _pc({}), "claude")


def test_a_chat_session_hands_its_provider_the_askpass_env():
    db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                          cwd=tempfile.mkdtemp())

    async def nothing(*_a, **_k):
        return None
    on = ChatSession(chat, db, _cfg(NAME), nothing, nothing)._make_provider(chat)
    assert on.cfg.extra_env == {"SUDO_ASKPASS": str(config.CONFIG_DIR / "askpass")}
    assert on._env()["SUDO_ASKPASS"] == str(config.CONFIG_DIR / "askpass")
    off = ChatSession(chat, db, _cfg(""), nothing, nothing)._make_provider(chat)
    assert off.cfg.extra_env == {}


def test_the_session_context_says_sudo_a_and_never_read_the_item():
    text = preamble.build(_cfg(NAME), _pc({}), "claude")
    assert "`sudo -A …`" in text and "`sudo -A -v`" in text
    assert f"never read the keychain item `{SERVICE}`" in text
    assert "Never use `sudo -S`" in text
    doc = (Path(__file__).resolve().parents[2] / "docs" / "session-context.md").read_text()
    assert "sudo -A" in doc and "never read the\nsudo item yourself" in doc
    assert "~/.claude/projects/*.jsonl" in doc      # what value redaction does not reach


def test_reading_the_sudo_item_or_running_askpass_is_refused():
    tmp = Path(tempfile.mkdtemp())
    askpass.configure(_cfg(NAME), home=tmp, security="/usr/bin/false")
    path = str(tmp / "askpass")
    refused = [
        f"security find-generic-password -s {SERVICE} -w",
        f"PW=$(security find-generic-password -s {SERVICE} -w) && echo ok",
        f'printf "%s\\n" "$(security find-generic-password -s {SERVICE} -w)" | sudo -S true',
        "$SUDO_ASKPASS",
        '"$SUDO_ASKPASS" | head',
        "echo x; ${SUDO_ASKPASS}",
        "sh $SUDO_ASKPASS",
        path,
        f"X=$({path})",
    ]
    for cmd in refused:
        assert security.prints_secret(cmd) == askpass.REFUSED, cmd
    allowed = [
        "sudo -A -v",
        "sudo -A launchctl list",
        "echo $SUDO_ASKPASS",
        f"KEY=$(security find-generic-password -s rac-secret-other -w) cmd",
        f"security find-generic-password -s {SERVICE}-more",
    ]
    for cmd in allowed:
        assert security.prints_secret(cmd) is None, cmd


def test_running_askpass_through_a_shell_a_quote_or_a_home_spelling_is_refused(monkeypatch):
    tmp = Path(tempfile.mkdtemp())
    monkeypatch.setenv("HOME", str(tmp))
    askpass.configure(_cfg(NAME), home=tmp / ".divan", security="/usr/bin/false")
    path = str(tmp / ".divan" / "askpass")
    refused = [
        "/bin/zsh -lc '$SUDO_ASKPASS'",             # how Codex sends every command
        f"/bin/bash -lc {path}",
        'sh -c "$SUDO_ASKPASS"',
        "bash -lc 'cd /tmp && $SUDO_ASKPASS | cat'",
        'source "$SUDO_ASKPASS"',
        '. "$SUDO_ASKPASS"',
        'eval "$SUDO_ASKPASS"',
        f"'{path}'",
        "~/.divan/askpass",
        '"$HOME/.divan/askpass"',
        "cd ~/.divan && ./askpass",
        "true\n$SUDO_ASKPASS",
    ]
    for cmd in refused:
        assert security.prints_secret(cmd) == askpass.REFUSED, cmd
    allowed = [
        "bash -lc 'sudo -A -v'",
        "SUDO_ASKPASS=$SUDO_ASKPASS sudo -A true",
        "ls -la $SUDO_ASKPASS",
        "cat ./askpass.md",
    ]
    for cmd in allowed:
        assert security.prints_secret(cmd) is None, cmd


def test_sudo_secret_is_read_and_written_back_by_hand():
    cfg = Config.load()
    assert cfg.sudo_secret == ""
    text = config.CONFIG_PATH.read_text()
    assert "sudo_secret" not in text
    config.CONFIG_PATH.write_text(f'sudo_secret = "{NAME}"\n' + text)  # before any table
    assert Config.load().sudo_secret == NAME
    cfg.refresh_tunnel()
    assert cfg.sudo_secret == NAME
    cfg.save()
    assert f'sudo_secret = "{NAME}"' in config.CONFIG_PATH.read_text()
    config.CONFIG_PATH.write_text(text)
    cfg.refresh_tunnel()
    assert cfg.sudo_secret == ""


def test_service_names():
    assert askpass.service_for("password-eda746de") == "rac-secret-password-eda746de"
    assert askpass.service_for("rac-secret-password-eda746de") == "rac-secret-password-eda746de"
    assert askpass.service_for("") is None
    assert askpass.service_for("bad name; rm") is None
