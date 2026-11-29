"""The load gate: a worker or check starts only while the machine can take it.

On 25 Oct 2026 the live config ran 8 slots on an 8-core, 16 GB Air at load averages 17/24/26
with 10 GB in swap. Most of that week's red checks were suites timing out under that load,
and each one cost a worker round to find out and a check again after it. The gate holds a
worker or check start while the one-minute load is over `max_load_per_core` × cores — and
only while a run of the queue's own is in flight, so nothing starves behind load it did not
cause.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import supervisor  # noqa: E402

CORES = os.cpu_count() or 1


class LoadGateTest(unittest.TestCase):
    """`supervisor.load_gate` on one reading at a time."""

    def test_holds_over_the_limit_while_a_run_is_going(self):
        why = supervisor.load_gate({"max_load_per_core": 2.0}, running=3, load=2.0 * CORES)
        self.assertIsNotNone(why)
        self.assertIn(f"on {CORES} cores", why)
        self.assertIn("3 run(s) going", why)

    def test_opens_under_the_limit(self):
        self.assertIsNone(supervisor.load_gate({"max_load_per_core": 2.0}, running=3, load=2.0 * CORES - 0.5))

    def test_never_holds_with_nothing_of_its_own_running(self):
        """Load the queue did not cause it cannot wait out: the first start always goes."""
        self.assertIsNone(supervisor.load_gate({"max_load_per_core": 2.0}, running=0, load=50 * CORES))

    def test_zero_turns_it_off(self):
        self.assertIsNone(supervisor.load_gate({"max_load_per_core": 0}, running=5, load=50 * CORES))
        self.assertIsNone(supervisor.load_gate({}, running=5, load=50 * CORES))

    def test_the_fake_reading_stands_in_for_the_real_one(self):
        os.environ["USTABASI_FAKE_LOAD"] = "7.5"
        try:
            self.assertEqual(supervisor.load1(), 7.5)
        finally:
            del os.environ["USTABASI_FAKE_LOAD"]
        self.assertGreaterEqual(supervisor.load1(), 0.0)

    def test_only_worker_and_check_are_gated(self):
        self.assertEqual(set(supervisor.LOAD_GATED_STAGES), {"worker", "check"})


class LoadGateLoopTest(LoopCase):
    """Two tickets, two slots, and a load reading the test sets itself."""

    def events(self, tid: int) -> str:
        return self.cli("show", str(tid), "--events", "60")

    def test_the_second_worker_waits_for_the_load_and_the_first_never_does(self):
        self._cfg(slots=2, max_load_per_core=2.0)
        release = self.tmp / "release"
        first = self.ticket(goal=f"add a.txt FAKE_FILE=a.txt FAKE_HOLD={release}")
        second = self.ticket()
        high = {**self.env, "USTABASI_FAKE_LOAD": str(4 * CORES)}
        try:
            # nothing of the queue's own is running: the first start goes through whatever
            # the load is; the second sees one run going and the same load, and waits
            self.cli("tick", env=high)
            self.assertIn("running", self.status(first), self.events(first))
            row = self.ticket_row(second)
            self.assertEqual(row["status"], "queued", self.events(second))
            self.assertIsNone(row["started_at"], "the second worker started under the load")
            self.assertEqual(len(list((self.state / "runs").glob(f"{second}-*/r*-worker-*"))), 0)
            # still high on the next pass: still held, and the ticket itself is untouched
            self.cli("tick", env=high)
            row = self.ticket_row(second)
            self.assertEqual(row["status"], "queued")
            self.assertEqual(json.loads(row["notes"] or "[]"), [], "a held ticket got a note")
            # the load comes down: the slot was free all along, and it starts
            self.cli("tick")
            self.assertIn("running", self.status(second), self.events(second))
        finally:
            release.write_text("go\n")

    def test_the_gate_off_starts_both(self):
        self._cfg(slots=2, max_load_per_core=0)
        release = self.tmp / "release"
        first = self.ticket(goal=f"add a.txt FAKE_FILE=a.txt FAKE_HOLD={release}")
        second = self.ticket()
        try:
            self.cli("tick", env={**self.env, "USTABASI_FAKE_LOAD": str(4 * CORES)})
            self.assertIn("running", self.status(first))
            self.assertIn("running", self.status(second), self.events(second))
        finally:
            release.write_text("go\n")


if __name__ == "__main__":
    unittest.main()
