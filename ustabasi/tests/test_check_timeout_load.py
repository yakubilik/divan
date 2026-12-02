"""A check that went red on timeouts while the Mac was loaded is run once more first.

Night watch A94, 22 Nov 2026: in a parallel batch #678's merge-only check failed
on two vitest tests timing out at 5000 ms while six tickets ran side by side; it went to
The owner and sat 16 h, and the rerun passed unchanged. #666 lost four check runs to another
lane's live-room tests timing out under load. Such a red check is now rerun once per round,
uncounted, before it counts as red; the load gate holds the rerun until the Mac can take it.

Run: python3 -m unittest discover -s tests -p test_check_timeout_load.py -v
"""
from __future__ import annotations

import os
import sqlite3
import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase

CORES = os.cpu_count() or 1
LOADED = str(10 * CORES)
TAG = "red on a loaded Mac with a timeout"


class CheckTimeoutOnLoadTest(LoopCase):
    def flaky(self) -> str:
        mark = self.tmp / "ran-once"
        return (f"test -f feature.txt && if [ -f {mark} ]; then exit 0; fi; touch {mark}; "
                "echo 'FAIL src/audio-player.test.tsx > plays'; echo 'Error: Test timed out in 5000ms.'; exit 1")

    def events(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=? ORDER BY id", (tid,))]
        conn.close()
        return rows

    def test_a_timeout_on_a_loaded_mac_is_rerun_instead_of_bounced(self):
        tid = self.ticket(verify_cmd=self.flaky())
        env = {**self.env, "USTABASI_FAKE_LOAD": LOADED}
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[done", head, self.cli("show", str(tid), "--events", "60"))
        self.assertFalse(any("Mechanical check" in e for e in self.events(tid)),
                         "the worker was sent back over the machine's load")
        self.assertEqual(sum(e.startswith(TAG) for e in self.events(tid)), 1, self.events(tid))

    def test_a_second_red_in_the_same_round_counts_as_red(self):
        always = ("test -f feature.txt && echo 'Error: Test timed out in 5000ms.' && "
                  f"test -f {self.tmp / 'never'}")
        tid = self.ticket(verify_cmd=always)
        env = {**self.env, "USTABASI_FAKE_LOAD": LOADED}
        for _ in range(12):
            self.tick_and_settle(tid, env=env)
            if any("Mechanical check" in e for e in self.events(tid)):
                break
        self.assertTrue(any("Mechanical check" in e for e in self.events(tid)), self.events(tid))
        self.assertEqual(sum(e.startswith(TAG) for e in self.events(tid)), 1, "rerun only once a round")

    def test_on_an_idle_mac_a_timeout_is_red_at_once(self):
        tid = self.ticket(verify_cmd=self.flaky())
        for _ in range(12):
            self.tick_and_settle(tid, env=self.env)
            if any("Mechanical check" in e for e in self.events(tid)) or "[done" in self.status(tid):
                break
        self.assertFalse(any(e.startswith(TAG) for e in self.events(tid)))
        self.assertTrue(any("Mechanical check" in e for e in self.events(tid)),
                        "an unloaded red check goes back to the worker")


if __name__ == "__main__":
    unittest.main()
