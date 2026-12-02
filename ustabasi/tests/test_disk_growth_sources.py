"""What the disk pushes name: growth outside the worktree, no +0.0 GB growers, and `clean N`
only for tickets it may take.

Night watch A42 (25 Oct 2026): the 13:22 critical push named #542, #538 and #545 "most
growing" at +0.0 GB each while the disk filled with #538's simulator build, its simulators
and DerivedData, because growth counted only a ticket's worktree and runs. The 05:20 push
said "wt/ 7.3 GB - finished/blocked tickets' worktrees: ustabasi clean N" while every
worktree belonged to a running or queued ticket. Now:

- a ticket's growth also counts the simulators carrying its owner tag, the DerivedData
  folders built from its worktree, builds/<id>-* and the build caches (builds/*/dd) its
  delivery holds while it runs, and its scratch folder ($TMPDIR);
- a ticket that grew less than DISK_GROWTH_MIN_BYTES is not named; with nobody named, the
  push lists the biggest `disk_report` places instead;
- the wt/ line names `ustabasi clean <id>` only for done or cancelled tickets that still
  have a worktree, and suggests nothing when there is none.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import plistlib
import re
import time
import unittest
from pathlib import Path
from unittest import mock

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_disk_episode import MIN, EpisodeCase

from ustabasi import supervisor


def fill(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(size))
    return path


class OutsideTheWorktreeTest(EpisodeCase):
    """A running ticket whose worktree does not change while its simulator, DerivedData,
    scratch folder and the build cache of the delivery it is in grow."""

    def setUp(self):
        super().setUp()
        floor = mock.patch.object(supervisor, "DISK_GROWTH_MIN_BYTES", 1_000_000)
        floor.start()
        self.addCleanup(floor.stop)
        self.dd_root = self.tmp / "DerivedData"
        self.dd_root.mkdir()
        self.bd = self.state / "builds" / "app"
        self._cfg(derived_data_dir=str(self.dd_root),
                  deliveries=[{"name": "App", "repo": str(self.repo), "cmd": ["true"],
                               "build_dir": str(self.bd), "build_cache": ["dd"]}])
        self.tid = self.ticket()
        self.wt = self.state / "wt" / f"{self.tid}-{self.slug(self.tid)}"
        fill(self.wt / "base.bin", 1_000_000)
        self.set_row(self.tid, status="running", stage="worker", worktree=str(self.wt))
        self.other = self.ticket()
        self.other_wt = self.state / "wt" / f"{self.other}-{self.slug(self.other)}"
        fill(self.other_wt / "base.bin", 1_000_000)
        self.set_row(self.other, status="running", stage="worker", worktree=str(self.other_wt))
        self.sim = f"App iPhone {supervisor.owner_tag(self.wt)}"

    def sims(self, size: int) -> None:
        self.devices.write_text(json.dumps({"devices": {"iOS-18-2": [
            {"name": self.sim, "udid": "U-1", "state": "Shutdown", "dataPathSize": size},
            {"name": "iPhone 16 Pro", "udid": "U-2", "state": "Shutdown", "dataPathSize": 9_000_000_000}]}}))

    def derived_data(self, size: int) -> None:
        d = self.dd_root / ("App-" + "a" * 28)
        d.mkdir(exist_ok=True)
        with open(d / "info.plist", "wb") as f:
            plistlib.dump({"WorkspacePath": str(self.wt / "ios" / "App.xcworkspace")}, f)
        fill(d / "Build" / "obj", size)

    def critical(self) -> str:
        sent = [p for p in self.pushes() if "Disk critical" in p]
        self.assertEqual(len(sent), 1, self.pushes())
        return sent[0]

    def test_growth_outside_the_worktree_is_named_with_its_kinds(self):
        self.sims(500_000_000)
        self.derived_data(1_000_000)
        self.gate(3, 0)                         # the baseline
        self.sims(3_000_000_000)                # +2.5 GB of simulator
        self.derived_data(4_000_000)            # +4 MB of DerivedData
        fill(self.state / "tmp" / f"{self.tid}-{self.slug(self.tid)}" / "tmp" / "x", 2_000_000)
        self.gate(1.5, 20 * MIN)
        text = self.critical()
        lines = [l for l in text.splitlines() if l.startswith("• #")]
        self.assertEqual(len(lines), 1, text)
        self.assertTrue(lines[0].startswith(f"• #{self.tid} {self.slug(self.tid)}: +2.5 GB ("), text)
        self.assertIn("simulator +2.5 GB", lines[0])
        self.assertIn("DerivedData +0.0 GB", lines[0])
        self.assertIn("tmp +0.0 GB", lines[0])
        self.assertNotIn("worktree", lines[0], "the worktree did not grow")
        self.assertNotIn(f"#{self.other} ", text, "a ticket that did not grow is not named")
        # the queue never deletes a running ticket's simulator or worktree, cleanup or not
        self.gate(1.5, 40 * MIN)
        names = {d["name"] for ds in json.loads(self.devices.read_text())["devices"].values() for d in ds}
        self.assertIn(self.sim, names)
        self.assertTrue(self.wt.exists())

    def test_the_build_cache_a_running_delivery_holds_counts_for_the_tickets_it_covers(self):
        self.gate(10, -MIN)                     # makes the db, opens no episode
        done = self.ticket()
        self.set_row(done, status="done", stage="merged")
        self.set_meta("delivery:App", json.dumps({"running": {"pid": 1, "run_dir": str(self.tmp / "r"),
                                                              "tickets": [done], "started": time.time()}}))
        fill(self.bd / "dd" / "a", 1_000_000)
        self.gate(3, 0)
        fill(self.bd / "dd" / "b", 5_000_000)
        fill(self.bd / "App.app" / "App", 3_000_000)     # the build itself is no cache
        self.gate(1.5, 20 * MIN)
        text = self.critical()
        lines = [l for l in text.splitlines() if l.startswith("• #")]
        self.assertEqual(len(lines), 1, text)
        self.assertRegex(lines[0], rf"^• #{done} {re.escape(self.slug(done))}: \+0\.0 GB \(builds \+0\.0 GB\)$")
        self.assertNotIn(f"#{self.tid} ", text, "the delivery does not cover the running ticket")

    def test_a_ticket_s_own_builds_folder_counts(self):
        self.gate(3, 0)
        fill(self.state / "builds" / f"{self.tid}-sim" / "App.app" / "App", 3_000_000)
        self.gate(1.5, 20 * MIN)
        self.assertRegex(self.critical(), rf"• #{self.tid} \S+: \+0\.0 GB \(builds \+0\.0 GB\)")


class NothingGrewTest(EpisodeCase):
    def setUp(self):
        super().setUp()
        home = self.tmp / "home"
        fill(home / "Devices" / "d", 3_000_000)
        fill(home / "Caches" / "c", 1_000_000)
        fill(home / "small" / "s", 100_000)
        fill(home / "smallest" / "s", 10_000)
        self._cfg(disk_report=[
            {"label": "Caches", "path": str(home / "Caches"), "hint": "app caches"},
            {"label": "small", "path": str(home / "small"), "hint": "-"},
            {"label": "smallest", "path": str(home / "smallest"), "hint": "-"},
            {"label": "Devices", "path": str(home / "Devices"), "hint": "simulators"},
        ])
        self.tid = self.ticket()
        self.wt = self.state / "wt" / f"{self.tid}-{self.slug(self.tid)}"
        fill(self.wt / "base.bin", 1_000_000)
        self.set_row(self.tid, status="running", stage="worker", worktree=str(self.wt))

    def test_a_ticket_that_grew_under_the_floor_is_not_named_and_the_biggest_places_are(self):
        self.gate(3, 0)
        fill(self.wt / "more", 6_000_000)       # 6 MB: +0.0 GB in the push's unit
        self.gate(1.5, 20 * MIN)
        text = [p for p in self.pushes() if "Disk critical" in p][0]
        self.assertNotIn(f"#{self.tid}", text)
        self.assertNotIn("+0.0 GB", text)
        self.assertIn("grew measurably", text)
        lines = [l for l in text.splitlines() if l.startswith("• ")]
        self.assertEqual([l.split(":")[0] for l in lines], ["• Devices", "• Caches", "• small"], text)
        self.assertRegex(lines[0], r"^• Devices: \d+\.\d GB$")


class WorktreeHintTest(EpisodeCase):
    def setUp(self):
        super().setUp()
        self._cfg(disk_report=[{"label": "wt/", "path": "{state}/wt", "hint": "ustabasi clean N"}])
        # these worktrees are plain folders git does not know, which the cleanup would take
        keep = mock.patch.object(supervisor, "_orphan_worktrees", lambda conn: [])
        keep.start()
        self.addCleanup(keep.stop)
        self.ids = {}
        for status in ("running", "queued", "blocked", "failed", "done", "cancelled", "done-gone"):
            tid = self.ticket()
            wt = self.state / "wt" / f"{tid}-{self.slug(tid)}"
            if status != "done-gone":
                fill(wt / "f", 10_000)
            self.set_row(tid, status=status.split("-")[0], worktree=str(wt))
            self.ids[status] = tid

    def wt_line(self) -> str:
        self.gate(3, 0)
        self.gate(3, 120 * MIN)
        text = self.pushes()[-1]
        return [l for l in text.splitlines() if l.startswith("• wt/")][0]

    def test_clean_is_suggested_only_for_done_and_cancelled_tickets_with_a_worktree(self):
        line = self.wt_line()
        ids = [int(i) for i in re.findall(r"ustabasi clean (\d+)", line)]
        self.assertEqual(ids, [self.ids["done"], self.ids["cancelled"]], line)
        self.assertNotIn("clean N", line)

    def test_nothing_is_suggested_when_every_worktree_is_a_live_or_open_ticket_s(self):
        for k in ("done", "cancelled"):
            self.set_row(self.ids[k], status="queued")
        line = self.wt_line()
        self.assertNotIn("clean", line)
        self.assertIn("running, queued or blocked", line)

    def test_a_done_ticket_with_a_run_alive_is_not_suggested(self):
        self.set_row(self.ids["done"], pid=os.getpid())
        line = self.wt_line()
        self.assertEqual([int(i) for i in re.findall(r"ustabasi clean (\d+)", line)], [self.ids["cancelled"]])


if __name__ == "__main__":
    unittest.main()
