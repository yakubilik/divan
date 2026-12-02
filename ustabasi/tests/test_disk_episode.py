"""A disk episode: one per stay under the line, its cleanup at 30 minutes, its message at 2 hours.

Night watch A33 (15 Oct 2026): the disk gate closed seven times in a day (a disk hovering
around min_free_gb opened a new episode every dip), each closing sent the same push, and
the gate only waited while the queue's own leftovers held a large share of the disk. Now:

- closing the gate sends nothing;
- an episode ends only after the disk has stayed DISK_REARM_GB above the limit for 30 min;
- 30 minutes in, with the gate closed, the queue deletes what it owns, once: its tagged
  simulators (the sweep, not waiting its hour), builds/ older than every delivery's last
  successful build, and wt/ folders `git worktree list` no longer knows;
- 2 hours in, with the gate still closed, exactly one message names the biggest users.

The gate runs in this process against a throwaway state dir, with `db.now` mocked so an
episode's hours pass in a test's seconds. Free space is USTABASI_FAKE_FREE_GB; simulators
are the fake `xcrun` in tests/fakebin.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase

from ustabasi import config, db, supervisor

MIN = 60
T0 = 1_800_000_000.0        # the episode clock; file times are real, so never compared to it


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout


class EpisodeCase(LoopCase):
    def setUp(self):
        super().setUp()
        self.devices = self.tmp / "devices.json"
        self.devices.write_text(json.dumps({"devices": {}}))
        self.xlog = self.tmp / "xcrun.log"
        # nothing in these cases may measure the real ~/Library
        self._cfg(disk_report=[], deliveries=[])

    def gate(self, free: float, at: float) -> float | None:
        """One disk-gate pass with `free` GB free, `at` seconds into the test's clock."""
        with ExitStack() as st:
            st.enter_context(mock.patch.object(config, "STATE_DIR", self.state))
            st.enter_context(mock.patch.object(config, "CONFIG_FILE", self.cfg))
            st.enter_context(mock.patch.dict(os.environ, {
                "USTABASI_FAKE_FREE_GB": str(free), "USTABASI_FAKE_NET": "up", "USTABASI_FAKE_LOAD": "0",
                "FAKE_XCRUN_DEVICES": str(self.devices), "FAKE_XCRUN_LOG": str(self.xlog)}))
            st.enter_context(mock.patch.object(db, "now", lambda: T0 + at))
            with db.tx() as conn:
                return supervisor.disk_gate(conn, config.load())

    def disk_events(self) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT msg FROM events WHERE kind='disk' ORDER BY id")]
        conn.close()
        return rows

    def episodes(self) -> int:
        return sum("under min_free_gb" in m for m in self.disk_events())

    def pushes(self) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT text FROM notifications WHERE kind='disk' ORDER BY id")]
        conn.close()
        return rows

    def set_meta(self, key: str, value) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, value))
        conn.commit()
        conn.close()

    def set_row(self, tid: int, **fields) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        for k, v in fields.items():
            conn.execute(f"UPDATE tickets SET {k}=? WHERE id=?", (v, tid))
        conn.commit()
        conn.close()

    def slug(self, tid: int) -> str:
        return self.ticket_row(tid)["slug"]


