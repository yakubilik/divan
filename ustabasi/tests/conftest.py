"""A hung test fails fast instead of holding the whole suite (#327).

On 18 Oct 2026 the check of #327 stopped for good partway through `python3 -m pytest -q`,
and nothing said which test or where. Each test now gets USTABASI_TEST_TIMEOUT seconds
(default 600: a loaded Mac runs one slow case for minutes); past that, every thread's stack
is dumped to stderr and the test fails with a TimeoutError, which also kills the child a
pending `subprocess.run` was waiting on. SIGALRM, so it only works on the main thread,
which is where pytest runs.

And no test reaches the real `xcrun`: a case whose config leaves `xcrun_bin` at its default
used to run the real `xcrun simctl` on every tick (seconds each on a loaded Mac, and it could
shut down a real simulator). `xcrun` on the PATH of this process, and of every tick a case
spawns, is tests/fakebin/xcrun; a case that wants simulators sets FAKE_XCRUN_DEVICES.

Nor the live queue: the supervisor's check stage runs this suite with USTABASI_STATE_DIR set
to the real state directory, and a case or a tick it spawns that did not set its own would
read the live database and wait on the live build or simulator lock. Before anything imports
ustabasi.config, the state directory and the config file are a throwaway pair; a case that
needs its own still sets them in its env, as they all do. That part lives in tests/isolate.py,
which every test module also imports, because scripts/test.sh runs them with unittest and
never loads this file.
"""
from __future__ import annotations

import faulthandler
import os
import signal
import sys

import pytest

import isolate  # noqa: E402,F401  (fake xcrun and a throwaway state dir, see tests/isolate.py)

TIMEOUT = int(os.environ.get("USTABASI_TEST_TIMEOUT", "600"))


def _expired(signum, frame):
    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    raise TimeoutError(f"test ran past {TIMEOUT}s (USTABASI_TEST_TIMEOUT)")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if TIMEOUT <= 0 or not hasattr(signal, "SIGALRM"):
        yield
        return
    old = signal.signal(signal.SIGALRM, _expired)
    signal.alarm(TIMEOUT)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
