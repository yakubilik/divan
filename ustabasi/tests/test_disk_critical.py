"""The disk gate's second push, and the build cache its cleanup frees.

Night watch A42 (17 Oct 2026): a disk episode went from 4.8 GB free (its one push) down to
0.6 GB under four workers and the owner never heard of it; the push also listed builds/ (1.9 GB)
as deletable while the cleanup freed 0.0 GB, because all of builds/ was the Divan
delivery's own build_dir and 1.7 GB of it its derived data. Now:

- once per episode, the first pass under `disk_critical_gb` (default 2) sends a push with
  the free space of that moment, the running tickets that grew most since the episode began
  (top 3) and the /tmp folders over 500 MB they wrote to;
- a delivery's `build_cache` (Divan's `dd/`) is deleted by the cleanup, its kept build
  (`Divan.app`, what an install retry installs) never.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_disk_episode import MIN, EpisodeCase

from ustabasi import config, supervisor


def fill(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(size))
    return path


class CriticalPushTest(EpisodeCase):
    def critical(self) -> list[str]:
        return [p for p in self.pushes() if "Disk critical" in p]

    def test_default_is_two_gb(self):
        self.assertEqual(config.DEFAULTS["disk_critical_gb"], 2)

    def test_once_per_episode_and_only_under_the_threshold(self):
        self.gate(4.8, 0)
        self.gate(2.0, 5 * MIN)             # at the threshold is not under it
        self.gate(2.5, 10 * MIN)
        self.assertEqual(self.critical(), [])
        self.gate(1.9, 12 * MIN)
        self.gate(1.2, 20 * MIN)
        self.gate(0.6, 60 * MIN)
        self.gate(2.5, 70 * MIN)
        self.gate(0.6, 80 * MIN)
        sent = self.critical()
        self.assertEqual(len(sent), 1, sent)
        self.assertIn("1.9 GB free", sent[0], "the free space of that moment")
        self.assertNotIn("4.8", sent[0])
        self.assertIn("critical line 2 GB", sent[0])
        self.assertIn("leave the running work alone", sent[0])

        # the episode ends; the next one gets its own
        self.gate(7, 90 * MIN)
        self.gate(7, 121 * MIN)
        self.assertTrue(any("recovered" in m for m in self.disk_events()))
        self.gate(1.5, 130 * MIN)
        sent = self.critical()
        self.assertEqual(len(sent), 2, sent)
        self.assertIn("1.5 GB free", sent[1])

    def test_a_disk_that_stays_over_the_threshold_sends_no_critical_push(self):
        for m in range(0, 300, 30):
            self.gate(3, m * MIN)
        self.assertEqual(self.critical(), [])
        self.assertEqual(len(self.pushes()), 1, "only the 2-hour one")

    def test_zero_turns_it_off(self):
        self._cfg(disk_critical_gb=0)
        self.gate(0.5, 0)
        self.assertEqual(self.critical(), [])


class GrowthTest(EpisodeCase):
    """Four running tickets: the push names the three that grew most, biggest first, and the
    big /tmp folder one of them is in."""

    def setUp(self):
        super().setUp()
        self.wt = self.state / "wt"
        self.runs = self.state / "runs"
        self.ids = {}
        for name in ("big", "mid", "small", "tiny"):
            tid = self.ticket()
            wt = self.wt / f"{tid}-{self.slug(tid)}"
            fill(wt / "base.bin", 1_000_000)
            self.set_row(tid, status="running", stage="worker", worktree=str(wt))
            self.ids[name] = tid
        self.idle = self.ticket()       # queued, not running: never named
        self.tmp_root = self.tmp / "fake-tmp"
        self.procs = []
        # the fills are MBs, not the 50 MB a real push needs to say +0.1 GB
        floor = mock.patch.object(supervisor, "DISK_GROWTH_MIN_BYTES", 1_000_000)
        floor.start()
        self.addCleanup(floor.stop)

    def tearDown(self):
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
        super().tearDown()

    def wt_of(self, name: str) -> Path:
        tid = self.ids[name]
        return self.wt / f"{tid}-{self.slug(tid)}"

    def run_in(self, cwd: Path, name: str) -> None:
        """A process of ticket `name` (its worktree on the command line) sitting in `cwd`."""
        cwd.mkdir(parents=True, exist_ok=True)
        self.procs.append(subprocess.Popen(["/bin/sh", "-c", "sleep 60; : $0", str(self.wt_of(name))],
                                           cwd=cwd, start_new_session=True))

    def test_the_push_names_the_biggest_growers_and_the_tmp_folder(self):
        with mock.patch.object(supervisor, "_tmp_roots", lambda: [str(self.tmp_root)]):
            self.gate(3, 0)             # the baseline
            fill(self.wt_of("big") / "node_modules" / "x", 6_000_000)
            fill(self.runs / f"{self.ids['mid']}-{self.slug(self.ids['mid'])}" / "r1" / "log", 4_000_000)
            fill(self.wt_of("small") / "y", 2_000_000)
            fill(self.wt_of("tiny") / "z", 500_000)
            fill(self.tmp / "fake-tmp" / "xcbuild-big" / "obj", 3_000_000)
            fill(self.tmp / "fake-tmp" / "little" / "obj", 200_000)
            fill(self.tmp / "fake-tmp" / "nobodys" / "obj", 3_000_000)
            self.run_in(self.tmp_root / "xcbuild-big" / "sub", "mid")
            self.run_in(self.tmp_root / "little", "small")
            self.run_in(self.tmp_root / "xcbuild-big", "big")
            time.sleep(0.5)
            with mock.patch.object(supervisor, "DISK_TMP_MIN_BYTES", 1_000_000):
                self.gate(1.7, 20 * MIN)
        sent = [p for p in self.pushes() if "Disk critical" in p]
        self.assertEqual(len(sent), 1, self.pushes())
        text = sent[0]
        self.assertIn("1.7 GB free", text)
        lines = [l for l in text.splitlines() if l.startswith("• #")]
        self.assertEqual(len(lines), 3, text)
        for line, name in zip(lines, ("big", "mid", "small")):
            self.assertTrue(line.startswith(f"• #{self.ids[name]} {self.slug(self.ids[name])}: +"), (line, text))
        self.assertRegex(lines[0], r": \+0\.0 GB \(worktree \+0\.0 GB\)$")     # 6 MB, in the push's own unit
        self.assertNotIn(f"#{self.ids['tiny']} ", text)
        self.assertNotIn(f"#{self.idle} ", text)
        tmp_lines = [l for l in text.splitlines() if l.startswith("• /") or l.startswith(f"• {self.tmp_root}")]
        self.assertEqual(len(tmp_lines), 1, text)
        self.assertIn("xcbuild-big", tmp_lines[0])
        self.assertRegex(tmp_lines[0], rf"\((#{self.ids['mid']}, #{self.ids['big']}|#{self.ids['big']}, "
                                       rf"#{self.ids['mid']})\): \d\.\d GB$", "every ticket in it")
        self.assertNotIn("little", text)
        self.assertNotIn("nobodys", text, "a folder no running ticket touched is not named")

    def test_growth_is_measured_from_the_start_of_the_episode(self):
        with mock.patch.object(supervisor, "_tmp_roots", lambda: []):
            fill(self.wt_of("tiny") / "before", 8_000_000)      # grew before the episode
            self.gate(3, 0)
            fill(self.wt_of("big") / "after", 3_000_000)
            self.gate(1.0, 5 * MIN)
        text = [p for p in self.pushes() if "Disk critical" in p][0]
        lines = [l for l in text.splitlines() if l.startswith("• #")]
        self.assertEqual(len(lines), 1, text)
        self.assertTrue(lines[0].startswith(f"• #{self.ids['big']} "), text)
        self.assertNotIn("/tmp'ye", text)

    def test_running_tickets_are_never_touched(self):
        with mock.patch.object(supervisor, "_tmp_roots", lambda: [str(self.tmp_root)]):
            self.run_in(self.tmp_root / "work", "big")
            self.gate(3, 0)
            self.gate(0.5, 40 * MIN)
            self.gate(0.5, 200 * MIN)
        self.assertTrue(all(p.poll() is None for p in self.procs), "nothing was stopped")
        for name in self.ids:
            self.assertTrue((self.wt_of(name) / "base.bin").exists())
            self.assertEqual(self.ticket_row(self.ids[name])["status"], "running")


class BuildCacheTest(EpisodeCase):
    """builds/ as it was on 17 Oct 2026: only the Divan delivery's build_dir, holding the kept
    build an install retry is waiting to install and the derived data."""

    def setUp(self):
        super().setUp()
        self.bd = self.state / "builds" / "divan"
        self.app = fill(self.bd / "Divan.app" / "Divan", 1_000_000).parent
        self.dd = fill(self.bd / "dd" / "Build" / "Products" / "Release-iphoneos" / "Divan.app" / "Divan",
                       3_000_000).parents[3]
        fill(self.bd / "dd" / "ModuleCache.noindex" / "m", 2_000_000)
        self.sha = fill(self.bd / "prebuild.sha", 41)
        self._cfg(deliveries=[{"name": "App", "repo": str(self.repo), "cmd": ["true"],
                               "install_cmd": ["true"], "build_dir": str(self.bd), "build_cache": ["dd"]}])

    def pending(self, running=None) -> None:
        supervisor_db_ready = self.state / "ustabasi.db"
        if not supervisor_db_ready.exists():
            self.gate(10, -MIN)         # a pass with room: makes the db, opens no episode
        self.set_meta("delivery:App", json.dumps({
            "last": {"ok": True, "ts": time.time() - 3600, "tickets": [7],
                     "install_pending": "phone unreachable"},
            "last_ok": time.time() - 3600,
            "install_pending": {"tickets": [7], "why": "phone unreachable", "since": time.time() - 3600,
                                "retry_at": 0, "tries": 2, "running": running}}))

    def test_the_cache_goes_and_the_build_kept_for_an_install_retry_stays(self):
        self.pending()
        self.gate(3, 0)
        self.gate(3, 30 * MIN)
        self.assertFalse(self.dd.exists())
        self.assertTrue((self.app / "Divan").exists(), "the kept build waiting for install")
        self.assertTrue(self.sha.exists())
        events = self.disk_events()
        self.assertTrue(any(re.search(r"disk cleanup: the divan build's cache dd deleted, \d\.\d GB freed", m)
                            for m in events), events)
        self.assertGreaterEqual(float(self.meta("disk_freed")), 5_000_000, "the cache's bytes are counted")

    def test_nothing_goes_while_an_install_retry_runs(self):
        self.pending(running={"pid": 1, "started": time.time()})
        self.gate(3, 0)
        self.gate(3, 30 * MIN)
        self.assertTrue(self.dd.exists())
        self.assertTrue(self.app.exists())

    def test_a_cache_outside_the_build_dir_is_ignored(self):
        outside = fill(self.state / "builds" / "other" / "f", 1000).parent
        self._cfg(deliveries=[{"name": "App", "repo": str(self.repo), "cmd": ["true"],
                               "build_dir": str(self.bd), "build_cache": ["../other", ".", "Divan.app/.."]}])
        self.pending()
        self.gate(3, 0)
        self.gate(3, 30 * MIN)
        self.assertTrue(outside.exists())
        self.assertTrue(self.app.exists())
        self.assertTrue(self.dd.exists())

    def test_the_divan_delivery_names_dd_as_its_cache(self):
        from isolate import example_config
        d = example_config()["deliveries"][0]
        self.assertEqual(d["build_cache"], ["dd"])
        self.assertIn('-derivedDataPath "$OUT/dd"', (config.REPO_DIR / "bin" / "deliver-divan.sh").read_text())
        self.assertIn('"$OUT/Divan.app"', (config.REPO_DIR / "bin" / "deliver-divan.sh").read_text())

    def meta(self, key: str):
        conn = sqlite3.connect(self.state / "ustabasi.db")
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        conn.close()
        return row[0] if row else None


if __name__ == "__main__":
    unittest.main()
