"""No new run starts on a nearly full disk.

On 1 Oct 2026 #80 died of ENOSPC mid-run: the disk filled under the worker and the round
was lost, and nothing in the queue had looked at free space before starting it. Now a
tick checks the volume holding the worktrees first; under `min_free_gb` nothing new is
started, the tickets just wait.

Night watch A33 (15 Oct 2026): the gate closed seven times in a day, each with the same
push, and only waited. Now closing sends nothing; an episode lasts until the disk has stayed
1 GB above the limit for 30 minutes; 30 minutes in, the queue deletes what it owns (its
simulators, superseded builds, wt/ folders git forgot); 2 hours in, one message names what
holds the space. Those cases run the gate in this process with the clock mocked.

Free space is faked with USTABASI_FAKE_FREE_GB, so nothing here fills a disk.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import time
import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase

from ustabasi import config


class DiskGateTest(LoopCase):
    def _env(self, free: float) -> dict:
        return {**self.env, "USTABASI_FAKE_FREE_GB": str(free)}

    def disk_notifications(self) -> list[dict]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("SELECT * FROM notifications WHERE kind='disk' ORDER BY id")]
        conn.close()
        return rows

    def runs(self, tid: int) -> list:
        return list((self.state / "runs").glob(f"{tid}-*/*"))

    def test_default_is_five_gb(self):
        self.assertEqual(config.DEFAULTS["min_free_gb"], 5)

    def test_below_the_limit_nothing_starts_and_the_ticket_just_waits(self):
        tid = self.ticket()
        for _ in range(3):
            self.cli("tick", env=self._env(2.5))
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "queued")
        self.assertEqual(row["stage"], "worker")
        self.assertEqual(row["crashes"], 0)
        self.assertFalse(row["escalation"])
        self.assertEqual(self.runs(tid), [], "a run was started on a full disk")
        self.assertEqual(self.notifications(tid), [], "the ticket itself is not red")

        # space comes back: the same ticket starts on the next pass, untouched
        self.cli("tick", env=self._env(50))
        self.assertTrue(self.runs(tid), "the queue did not resume once the disk had room")

    def test_closing_the_gate_sends_no_push(self):
        self.ticket()
        for _ in range(3):
            self.cli("tick", env=self._env(3))
        self.assertEqual(self.disk_notifications(), [])
        conn = sqlite3.connect(self.state / "ustabasi.db")
        lows = conn.execute("SELECT msg FROM events WHERE kind='disk'").fetchall()
        conn.close()
        self.assertEqual(len(lows), 1, lows)
        self.assertIn("3.0 GB free, under min_free_gb 5", lows[0][0])

    def test_closing_the_gate_starts_the_disk_cleaner_once(self):
        """5 Nov 2026: the Mac's cleaner runs the moment the gate closes, not an hour later."""
        mark = self.tmp / "cleaner-ran"
        cfg = json.loads(self.cfg.read_text())
        cfg["disk_cleaner_cmd"] = ["/bin/sh", "-c", f"echo x >> {mark}"]
        self.cfg.write_text(json.dumps(cfg))
        for _ in range(3):
            self.cli("tick", env=self._env(3))
        for _ in range(50):
            if mark.exists():
                break
            time.sleep(0.1)
        self.assertEqual(mark.read_text(), "x\n", "started once per episode, at the closing")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        msgs = [r[0] for r in conn.execute("SELECT msg FROM events WHERE kind='disk'")]
        conn.close()
        self.assertIn("disk cleaner started (gate closed)", msgs)

    def test_no_cleaner_configured_starts_nothing(self):
        self.cli("tick", env=self._env(3))
        conn = sqlite3.connect(self.state / "ustabasi.db")
        msgs = [r[0] for r in conn.execute("SELECT msg FROM events WHERE kind='disk'")]
        conn.close()
        self.assertFalse([m for m in msgs if "cleaner" in m], msgs)

    def test_a_tick_runs_the_cleanup_half_an_hour_into_an_episode(self):
        """The wiring: an episode opened 31 minutes ago, one pass, the cleanup happens."""
        self.cli("tick", env=self._env(3))
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE meta SET value=? WHERE key='disk_low_since'", (time.time() - 31 * 60,))
        conn.commit()
        conn.close()
        self.cli("tick", env=self._env(3))
        conn = sqlite3.connect(self.state / "ustabasi.db")
        msgs = [r[0] for r in conn.execute("SELECT msg FROM events WHERE kind='disk'")]
        conn.close()
        self.assertTrue(any(m.startswith("disk cleanup freed") for m in msgs), msgs)
        self.assertEqual(self.disk_notifications(), [])

    def test_a_run_in_progress_is_not_killed(self):
        self._cfg(stale_minutes=60)
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        self.cli("tick", env={**env, "USTABASI_FAKE_FREE_GB": "50"})
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "running")
        pid = row["pid"]
        try:
            for _ in range(2):
                self.cli("tick", env={**env, "USTABASI_FAKE_FREE_GB": "1"})
            row = self.ticket_row(tid)
            self.assertEqual(row["status"], "running")
            self.assertEqual(row["pid"], pid)
            self.assertEqual(row["crashes"], 0)
            os.kill(pid, 0)                     # still alive, raises if it was killed
            # closing the gate is not a push; 1 GB is under disk_critical_gb, which is one
            # (#328), sent while the run carries on
            texts = [n["text"] for n in self.disk_notifications()]
            self.assertEqual(len(texts), 1, texts)
            self.assertIn("Disk critical: 1.0 GB free", texts[0])
        finally:
            self._kill_runs()

    def test_a_finished_run_moves_on_but_the_next_stage_waits(self):
        tid = self.ticket()
        self.cli("tick", env=self._env(50))
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=self._env(1))
        row = self.ticket_row(tid)
        self.assertEqual((row["status"], row["stage"]), ("queued", "check"))
        self.assertEqual(row["crashes"], 0)
        self.assertEqual(list((self.state / "runs").glob(f"{tid}-*/*-check-*")), [])

    def test_ls_says_the_queue_waits_for_disk(self):
        self.ticket()
        out = self.cli("ls", env=self._env(2.3))
        self.assertIn("WAITING FOR DISK", out)
        self.assertIn("2.3 GB free", out)
        self.assertNotIn("WAITING FOR DISK", self.cli("ls", env=self._env(80)))

    def _kill_runs(self):
        conn = sqlite3.connect(self.state / "ustabasi.db")
        pids = [r[0] for r in conn.execute("SELECT pid FROM tickets WHERE pid IS NOT NULL")]
        conn.close()
        for pid in pids:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


if __name__ == "__main__":
    unittest.main()