class HoveringIsOneEpisodeTest(EpisodeCase):
    def test_a_disk_hovering_on_the_line_is_one_episode_not_seven(self):
        # 15 Oct 2026 in miniature: under, just over, under, over the margin briefly, under...
        seq = [(4.8, 0), (5.3, 5), (4.9, 10), (6.2, 15), (4.7, 20), (5.6, 22), (4.6, 24),
               (6.5, 25), (6.3, 40), (6.1, 54)]
        gates = [self.gate(free, m * MIN) for free, m in seq]
        self.assertEqual([g is not None for g in gates],
                         [True, False, True, False, True, False, True, False, False, False],
                         "the gate itself still opens and closes with each tick's free space")
        self.assertEqual(self.episodes(), 1, self.disk_events())
        self.assertFalse(any("recovered" in m for m in self.disk_events()),
                         "29 minutes above the margin is not a recovery")

        # 30 minutes above the margin since 25: the episode is over
        self.gate(6.4, 55 * MIN)
        self.assertTrue(any("recovered" in m for m in self.disk_events()))
        # the next drop is a new episode
        self.gate(4.0, 60 * MIN)
        self.assertEqual(self.episodes(), 2)
        self.assertEqual(self.pushes(), [], "no closing sends a push")

    def test_coming_back_over_the_limit_but_under_the_margin_does_not_count(self):
        self.gate(4.0, 0)
        for m in range(5, 120, 5):
            self.gate(5.5, m * MIN)         # open, but under limit + DISK_REARM_GB
        self.gate(4.0, 125 * MIN)
        self.assertEqual(self.episodes(), 1)
        self.assertFalse(any("recovered" in m for m in self.disk_events()))

    def test_a_dip_resets_the_recovery_clock(self):
        self.gate(4.0, 0)
        self.gate(6.5, 1 * MIN)
        self.gate(5.5, 20 * MIN)            # under the margin: the 30 minutes start again
        self.gate(6.5, 21 * MIN)
        self.gate(6.5, 40 * MIN)
        self.assertFalse(any("recovered" in m for m in self.disk_events()))
        self.gate(6.5, 51 * MIN)
        self.assertTrue(any("recovered" in m for m in self.disk_events()))


