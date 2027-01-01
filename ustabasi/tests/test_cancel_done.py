"""Cancelling a finished ticket leaves its done status and dependents intact.

Run: python3 -m unittest discover -s tests -p test_cancel_done.py -v
"""
from __future__ import annotations

import subprocess
import sys

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
import test_loop
from test_lanes import LaneCase


class CancelDoneTest(LaneCase):
    def test_a_done_ticket_refuses_cancel_and_still_releases_dependents(self):
        first = self.queue("groundwork")
        self.tick_until(first, ("done",))
        res = subprocess.run(
            [sys.executable, "-m", "ustabasi.cli", "cancel", str(first)],
            cwd=test_loop.ROOT, env=self.env, capture_output=True, text=True,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("already done", res.stderr)
        self.assertEqual(self.ticket_row(first)["status"], "done")

        second = self.queue("follow up", depends=first)
        self.tick_until(second, ("done",))
        self.assertEqual(self.ticket_row(second)["status"], "done")
