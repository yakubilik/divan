"""No test reaches the real `xcrun` or the live queue's state.

Imported by tests/conftest.py (pytest) and at the top of every test module, before anything
imports ustabasi.config: scripts/test.sh runs each module with `python3 -m unittest`, which
never loads conftest.py, and the supervisor's check stage runs it with USTABASI_STATE_DIR set
to the real state directory (18 Oct 2026, #344's check: test_one_simulator saw the live state
dir and the real /usr/bin/xcrun). Runs once per process, whoever imports it first.

`xcrun` and `osascript` on the PATH of this process, and of every tick a case spawns, are
tests/fakebin's (a real `osascript` would quit the real Simulator.app);
the state directory, the config file and the language packs are a throwaway set. A case that needs its own still
sets them in its env, as they all do.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_XCRUN_DIR = tempfile.mkdtemp(prefix="ustabasi-xcrun-")
for _name in ("xcrun", "osascript"):
    os.symlink(Path(__file__).resolve().parent / "fakebin" / _name, os.path.join(_XCRUN_DIR, _name))
os.environ["PATH"] = _XCRUN_DIR + os.pathsep + os.environ.get("PATH", "")
atexit.register(shutil.rmtree, _XCRUN_DIR, True)

_STATE = tempfile.mkdtemp(prefix="ustabasi-state-")
os.environ["USTABASI_STATE_DIR"] = os.path.join(_STATE, "state")
os.environ["USTABASI_CONFIG"] = os.path.join(_STATE, "config.json")
# no language pack of this Mac is read: the queue words its lines from the owner's pack
# (ustabasi/words.py), and a case asserting the English must not meet a real one
os.environ["DIVAN_LANG_DIR"] = os.path.join(_STATE, "lang")
atexit.register(shutil.rmtree, _STATE, True)
# the load gate reads the Mac this suite runs on, and that Mac is the one the queue loads:
# a real reading would hold every second test ticket behind the first (test_load_gate sets
# its own). A case that builds its env from scratch sets this itself, as with the net fake.
os.environ.setdefault("USTABASI_FAKE_LOAD", "0")
# the real Mac may be on battery while the suite runs; no tick may see it (night watch A65)
os.environ.setdefault("USTABASI_FAKE_BATTERY", "ac")
# a suite run from a Divan chat inherits that chat's DIVAN_CHAT_ID, and `add` would file every
# test ticket as filed from it: their blocks would go to the chat only (notify.chat_first)
# and every case expecting a push would fail. test_chat_first sets it per ticket itself.
os.environ.pop("DIVAN_CHAT_ID", None)
# a run's environment is an allowlist (wrap.run_env): the knobs of tests/fakebin's claude,
# gh, npm and xcrun are let through by name, so a case can still set them on the tick it runs
os.environ["USTABASI_PASS_ENV"] = "FAKE_*"


#: The Divan checkout this copy of ustabasi lives in.
DIVAN_CHECKOUT = Path(__file__).resolve().parent.parent.parent


def example_config(divan: str | None = None) -> dict:
    """config.DEFAULTS with config.example.json on top, its /path/to/divan pointed at `divan`
    (this checkout by default): the Divan set-up an owner's config.json declares, which the
    defaults no longer carry because a delivery or a worktree link is a machine's own."""
    import json
    from ustabasi import config
    text = (Path(__file__).resolve().parent.parent / "config.example.json").read_text()
    example = json.loads(text.replace("/path/to/divan", str(divan or DIVAN_CHECKOUT)))
    cfg = json.loads(json.dumps(config.DEFAULTS))
    cfg.update(example)
    return cfg