class CleanupTest(EpisodeCase):
    """Fake folders in a throwaway state dir: what the queue owns and has finished with goes,
    a live ticket's worktree, builds and simulators stay, and nothing outside is touched."""

    def setUp(self):
        super().setUp()
        self.wt = self.state / "wt"
        self.builds = self.state / "builds"
        self.wt.mkdir(parents=True)
        self.builds.mkdir(parents=True)
        old = time.time() - 86400

        # a live ticket: queued with a real worktree, a build of its own and a simulator
        self.live = self.ticket()
        self.live_wt = self.wt / f"{self.live}-{self.slug(self.live)}"
        _git(self.repo, "worktree", "add", "-q", "-b", "live", str(self.live_wt))
        self.set_row(self.live, worktree=str(self.live_wt))
        self.live_build = self.fill(self.builds / f"{self.live}-{self.slug(self.live)}" / "app.ipa", old)

        # a finished ticket whose worktree record is gone and whose folder was left behind
        self.done = self.ticket()
        self.set_row(self.done, status="done", worktree=None)
        self.done_wt = self.wt / f"{self.done}-{self.slug(self.done)}"
        self.fill(self.done_wt / "node_modules" / "x.js", old)

        # no ticket: a worktree git still knows (a person's) and one whose record was deleted
        self.known = self.wt / "by-hand"
        _git(self.repo, "worktree", "add", "-q", "-b", "by-hand", str(self.known))
        self.forgotten = self.wt / "forgotten"
        _git(self.repo, "worktree", "add", "-q", "-b", "forgotten", str(self.forgotten))
        self.fill(self.forgotten / "big.bin", old)
        subprocess.run(["rm", "-rf", str(self.repo / ".git" / "worktrees" / "forgotten")], check=True)
        # a folder whose repo cannot be told: left alone
        self.unknown = self.wt / "unknown"
        self.fill(self.unknown / "f", old)
        # a link the supervisor made into a main checkout: the link goes, its target stays
        self.outside = self.tmp / "main-checkout-venv"
        self.fill(self.outside / "python", old)
        (self.forgotten / ".venv").symlink_to(self.outside)

        # builds: the delivery's own folder (old, kept), one older and one newer than its
        # last successful build
        self.delivered_at = time.time() - 3600
        self._cfg(deliveries=[{"name": "App", "repo": str(self.repo), "cmd": ["true"],
                               "build_dir": str(self.builds / "app")}])
        self.set_meta("delivery:App", json.dumps({"last": {"ok": False, "ts": time.time()},
                                                  "last_ok": self.delivered_at}))
        self.app_dir = self.fill(self.builds / "app" / "dd" / "cache", old).parent.parent
        self.superseded = self.fill(self.builds / "176-new-chat" / "Divan.app", old).parent
        self.manual_log = self.fill(self.builds / "divan-manual.log", old)
        self.fresh = self.fill(self.builds / "fresh" / "x", time.time())
        self.marker = self.fill(self.builds / ".metadata_never_index", old)

        # simulators: the live ticket's, the finished ticket's, the forgotten folder's, and
        # somebody's own (no tag); all shut down
        self.sims = {
            "live": f"App iPhone {supervisor.owner_tag(self.live_wt)}",
            "done": f"App iPhone {supervisor.owner_tag(self.done_wt)}",
            "forgotten": f"App iPhone {supervisor.owner_tag(self.forgotten)}",
            "mine": "iPhone 16 Pro",
        }
        self.devices.write_text(json.dumps({"devices": {"iOS-18-2": [
            {"name": n, "udid": f"U-{k}", "state": "Shutdown", "dataPathSize": 2_000_000_000}
            for k, n in self.sims.items()]}}))
        # the hourly sweep has just run: the cleanup must not wait for its turn
        self.set_meta("sim_sweep_at", str(time.time()))

    @staticmethod
    def fill(path: Path, mtime: float, size: int = 1_000_000) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(os.urandom(size))
        for p in [path, *path.parents][:3]:
            os.utime(p, (mtime, mtime))
        return path

    def sim_names(self) -> set[str]:
        return {d["name"] for ds in json.loads(self.devices.read_text())["devices"].values() for d in ds}

    def test_nothing_is_deleted_before_half_an_hour(self):
        self.gate(3, 0)
        self.gate(3, 29 * MIN)
        self.assertTrue(self.forgotten.exists())
        self.assertTrue(self.superseded.exists())
        self.assertEqual(len(self.sim_names()), 4)
        self.assertFalse(any(m.startswith("disk cleanup") for m in self.disk_events()))

    def test_half_an_hour_in_the_queue_frees_what_it_owns_once(self):
        self.gate(3, 0)
        self.gate(3, 30 * MIN)

        # gone: superseded builds, worktree folders git forgot, their simulators
        self.assertFalse(self.superseded.exists())
        self.assertFalse(self.manual_log.exists())
        self.assertFalse(self.done_wt.exists())
        self.assertFalse(self.forgotten.exists())
        self.assertNotIn(self.sims["done"], self.sim_names())
        self.assertNotIn(self.sims["forgotten"], self.sim_names())

        # kept: the live ticket's worktree, build and simulator; a worktree git knows; the
        # delivery's own folder; anything newer than the last delivery; somebody's simulator
        self.assertTrue((self.live_wt / "README.md").exists())
        self.assertTrue(self.live_build.exists())
        self.assertIn(self.sims["live"], self.sim_names())
        self.assertTrue(self.known.exists())
        self.assertTrue(self.unknown.exists())
        self.assertTrue((self.app_dir / "dd" / "cache").exists())
        self.assertTrue(self.fresh.exists())
        self.assertTrue(self.marker.exists())
        self.assertIn(self.sims["mine"], self.sim_names())
        # nothing outside the state dir: the symlinked target is whole
        self.assertTrue((self.outside / "python").exists())
        self.assertEqual(_git(self.repo, "rev-parse", "--abbrev-ref", "HEAD").strip(), "main")

        events = self.disk_events()
        for name in ("176-new-chat", "divan-manual.log", f"{self.done}-{self.slug(self.done)}", "forgotten"):
            self.assertTrue(any(re.search(rf"disk cleanup: .* {re.escape(name)} deleted, \d+\.\d GB freed", m)
                                for m in events), (name, events))
        sims = [m for m in self.disk_events_all("simulator") if m.startswith("sweep deleted")]
        self.assertEqual(len(sims), 1, sims)
        self.assertIn("sweep deleted 2 simulator(s), 4.0 GB freed", sims[0])
        self.assertTrue(any(m.startswith("disk cleanup freed") for m in events))

        # once per episode: a new leftover later in the same episode is not touched
        later = self.fill(self.builds / "old-again" / "x", time.time() - 86400)
        self.gate(3, 60 * MIN)
        self.gate(3, 90 * MIN)
        self.assertTrue(later.exists())
        self.assertEqual(sum(m.startswith("disk cleanup freed") for m in self.disk_events()), 1)

    def test_no_successful_delivery_means_no_build_is_superseded(self):
        self.set_meta("delivery:App", json.dumps({"last": {"ok": False, "ts": time.time()}}))
        self.gate(3, 0)
        self.gate(3, 30 * MIN)
        self.assertTrue(self.superseded.exists())
        self.assertTrue(self.manual_log.exists())
        self.assertFalse(self.forgotten.exists(), "the other cleanups still ran")

    def test_a_path_outside_the_state_dir_is_refused(self):
        victim = self.fill(self.tmp / "elsewhere" / "f", time.time())
        with mock.patch.object(config, "STATE_DIR", self.state):
            with db.tx() as conn:
                self.assertEqual(supervisor._remove_owned(conn, victim.parent, "test"), 0)
                self.assertEqual(supervisor._remove_owned(conn, self.state, "test"), 0)
        self.assertTrue(victim.exists())

    def disk_events_all(self, kind: str) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute("SELECT msg FROM events WHERE kind=? ORDER BY id", (kind,))]
        conn.close()
        return rows


