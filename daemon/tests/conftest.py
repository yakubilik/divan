"""Every test runs against a throwaway DIVAN_HOME, never the real one.

divan.config fixes CONFIG_DIR and DB_PATH the first time it is imported, so a
test module that sets DIVAN_HOME at its own import is too late whenever an
earlier module (collected first) already imported divan. On 15 Oct 2026 that
put 21 test chats ("ledger · #1 Fix the login") into the live panel. pytest
loads this file before any test module, so the home is set before anything
reads it; a module may still point DIVAN_HOME elsewhere for itself.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

# `python3 -m pytest` is how the queue's check runs this, and the python3 on PATH
# is whatever the Mac has (Homebrew or python.org), never the daemon's venv: on
# 24 Oct 2026 the check died on `No module named 'tomli_w'`. When the daemon's
# own dependencies are missing here, run the same pytest again in the venv the
# daemon runs from. DIVAN_PYTEST_REEXEC guards against looping.
if importlib.util.find_spec("tomli_w") is None and not os.environ.get("DIVAN_PYTEST_REEXEC"):
    _daemon = Path(__file__).resolve().parents[1]
    for _venv in (_daemon / ".venv312", _daemon / ".venv",
                  Path.home() / "projects/divan/daemon/.venv312"):
        _py = _venv / "bin" / "python"
        if _py.is_file() and Path(sys.prefix).resolve() != _venv.resolve():
            os.environ["DIVAN_PYTEST_REEXEC"] = "1"
            # pytest already holds stdout/stderr at the fd level; give them back
            # first, or the second run reports into pytest's capture file.
            import gc
            from _pytest.capture import CaptureManager
            for _cm in [o for o in gc.get_objects() if isinstance(o, CaptureManager)]:
                _cm.stop_global_capturing()
            sys.stdout.flush()
            sys.stderr.flush()
            os.execv(str(_py), [str(_py), "-m", "pytest", *sys.argv[1:]])

# The language pack is read where the real home keeps it (divan/lang.py), so
# the throwaway home below does not take it away; DIVAN_LANG_DIR set by the
# caller (`DIVAN_LANG_DIR=/nonexistent` for an English-only run) is kept.
if not os.environ.get("DIVAN_LANG_DIR"):
    _home = Path(os.environ.get("DIVAN_HOME") or Path.home() / ".divan").expanduser()
    os.environ["DIVAN_LANG_DIR"] = str(_home / "lang")

os.environ["DIVAN_HOME"] = tempfile.mkdtemp(prefix="divan-pytest-")
# Hermes Agent's home too: a chat a test starts with an agent may start an
# installed Hermes, which must read and write a home of the tests' own.
os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="hermes-pytest-")
# A run inside a person's daemon chat inherits the keychain file that daemon names
# (divan/keychain.py); the tests expect `security` command lines without it.
os.environ.pop("DIVAN_KEYCHAIN", None)
# A brand pack never comes from the real home or the machine's shared folder:
# the tests see Divan's own look unless one of them installs a pack.
if not os.environ.get("DIVAN_BRAND_DIR"):
    os.environ["DIVAN_BRAND_DIR"] = str(Path(os.environ["DIVAN_HOME"]) / "brand")
os.environ.setdefault("DIVAN_SHARED_BRAND_DIR", str(Path(os.environ["DIVAN_HOME"]) / "shared-brand"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import config, legacy  # noqa: E402

_real = {(Path.home() / config.HOME_NAME).resolve(), (Path.home() / legacy.HOME_NAME).resolve()}
if config.CONFIG_DIR.resolve() in _real:
    raise RuntimeError(f"tests would write to the live daemon home {config.CONFIG_DIR}")

# Shared Claude memory lives under ~/.claude/projects; a test that starts a chat
# on an account would otherwise create folders in the real one.
from divan import claude_memory  # noqa: E402

_claude_home = Path(tempfile.mkdtemp(prefix="divan-pytest-claude-"))
claude_memory.default_claude_home = lambda: _claude_home

# A held CLI listens on `<held dir>/<chat id>.sock`, and a unix socket path may be
# at most 104 bytes on macOS. Under a long TMPDIR (a ticket worktree's or a chat's
# scratch folder) the throwaway home above is too deep for one, and every held test
# timed out waiting for a holder that could not bind. Such runs get a short held dir.
if len(str(config.CONFIG_DIR / "held" / ("x" * 40 + ".sock"))) > 100 and not os.environ.get("DIVAN_HELD_DIR"):
    import atexit
    import shutil

    _held = tempfile.mkdtemp(prefix="dvh-", dir="/tmp")
    os.environ["DIVAN_HELD_DIR"] = _held
    atexit.register(shutil.rmtree, _held, True)

# The pool asks the service where a spent sign-in stands before moving a chat
# off it. No test may reach that service or read a real token (the computer's
# own sign-in lives in the real keychain): it answers nothing unless a test
# puts its own stub in place.
from divan import usage as _usage  # noqa: E402

_usage.read = lambda a: []

# Hermes Agent on this computer is never started by a test that did not put a
# stand-in of its own in place (`test_hermes_brain.py`, `test_agent_memory.py`):
# a chat with any agent now asks the install for that agent's memory, and a
# real install prepares its dependencies anew for the tests' empty home.
from divan import hermes as _hermes  # noqa: E402

if not os.environ.get("DIVAN_TEST_REAL_HERMES"):
    def _no_hermes() -> None:
        return None
    _no_hermes.unpatched = _hermes.launcher   # for a test of how the launcher is found
    _hermes.launcher = _no_hermes

# The root helper of a shared Mac (ops/people) is never run by a test: on the
# admin's account of one, `sudo -n` would let it. A test that wants it puts a
# stand-in of its own in `PERSON_TOOL`.
from divan import accounts as _accounts  # noqa: E402

_accounts.PERSON_TOOL = (str(Path(os.environ["DIVAN_HOME"]) / "no-divan-person"),)
