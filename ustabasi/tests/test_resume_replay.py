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

    def test_fifo_unlinks_on_result_and_followup_turn_waits_for_its_own_result(self):
        from ustabasi import supervisor
        fifo = self.tmp / "stdin.fifo"
        os.mkfifo(fifo, 0o600)
        th = threading.Thread(target=wrap._end_on_result,
                              args=(self.log, self.wfd, self.proc, self.state, fifo), daemon=True)
        th.start()
        followup = b'{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"working"}]}}\n'
        with open(self.log, "ab") as fh:
            fh.write(GENUINE + b"\n" + followup)
        deadline = time.time() + 10
        while time.time() < deadline and fifo.exists():
            time.sleep(0.05)
        self.assertFalse(fifo.exists(), "stdin.fifo stayed on disk after the first result")
        # A follow-up turn is in progress, so the process is not terminated while it finishes.
        old_grace = wrap.EXIT_GRACE_SECONDS
        wrap.EXIT_GRACE_SECONDS = 1
        try:
            time.sleep(1.5)
            self.assertEqual(self.proc.stopped, [], "follow-up turn was terminated mid-turn")
            with open(self.log, "ab") as fh:
                fh.write(GENUINE + b"\n")
            end = time.time() + 8
            while time.time() < end and "terminate" not in self.proc.stopped:
                time.sleep(0.1)
            self.assertTrue(self.state["reported"])
            self.assertIn("terminate", self.proc.stopped)
        finally:
            wrap.EXIT_GRACE_SECONDS = old_grace
        th.join(10)
        # Even before a FIFO is unlinked, `_say` refuses once stdout.log ends on a genuine result.
        run_dir = self.tmp / "reported-run"
        run_dir.mkdir()
        late_fifo = run_dir / "stdin.fifo"
        os.mkfifo(late_fifo, 0o600)
        (run_dir / "stdout.log").write_bytes(GENUINE + b"\n")
        self.assertFalse(supervisor._say({"run_dir": str(run_dir)}, "too late"))


class PrivateRunPermissionsTest(unittest.TestCase):
    """State and run directories are 0700 and logs/metadata are 0600 under umask 022,
    without altering the umask inherited by commands the worker runs."""

    def test_state_run_dirs_and_logs_are_private(self):
        import shutil
        import subprocess
        from ustabasi import config, notify, supervisor
        tmp = Path(tempfile.mkdtemp(prefix="ustabasi-perms-"))
        prev_state = os.environ.get("USTABASI_STATE_DIR")
        prev_umask = os.umask(0o022)
        os.environ["USTABASI_STATE_DIR"] = str(tmp / "state")
        try:
            config.ensure_dirs()
            p = config.paths()
            self.assertEqual(p["state"].stat().st_mode & 0o777, 0o700)
            self.assertEqual(p["runs"].stat().st_mode & 0o777, 0o700)
            supervisor.log("hello")
            notify._warn("notice")
            self.assertEqual(p["log"].stat().st_mode & 0o777, 0o600)

            run_dir = supervisor.new_run_dir(p["runs"] / "1-test", 1, "check")
            self.assertEqual(run_dir.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(run_dir.stat().st_mode & 0o777, 0o700)
            child_out = tmp / "child-created.txt"
            supervisor._write_private(run_dir / "cmd.json", json.dumps({
                "argv": [sys.executable, "-c", f"open({str(child_out)!r}, 'w').write('ok')"],
                "cwd": str(tmp),
                "env": {},
            }))
            self.assertEqual((run_dir / "cmd.json").stat().st_mode & 0o777, 0o600)
            subprocess.run([sys.executable, "-m", "ustabasi.wrap", str(run_dir)],
                           cwd=str(ROOT), check=True, timeout=30)
            for name in ("stdout.log", "stderr.log", "agent.pid", "exit.code"):
                self.assertEqual((run_dir / name).stat().st_mode & 0o777, 0o600, name)
            self.assertEqual(child_out.stat().st_mode & 0o777, 0o644)
        finally:
            os.umask(prev_umask)
            if prev_state is None:
                os.environ.pop("USTABASI_STATE_DIR", None)
            else:
                os.environ["USTABASI_STATE_DIR"] = prev_state
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