class TwoHourMessageTest(EpisodeCase):
    def setUp(self):
        super().setUp()
        home = self.tmp / "home"
        self.devices_dir = home / "CoreSimulator" / "Devices"
        (self.devices_dir / "A").mkdir(parents=True)
        (self.devices_dir / "A" / "data").write_bytes(b"\0" * 3_000_000)
        self.caches = home / "Caches"
        self.caches.mkdir()
        (self.caches / "c").write_bytes(b"\0" * 1_000_000)
        self.docker = home / "Docker.raw"
        self.docker.write_bytes(b"\0" * 2_000_000)
        (self.state / "builds").mkdir(parents=True)
        (self.state / "builds" / "b").write_bytes(b"\0" * 500_000)
        self._cfg(disk_report=[
            {"label": "CoreSimulator devices", "path": str(self.devices_dir), "hint": "delete unused simulators"},
            {"label": "builds/", "path": "{state}/builds", "hint": "old builds"},
            {"label": "wt/", "path": "{state}/wt", "hint": "ustabasi clean N"},
            {"label": "Docker.raw", "path": str(self.docker), "hint": "docker system prune"},
            {"label": "Caches", "path": str(self.caches), "hint": "app caches"},
            {"label": "missing", "path": str(home / "nope"), "hint": "-"},
        ])

    def test_one_message_two_hours_in_naming_the_biggest_users(self):
        self.gate(3, 0)
        self.gate(3, 60 * MIN)
        self.gate(3, 119 * MIN)
        self.assertEqual(self.pushes(), [])
        self.gate(3, 120 * MIN)
        self.gate(3, 150 * MIN)
        self.gate(3, 300 * MIN)
        sent = self.pushes()
        self.assertEqual(len(sent), 1, sent)
        text = sent[0]
        self.assertIn("Disk full for 2 h", text)
        self.assertIn("3.0 GB free", text)
        for label in ("CoreSimulator devices", "builds/", "wt/", "Docker.raw", "Caches"):
            self.assertRegex(text, rf"• {re.escape(label)}: \d+\.\d GB — ", label)
        self.assertNotIn("missing", text)
        self.assertIn("delete unused simulators", text)
        self.assertIn("docker system prune", text)
        lines = [l for l in text.splitlines() if l.startswith("• ")]
        self.assertTrue(lines[0].startswith("• CoreSimulator devices"), lines)
        self.assertTrue(lines[1].startswith("• Docker.raw"), lines)
        self.assertIn("I deleted my own leftovers", text, "the cleanup ran first and is mentioned")
        self.assertTrue(self.docker.exists(), "Docker.raw is only measured")

    def test_no_message_when_the_gate_is_open_at_two_hours_but_one_once_it_closes_again(self):
        self.gate(3, 0)
        self.gate(5.5, 120 * MIN)           # open, still the same episode
        self.assertEqual(self.pushes(), [])
        self.gate(3, 130 * MIN)
        self.assertEqual(len(self.pushes()), 1)

    def test_an_episode_that_ends_before_two_hours_sends_nothing(self):
        self.gate(3, 0)
        self.gate(7, 10 * MIN)
        self.gate(7, 41 * MIN)
        self.gate(7, 200 * MIN)
        self.assertEqual(self.pushes(), [])


