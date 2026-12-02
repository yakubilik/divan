"""A check that only ran out of clock on a loaded Mac is the machine's problem, not the owner's.

Night watch A23, 25 Oct 2026: 35 check kills at the 45+25 min ceiling with no failing test,
five "check stuck 3x" FAILED pushes (#525, #489, #526, #546, #545) and hourly reminders for
correct code. Such a kill now goes back to the check stage uncounted, any number of times;
past `clock_kill_quiet_max` of them the ticket sends one plain push, once.

Run: python3 -m unittest discover -s tests -p test_check_load_kill.py -v
"""
from __future__ import annotations

import os
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_check_ceiling import CheckCeilingTest  # noqa: E402
from ustabasi import config  # noqa: E402

CORES = os.cpu_count() or 1
#: well over the default 2.0 per core on any Mac
LOADED = str(10 * CORES)
CLEAN = "echo 'Ran 12 tests so far'; sleep 60"
RED = ("echo 'ok   test_a.py 3s'; echo 'FAIL test_x.py 9s'; "
       "echo 'AssertionError: the-reason-it-broke'; sleep 60")


class CheckKilledOnLoadTest(CheckCeilingTest):

    def setUp(self):
        super().setUp()
        self.env["USTABASI_FAKE_LOAD"] = LOADED

    def events(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=? ORDER BY id", (tid,))]
        conn.close()
        return rows

    def loaded_events(self, tid: int) -> list[str]:
        return [e for e in self.events(tid) if e.startswith("ran out of clock on a loaded Mac")]

    def assert_never_red(self, tid: int) -> None:
        row = self.ticket_row(tid)
        self.assertEqual(row["crashes"], 0, "a kill on a loaded Mac was counted as stuck")
        self.assertEqual(row["stage"], "check")
        self.assertIn(row["status"], ("queued", "running"), self.cli("show", str(tid), "--events", "60"))
        self.assertFalse(row["escalation"])
        self.assertEqual(self.notifications(tid, ("failed", "blocked", "reminder")), [])

    def test_kills_on_a_loaded_mac_are_requeued_uncounted_any_number_of_times(self):
        # max_crashes 1 (CheckCeilingTest): before, the third kill in a round failed the ticket
        tid = self.ticket(verify_cmd=CLEAN)
        self.tick_until_stuck(tid, 5)
        self.assert_never_red(tid)
        loaded = self.loaded_events(tid)
        self.assertGreaterEqual(len(loaded), 5, self.events(tid))
        self.assertEqual(loaded[0], f"ran out of clock on a loaded Mac (load {LOADED}); requeued, not counted")
        self.assertFalse(any("retried once" in e for e in self.events(tid)),
                         "the one-retry rule spent itself on a loaded-Mac kill")
        # ticks past the kills start no reminders: nothing is red
        for _ in range(3):
            self.cli("tick")
        self.assert_never_red(tid)

    def test_one_plain_push_once_past_clock_kill_quiet_max(self):
        self._cfg(clock_kill_quiet_max=2)
        tid = self.ticket(verify_cmd=CLEAN)
        self.tick_until_stuck(tid, 2)
        self.assertEqual(self.notifications(tid, ("load",)), [], "pushed before the limit was passed")
        self.tick_until_stuck(tid, 3)
        pushes = self.notifications(tid, ("load",))
        self.assertEqual(len(pushes), 1, pushes)
        self.assertIn("too loaded to finish its check", pushes[0]["text"])
        self.assertIn("check", pushes[0]["text"])
        self.tick_until_stuck(tid, 6)
        self.assertEqual(len(self.notifications(tid, ("load",))), 1, "the load push repeated")
        self.assert_never_red(tid)

    def test_a_failing_test_on_a_loaded_mac_still_goes_back_to_the_worker(self):
        tid = self.ticket(verify_cmd=RED)
        round_before = self.ticket_row(tid)["round"]
        self.tick_until_stuck(tid, 1)
        self.back_to_the_worker(tid, round_before)
        self.assertEqual(self.loaded_events(tid), [])

    def test_an_unloaded_mac_behaves_as_before(self):
        self.env["USTABASI_FAKE_LOAD"] = "0"
        tid = self.ticket(verify_cmd=CLEAN)
        self.tick_until_stuck(tid, 3)
        self.cli("tick")
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "failed", self.cli("show", str(tid), "--events", "60"))
        self.assertEqual(self.loaded_events(tid), [])
        self.assertTrue(any("retried once" in e for e in self.events(tid)))

    def test_load_gate_off_turns_the_rule_off(self):
        self._cfg(max_load_per_core=0)
        tid = self.ticket(verify_cmd=CLEAN)
        self.tick_until_stuck(tid, 3)
        self.cli("tick")
        self.assertEqual(self.ticket_row(tid)["status"], "failed")
        self.assertEqual(self.loaded_events(tid), [])

    def test_the_default(self):
        self.assertEqual(config.DEFAULTS["clock_kill_quiet_max"], 6)


# the inherited CheckCeilingTest cases run in their own module already
for _name in [n for n in vars(CheckCeilingTest) if n.startswith("test_")]:
    setattr(CheckKilledOnLoadTest, _name, None)
del CheckCeilingTest

if __name__ == "__main__":
    unittest.main()
