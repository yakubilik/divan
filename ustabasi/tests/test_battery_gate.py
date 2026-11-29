"""The battery gate: one push when the Mac has been off its charger for a while, a second
one and no new starts when the battery is nearly empty.

Night watch A65 (28 Oct 2026): the Mac ran on battery from 21:03, died at ~07:39 and was off
until 09:46. Nothing said so; the deadman's push after the reboot read "supervisor went quiet".

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import sqlite3
import unittest
from contextlib import ExitStack
from unittest import mock

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_disk_episode import MIN, T0, EpisodeCase

from ustabasi import config, db, supervisor

ON_BATTERY = """Now drawing from 'Battery Power'
 -InternalBattery-0 (id=7274595)\t85%; discharging; 4:10 remaining present: true
"""
ON_AC = """Now drawing from 'AC Power'
 -InternalBattery-0 (id=7274595)\t100%; charged; 0:00 remaining present: true
"""


class ParseTest(unittest.TestCase):
    def test_battery_and_ac(self):
        self.assertEqual(supervisor.parse_pmset_batt(ON_BATTERY), (True, 85))
        self.assertEqual(supervisor.parse_pmset_batt(ON_AC), (False, 100))

    def test_no_battery_is_none(self):
        self.assertIsNone(supervisor.parse_pmset_batt("Now drawing from 'AC Power'\n"))
        self.assertIsNone(supervisor.parse_pmset_batt(""))

    def test_fake(self):
        with mock.patch.dict(os.environ, {"USTABASI_FAKE_BATTERY": "battery:12"}):
            self.assertEqual(supervisor.battery_state(), (True, 12))
        with mock.patch.dict(os.environ, {"USTABASI_FAKE_BATTERY": "ac"}):
            self.assertEqual(supervisor.battery_state(), (False, 100))
        with mock.patch.dict(os.environ, {"USTABASI_FAKE_BATTERY": "none"}):
            self.assertIsNone(supervisor.battery_state())

    def test_defaults(self):
        self.assertEqual(config.DEFAULTS["battery_tell_minutes"], 10)
        self.assertEqual(config.DEFAULTS["battery_min_percent"], 20)


class GateTest(EpisodeCase):
    def batt(self, state, at: float):
        with ExitStack() as st:
            st.enter_context(mock.patch.object(config, "STATE_DIR", self.state))
            st.enter_context(mock.patch.object(config, "CONFIG_FILE", self.cfg))
            st.enter_context(mock.patch.object(db, "now", lambda: T0 + at))
            with db.tx() as conn:
                return supervisor.battery_gate(conn, config.load(), state)

    def battery_pushes(self) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT text FROM notifications WHERE kind='battery' ORDER BY id")]
        conn.close()
        return rows

    def test_on_power_is_silent(self):
        for i in range(5):
            self.assertIsNone(self.batt((False, 100), i * 5 * MIN))
        self.assertIsNone(self.batt(None, 30 * MIN))
        self.assertEqual(self.battery_pushes(), [])

    def test_one_push_after_ten_minutes_then_the_gate_at_twenty(self):
        self.assertIsNone(self.batt((True, 90), 0))
        self.assertIsNone(self.batt((True, 89), 5 * MIN))
        self.assertEqual(self.battery_pushes(), [], "not before battery_tell_minutes")
        self.assertIsNone(self.batt((True, 88), 10 * MIN))
        self.assertIsNone(self.batt((True, 60), 3 * 60 * MIN))
        sent = self.battery_pushes()
        self.assertEqual(len(sent), 1, sent)
        self.assertIn("Mac not charging for 10 min, battery 88%", sent[0])

        self.assertIsNone(self.batt((True, 21), 8 * 60 * MIN))
        self.assertEqual(self.batt((True, 20), 8 * 60 * MIN + 5 * MIN), 20, "at the floor the gate closes")
        self.assertEqual(self.batt((True, 9), 9 * 60 * MIN), 9)
        sent = self.battery_pushes()
        self.assertEqual(len(sent), 2, sent)
        self.assertIn("battery 20%", sent[1])
        self.assertIn("I start no new work", sent[1])

        # back on the charger: the gate opens, one line, and the next episode starts over
        self.assertIsNone(self.batt((False, 10), 9 * 60 * MIN + 5 * MIN))
        sent = self.battery_pushes()
        self.assertEqual(len(sent), 3, sent)
        self.assertIn("back on power", sent[2])
        self.assertIsNone(self.batt((True, 80), 10 * 60 * MIN))
        self.assertIsNone(self.batt((True, 80), 10 * 60 * MIN + 10 * MIN))
        self.assertEqual(len(self.battery_pushes()), 4)

    def test_a_short_unplug_says_nothing(self):
        self.batt((True, 95), 0)
        self.batt((True, 94), 5 * MIN)
        self.batt((False, 94), 8 * MIN)
        self.assertEqual(self.battery_pushes(), [])

    def test_zero_turns_both_off(self):
        self._cfg(disk_report=[], deliveries=[], battery_tell_minutes=0, battery_min_percent=0)
        self.batt((True, 50), 0)
        self.assertIsNone(self.batt((True, 5), 600 * MIN))
        self.assertEqual(self.battery_pushes(), [])


class TickTest(EpisodeCase):
    def test_a_flat_battery_holds_new_starts(self):
        with ExitStack() as st:
            st.enter_context(mock.patch.object(config, "STATE_DIR", self.state))
            st.enter_context(mock.patch.object(config, "CONFIG_FILE", self.cfg))
            st.enter_context(mock.patch.dict(os.environ, {
                "USTABASI_FAKE_BATTERY": "battery:15", "USTABASI_FAKE_FREE_GB": "100",
                "USTABASI_FAKE_NET": "up", "USTABASI_FAKE_LOAD": "0",
                "FAKE_XCRUN_DEVICES": str(self.devices), "FAKE_XCRUN_LOG": str(self.xlog)}))
            st.enter_context(mock.patch.object(supervisor, "start_stage",
                                               side_effect=AssertionError("started on a flat battery")))
            supervisor.tick()
        log = (self.state / "supervisor.log").read_text() if (self.state / "supervisor.log").exists() else ""
        self.assertIn("battery 15% <= 20%; nothing started", log)


if __name__ == "__main__":
    unittest.main()