class DefaultsTest(unittest.TestCase):
    def test_the_report_names_at_least_the_places_the_ticket_lists(self):
        paths = " ".join(i["path"] for i in config.DEFAULTS["disk_report"])
        for p in ("CoreSimulator/Devices", "{state}/builds", "{state}/wt", "Docker.raw", "~/Library/Caches"):
            self.assertIn(p, paths)
        self.assertTrue(all(i.get("hint") for i in config.DEFAULTS["disk_report"]))

    def test_min_free_gb_stays_five_and_the_divan_delivery_keeps_its_build_dir(self):
        self.assertEqual(config.DEFAULTS["min_free_gb"], 5)
        from isolate import example_config
        self.assertTrue(example_config()["deliveries"][0]["build_dir"].endswith("builds/divan"))
        self.assertIn("builds/divan", (config.REPO_DIR / "bin" / "deliver-divan.sh").read_text())


if __name__ == "__main__":
    unittest.main()


class DockerCleanupTest(EpisodeCase):
    """With disk_docker_prune, the 30-minute cleanup prunes Docker's build cache and removes
    only the images under a disk_docker_pushed prefix; without it Docker is never called
    (The owner, 9 Nov 2026). `docker` is a fake that logs its arguments."""

    def setUp(self):
        super().setUp()
        bin_dir = self.tmp / "dockerbin"
        bin_dir.mkdir()
        self.dlog = self.tmp / "docker.log"
        fake = bin_dir / "docker"
        fake.write_text(f"""#!/bin/sh
echo "$*" >> {self.dlog}
case "$1" in
  images) printf 'reg.example/app/web:abc\\natlas/platform:dev\\nreg.example/app/api:def\\n' ;;
  rmi) shift; for r in "$@"; do echo "Untagged: $r"; done ;;
esac
""")
        fake.chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
        p.start()
        self.addCleanup(p.stop)

    def calls(self) -> list[str]:
        return self.dlog.read_text().splitlines() if self.dlog.exists() else []

    def test_prunes_the_build_cache_and_only_pushed_images(self):
        self._cfg(disk_report=[], deliveries=[], disk_docker_prune=True, disk_docker_pushed=["reg.example/"])
        self.gate(3, 0)
        self.gate(3, 30 * MIN)
        calls = self.calls()
        self.assertIn("builder prune -a -f", calls)
        self.assertIn("rmi reg.example/app/web:abc reg.example/app/api:def", calls)
        self.assertIn("image prune -f", calls)
        self.assertTrue(any("2 pushed image(s) removed" in m for m in self.disk_events()))

    def test_off_means_docker_is_never_called(self):
        self.gate(3, 0)
        self.gate(3, 30 * MIN)
        self.assertEqual(self.calls(), [])
