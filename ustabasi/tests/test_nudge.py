"""The finished run wakes the queue itself, instead of the queue finding out on a timer.

Two levels. The wrapper's end of it — does it ring the bell, at the right moment, in
its own session, and does a broken bell still leave a clean run — is tested against
`wrap.py` directly, because those are the properties that make the optimisation safe
to have at all. Then one end-to-end case, which is the whole point: a ticket that
reaches `done` off a single tick, with nobody pushing it.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import wrap  # noqa: E402


def _script(path: Path, body: str) -> list[str]:
    """A python script on disk, as an argv. Written rather than inlined with -c so that
    the nudge under test is an ordinary external command, like the real one."""
    path.write_text("import os, sys\nfrom pathlib import Path\n" + body)
    return [sys.executable, str(path)]


class NudgeUnitTest(unittest.TestCase):
    """`wrap._nudge` on its own: what it must do, and what it must never do."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-nudge-"))
        self.run_dir = self.tmp / "run"
        self.run_dir.mkdir()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _wait_for(self, path: Path, timeout: float = 10) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if path.exists():
                return path.read_text()
            time.sleep(0.05)
        self.fail(f"{path.name} was never written; the nudge did not run")

    def test_it_runs_the_command(self):
        out = self.tmp / "rang.txt"
        argv = _script(self.tmp / "bell.py", f"Path({str(out)!r}).write_text('rung')\n")
        wrap._nudge(argv, self.run_dir).wait(10)
        self.assertEqual(self._wait_for(out), "rung")

    def test_no_nudge_key_does_nothing(self):
        """A run directory written by the version before this one has no `nudge`, and
        must behave exactly as it did then rather than crash on a missing key."""
        wrap._nudge(None, self.run_dir)
        wrap._nudge([], self.run_dir)
        self.assertFalse((self.run_dir / "nudge.error").exists())

    def test_a_broken_command_is_survivable(self):
        """The bell is an optimisation over a timer that already works. If it cannot be
        rung, the run is untouched and the sweep picks the stage up as it always did."""
        wrap._nudge([str(self.tmp / "does-not-exist")], self.run_dir)
        err = self._wait_for(self.run_dir / "nudge.error")
        self.assertTrue(err.strip(), "a swallowed failure still has to be written down")
        # stderr.log is read back as the run's own output: a failure to ring a bell is
        # not something the run did, and must not appear there.
        self.assertFalse((self.run_dir / "stderr.log").exists())

    def test_it_leaves_our_process_group(self):
        """The property that stops this being a foot-gun: the supervisor kills a stuck
        run by signalling the wrapper's whole group, and a pass caught in that group
        would die halfway through moving the queue on."""
        out = self.tmp / "pgid.txt"
        argv = _script(self.tmp / "pg.py", f"Path({str(out)!r}).write_text(str(os.getpgrp()))\n")
        wrap._nudge(argv, self.run_dir).wait(10)
        self.assertNotEqual(int(self._wait_for(out)), os.getpgrp(),
                            "the nudge shares our process group and would be killed with us")


