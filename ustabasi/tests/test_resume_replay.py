"""A resumed session's replayed `result` must not be read as this run's report.

`claude --resume` reprints the result of the session it reopens before the run has done
anything. The wrapper watches stdout for a result line to know when to close its stream
input, so it used to close it on that replay and kill the child twenty seconds later —
exit 0, no report on disk, which the supervisor can only read as a crash. On 29 Sep 2026
that happened on five of five wake-ups of ticket #42, each one burning an opus round and
a crash count (`max_crashes` is 2).

The two fixtures below are the real lines from that ticket's run directories, shortened:
the replay has `num_turns` 0, the genuine one does not.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import wrap  # noqa: E402

#: .ustabasi/runs/42-.../r1-worker-1790707714/stdout.log line 6 — printed 0.4s into a run
#: that was still reading its prompt.
REPLAYED = json.dumps({
    "type": "result", "subtype": "success", "is_error": False,
    "duration_api_ms": 0, "num_turns": 0, "stop_reason": None,
    "session_id": "7a8199c3", "total_cost_usd": 10.73,
}).encode()

#: .ustabasi/runs/42-.../r1-worker-1790707745/stdout.log, last line — the same session,
#: three minutes later, actually reporting.
GENUINE = json.dumps({
    "type": "result", "subtype": "success", "is_error": False,
    "duration_api_ms": 1283286, "num_turns": 47, "stop_reason": "tool_use",
    "session_id": "7a8199c3", "total_cost_usd": 12.10,
}).encode()

ASSISTANT = b'{"type":"assistant","message":{"role":"assistant","content":[]}}'


class OwnResultTest(unittest.TestCase):
    """`wrap.is_own_result` on one line at a time."""

    def test_a_replayed_result_is_not_this_run_s(self):
        self.assertFalse(wrap.is_own_result(REPLAYED))

    def test_a_genuine_result_is(self):
        self.assertTrue(wrap.is_own_result(GENUINE))

    def test_other_stream_lines_are_not_results(self):
        self.assertFalse(wrap.is_own_result(ASSISTANT))
        self.assertFalse(wrap.is_own_result(b'{"type":"system","subtype":"init"}'))

    def test_an_unparsable_result_line_still_counts(self):
        """Old behaviour is the safe one when the evidence is unreadable: a run whose
        input is never closed hangs until the runtime ceiling kills it."""
        self.assertTrue(wrap.is_own_result(b'{"type":"result", truncated'))

    def test_a_result_without_the_counters_still_counts(self):
        """A CLI that stops reporting `num_turns` must not silently park every run."""
        self.assertTrue(wrap.is_own_result(b'{"type":"result","subtype":"success"}'))


class _FakeProc:
    """Just enough of Popen for `_end_on_result`: it is alive until told otherwise."""

    def __init__(self):
        self.code = None
        self.stopped = []

    def poll(self):
        return self.code

    def terminate(self):
        self.stopped.append("terminate")
        self.code = -15

    def kill(self):
        self.stopped.append("kill")
        self.code = -9


class EndOnResultTest(unittest.TestCase):
    """`wrap._end_on_result` against a stdout log that grows the way a real one does."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-replay-"))
        self.log = self.tmp / "stdout.log"
        self.log.write_bytes(b"")
        self.rfd, self.wfd = os.pipe()
        self.proc = _FakeProc()
        self.state = {"reported": False}

    def tearDown(self):
        import shutil
        for fd in (self.rfd, self.wfd):
            try:
                os.close(fd)
            except OSError:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _watch(self) -> threading.Thread:
        th = threading.Thread(target=wrap._end_on_result,
                              args=(self.log, self.wfd, self.proc, self.state), daemon=True)
        th.start()
        return th

    def _input_is_open(self) -> bool:
        try:
            os.write(self.wfd, b"")
            return True
        except OSError:
            return False

    def test_a_replay_does_not_end_the_run(self):
        """The failure this whole change exists for: the run is only starting."""
        self.log.write_bytes(REPLAYED + b"\n")
        th = self._watch()
        time.sleep(3)                       # two passes of the watcher's own loop
        self.assertFalse(self.state["reported"])
        self.assertTrue(self._input_is_open(), "stdin was closed on a replayed result")
        self.assertEqual(self.proc.stopped, [], "a working run was stopped")
        self.proc.code = 0                  # let the thread leave
        th.join(10)

    def test_the_run_s_own_result_ends_it(self):
        self.log.write_bytes(REPLAYED + b"\n" + ASSISTANT + b"\n")
        th = self._watch()
        time.sleep(3)
        self.assertFalse(self.state["reported"])
        with open(self.log, "ab") as fh:
            fh.write(GENUINE + b"\n")
        deadline = time.time() + 10
        while time.time() < deadline and not self.state["reported"]:
            time.sleep(0.1)
        self.assertTrue(self.state["reported"], "the run's own result was not recognised")
        self.proc.code = 0
        th.join(10)
        self.assertFalse(self._input_is_open(), "stdin was left open after the report")

    def test_a_result_split_across_two_reads_is_still_read_whole(self):
        """The discriminator lives inside the JSON, so half a line must decide nothing."""
        half = len(GENUINE) // 2
        self.log.write_bytes(GENUINE[:half])
        th = self._watch()
        time.sleep(3)
        self.assertFalse(self.state["reported"], "half a result line was acted on")
        with open(self.log, "ab") as fh:
            fh.write(GENUINE[half:] + b"\n")
        deadline = time.time() + 10
        while time.time() < deadline and not self.state["reported"]:
            time.sleep(0.1)
        self.assertTrue(self.state["reported"])
        self.proc.code = 0
        th.join(10)


if __name__ == "__main__":
    unittest.main()