class NudgeWrapperTest(unittest.TestCase):
    """`wrap.py` run as the supervisor runs it: a real stage, a real bell."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-wrapper-"))
        self.run_dir = self.tmp / "run"
        self.run_dir.mkdir()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, spec: dict) -> int:
        (self.run_dir / "cmd.json").write_text(json.dumps(spec))
        r = subprocess.run([sys.executable, "-m", "ustabasi.wrap", str(self.run_dir)],
                           cwd=str(ROOT), capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": str(ROOT)})
        return r.returncode

    def test_exit_code_is_on_disk_before_the_bell_rings(self):
        """The pass the bell wakes reads `exit.code` to decide what happened. If it can
        arrive first, the pass sees a run still going and goes back to sleep — the exact
        five minutes this was built to remove."""
        seen = self.tmp / "seen.txt"
        argv = _script(
            self.tmp / "peek.py",
            f"Path({str(seen)!r}).write_text("
            f"    Path({str(self.run_dir / 'exit.code')!r}).read_text() "
            f"    if Path({str(self.run_dir / 'exit.code')!r}).exists() else 'MISSING')\n")
        code = self._run({"argv": [sys.executable, "-c", "print('work')"],
                          "cwd": str(self.tmp), "env": {}, "nudge": argv})
        self.assertEqual(code, 0)
        deadline = time.time() + 10
        while time.time() < deadline and not seen.exists():
            time.sleep(0.05)
        self.assertEqual(seen.read_text(), "0",
                         "the bell rang before the exit code it is announcing was readable")

    def test_a_failing_stage_still_rings(self):
        """A stage that failed is news the queue needs soonest — that is the round that
        gets requeued. Ringing only on success would make failure the slow path."""
        out = self.tmp / "rang.txt"
        argv = _script(self.tmp / "bell.py", f"Path({str(out)!r}).write_text('rung')\n")
        code = self._run({"argv": [sys.executable, "-c", "raise SystemExit(3)"],
                          "cwd": str(self.tmp), "env": {}, "nudge": argv})
        self.assertEqual(code, 3)
        self.assertEqual((self.run_dir / "exit.code").read_text(), "3")
        deadline = time.time() + 10
        while time.time() < deadline and not out.exists():
            time.sleep(0.05)
        self.assertTrue(out.exists(), "a failed stage did not wake the queue")


class NudgeSpawnTest(LoopCase):
    """What the supervisor writes into cmd.json, which is where the decision lives."""

    def _spec(self, nudge: bool) -> dict:
        cfg = json.loads(self.cfg.read_text())
        cfg["nudge"] = nudge
        self.cfg.write_text(json.dumps(cfg))
        # With the bell on, the worker's end is not the end of the case: the pass it wakes
        # starts the check, whose own bell wakes the pass that starts the verifier, and so on.
        # Such a pass runs in the checkout and names nothing of this case, so tearDown does
        # not see it: it stopped a check that had already rung, and then found the verifier
        # started meanwhile (macOS CI, 7 Dec 2026). A worker that reports `waiting` ends the
        # chain at its first pass: the ticket is parked on a clock and nothing else starts.
        env = {**self.env, "FAKE_WORKER_MODE": "waiting"} if nudge else self.env
        tid = self.ticket()
        self.cli("tick", env=env)
        # upper bounds on the waits, not delays, as in the end-to-end case below
        self.wait_for_run_to_end(tid, "worker", timeout=120)
        if nudge:
            self._wait_for_the_woken_pass(tid, timeout=120)
        return self.last_run_cmd(tid, "worker")

    def _wait_for_the_woken_pass(self, tid: int, timeout: float) -> None:
        """Block until the pass the worker's bell woke has parked the ticket and is over.

        Over is the queue's own lock being free, which a pass holds from start to end. It is
        tried only once the ticket is parked: taken any earlier, it could make the very pass
        this waits for find the queue busy and skip."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.ticket_row(tid)["wake_at"]:
                with open(self.state / "supervisor.lock") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        return
                    except BlockingIOError:
                        pass
            time.sleep(0.05)
        self.fail(f"the bell never got #{tid} parked\n{self.cli('show', str(tid))}")

    def test_on_by_config(self):
        spec = self._spec(True)
        self.assertIn("nudge", spec)
        self.assertEqual(spec["nudge"][-2:], ["ustabasi.cli", "tick"])

    def test_off_by_config(self):
        """Off must mean no key at all, not an empty one: wrap treats a missing key as
        the old behaviour, and that is the path a downgrade has to land on."""
        self.assertNotIn("nudge", self._spec(False))


class NudgeEndToEndTest(LoopCase):
    """The reason for all of the above."""

    def setUp(self):
        super().setUp()
        cfg = json.loads(self.cfg.read_text())
        cfg["nudge"] = True          # LoopCase turns it off; here it is the subject
        self.cfg.write_text(json.dumps(cfg))

    def test_one_tick_carries_a_ticket_all_the_way(self):
        """Before this, every handoff — worker to check, check to verifier, verifier back
        to worker — waited for the next timer. This ticket takes six of them and used to
        need six ticks; now the first one is the only push it gets."""
        tid = self.ticket()
        self.cli("tick")
        # an upper bound on the wait, not a delay: the six stages take about a minute on an
        # idle Mac, and past 120 s at load 20+ (#375's check, 20 Oct 2026, stalled in nothing
        # but time at verifier r2)
        deadline = time.time() + 300
        head = self.status(tid)
        while time.time() < deadline:
            head = self.status(tid)
            if any(w in head for w in ("[done", "[blocked", "[failed")):
                break
            time.sleep(0.5)
        show = self.cli("show", str(tid))
        self.assertIn("[done", head, f"the queue stalled without a second tick\n{show}")
        self.assertIn("r2]", head, "the verifier should still have bounced round 1")
        self.assertIn("merged into main", show)
