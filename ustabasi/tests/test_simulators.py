"""A ticket's own iOS simulators go with its worktree; nobody else's ever do.

On 14 Oct 2026 the disk gate held the queue from 03:07 to 14:56: every iOS ticket had made
a simulator of its own (1.5-2.5 GB) and nothing removed one, so CoreSimulator/Devices grew
from 6 to 17 GB in a day (#268). A ticket's simulator is named "<base name> <owner tag>",
the tag being `pwd | shasum | cut -c1-8` in its worktree; removing the worktree deletes
those, and an hourly sweep deletes shut-down ones whose worktree is gone.

Simulators are the fake `xcrun` in tests/fakebin: a JSON file, never a real device.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import fcntl
import json
import os
import plistlib
import sqlite3
import subprocess
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_autoclean import ENDED, AutoCleanCase

from ustabasi import prompts, supervisor


class SimCase(AutoCleanCase):
    def setUp(self):
        super().setUp()
        self.devices = self.tmp / "devices.json"
        self.xlog = self.tmp / "xcrun.log"
        self.env = {**self.env, "FAKE_XCRUN_DEVICES": str(self.devices), "FAKE_XCRUN_LOG": str(self.xlog)}
        self.sims([])

    def sims(self, devices: list[tuple[str, str]] | None = None) -> list[dict]:
        """Write the machine's simulators as (name, state) pairs, or read them back."""
        if devices is not None:
            self.devices.write_text(json.dumps({"devices": {
                "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [
                    {"name": name, "udid": f"UDID-{i}", "state": state, "isAvailable": True,
                     "dataPathSize": 2_000_000_000}
                    for i, (name, state) in enumerate(devices)]}}))
        return json.loads(self.devices.read_text())["devices"]["com.apple.CoreSimulator.SimRuntime.iOS-18-2"]

    def names(self) -> set[str]:
        return {d["name"] for d in self.sims()}

    def calls(self) -> list[list[str]]:
        if not self.xlog.exists():
            return []
        return [json.loads(l) for l in self.xlog.read_text().splitlines()]

    def set_meta(self, key: str, value) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, str(value)))
        conn.commit()
        conn.close()

    def sweep_done_recently(self) -> None:
        """Hold the hourly sweep off, so a case about the worktree cleanup sees only that."""
        self.set_meta("sim_sweep_at", time.time())

    def sweep_due(self) -> None:
        self.set_meta("sim_sweep_at", time.time() - supervisor.SIM_SWEEP_SECONDS - 1)

    def supervisor_log(self) -> str:
        p = self.state / "supervisor.log"
        return p.read_text() if p.exists() else ""

    def tag(self, wt: Path) -> str:
        """The tag exactly as the repo's script makes it: `pwd | shasum | cut -c1-8`, run in it."""
        env = {k: v for k, v in os.environ.items() if k != "PWD"}
        out = subprocess.run(["sh", "-c", "pwd | shasum | cut -c1-8"], cwd=wt, env=env,
                             capture_output=True, text=True).stdout.strip()
        self.assertRegex(out, r"^[0-9a-f]{8}$")
        return out

    def hung_ticket(self) -> tuple[int, Path, dict]:
        self._cfg(stale_minutes=60)
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        tid = self.ticket()
        wt = self.started(tid, env=env)
        return tid, wt, env


class OwnerTagTest(unittest.TestCase):
    def test_the_tag_is_what_pwd_shasum_gives(self):
        out = subprocess.run(["sh", "-c", "printf '%s\\n' /a/b/c | shasum | cut -c1-8"],
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(supervisor.owner_tag("/a/b/c"), out)

    def test_only_an_eight_hex_char_last_word_is_a_tag(self):
        for name, tag in [("Spreekuur iPhone 3fa2b1c9", "3fa2b1c9"), ("iPhone 16", None),
                          ("iPhone 16 Pro Max", None), ("Spreekuur iPhone 3FA2B1C9", None),
                          ("Spreekuur iPhone 3fa2b1c", None), ("Spreekuur iPhone 3fa2b1c9x", None),
                          ("x3fa2b1c9", None)]:
            m = supervisor.SIM_TAG_RE.search(name)
            self.assertEqual(m.group(1) if m else None, tag, name)


class WorktreeRemovalTest(SimCase):
    def test_a_merge_deletes_the_tickets_simulators_and_shuts_a_booted_one_first(self):
        tid = self.ticket()
        wt = self.started(tid)
        self.sweep_done_recently()
        tag = self.tag(wt)
        self.assertIn(tag, supervisor.owner_tags(wt))
        self.sims([(f"Spreekuur iPhone {tag}", "Booted"), (f"Spreekuur iPad {tag}", "Shutdown"),
                   ("iPhone 16", "Shutdown"), ("Spreekuur iPhone 0badc0de", "Shutdown")])
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        self.assertFalse(wt.exists())
        self.assertEqual(self.names(), {"iPhone 16", "Spreekuur iPhone 0badc0de"},
                         "only the simulators carrying this worktree's tag go")
        calls = self.calls()
        self.assertLess(calls.index(["simctl", "shutdown", "UDID-0"]), calls.index(["simctl", "delete", "UDID-0"]))
        self.assertNotIn(["simctl", "shutdown", "UDID-1"], calls, "a shut-down one is not shut down again")
        show = self.events(tid)
        self.assertIn(f"simulator 'Spreekuur iPhone {tag}' (UDID-0) deleted, 2.0 GB freed", show)
        self.assertIn(f"simulator 'Spreekuur iPad {tag}' (UDID-1) deleted", show)

    def test_a_cancel_deletes_them_once_the_run_is_stopped(self):
        tid, wt, env = self.hung_ticket()
        self.sweep_done_recently()
        tag = self.tag(wt)
        self.sims([(f"Spreekuur iPhone {tag}", "Booted"), ("iPhone 16", "Booted")])
        self.cli("tick", env=env)
        self.assertIn("[running", self.status(tid))
        self.assertEqual(len(self.sims()), 2, "a running ticket's simulator was touched")
        self.cli("cancel", str(tid))
        self.cli("tick", env=env)
        self.assertFalse(wt.exists())
        self.assertEqual(self.names(), {"iPhone 16"})

    def test_clean_n_deletes_them(self):
        tid, wt, branch = self.blocked_unmerged()
        self.sweep_done_recently()
        tag = self.tag(wt)
        self.sims([(f"Spreekuur iPhone {tag}", "Shutdown"), ("Mine 1234abcd", "Shutdown")])
        self.cli("clean", str(tid), env=self.env)
        self.assertFalse(wt.exists())
        self.assertEqual(self.names(), {"Mine 1234abcd"})
        self.assertIn("deleted, 2.0 GB freed", self.events(tid))

    def test_clean_n_on_a_running_ticket_is_refused_and_keeps_its_simulator(self):
        tid, wt, env = self.hung_ticket()
        self.sweep_done_recently()
        tag = self.tag(wt)
        self.sims([(f"Spreekuur iPhone {tag}", "Booted")])
        try:
            self.assertNotIn("worktree removed", self.cli("clean", str(tid), env=env, check=False))
            self.assertTrue(wt.exists(), "a running ticket's worktree was removed")
            self.assertEqual(len(self.sims()), 1)
            self.assertNotIn(["simctl", "shutdown", "UDID-0"], self.calls())
            # nor does the sweep take it while the run lives
            self.sweep_due()
            self.cli("tick", env=env)
            self.assertIn("[running", self.status(tid))
            self.assertEqual(len(self.sims()), 1)
        finally:
            self.cli("cancel", str(tid))


class SweepTest(SimCase):
    def test_the_sweep_deletes_only_shut_down_orphans_with_a_tag(self):
        self.ticket()                  # a fresh ticket: no worktree yet
        self.pause_queue()
        self.cli("tick")               # makes the db; the first sweep runs on nothing
        wt_dir = self.state / "wt"
        kept = wt_dir / "999-still-here"
        kept.mkdir(parents=True)
        gone = supervisor.owner_tag(wt_dir / "998-long-gone")
        main = supervisor.owner_tag(self.repo)
        self.sims([(f"Spreekuur iPhone {gone}", "Shutdown"),      # 0: orphan, deleted
                   (f"Spreekuur iPad {gone}", "Booted"),          # 1: orphan but booted, kept
                   (f"Spreekuur iPhone {self.tag(kept)}", "Shutdown"),  # 2: its worktree exists
                   ("iPhone 16", "Shutdown"),                     # 3: no tag
                   ("iPhone 16 Pro", "Shutdown"),                 # 4: no tag
                   ("Spreekuur iPhone NOTAHEX1", "Shutdown"),     # 5: not hex
                   (f"Spreekuur iPhone {main}", "Shutdown")])     # 6: the main checkout's own
        self.sweep_due()
        self.cli("tick")
        left = self.names()
        self.assertNotIn(f"Spreekuur iPhone {gone}", left)
        self.assertEqual(len(left), 6, left)
        self.assertEqual([c for c in self.calls() if c[1] in ("delete", "shutdown")],
                         [["simctl", "delete", "UDID-0"]])
        log = self.supervisor_log()
        self.assertIn(f"sweep: simulator 'Spreekuur iPhone {gone}' (UDID-0) deleted, 2.0 GB freed", log)
        self.assertIn(f"sweep deleted 1 simulator(s), 2.0 GB freed: Spreekuur iPhone {gone}", log)

    def test_at_most_once_an_hour(self):
        self.ticket()
        self.pause_queue()
        self.cli("tick")
        # the full listing is the sweep's; `list devices booted` is the one-simulator check's, every tick
        lists = lambda: sum(1 for c in self.calls() if c[:2] == ["simctl", "list"] and "booted" not in c)  # noqa: E731
        self.assertEqual(lists(), 1, "the first pass sweeps")
        orphan = supervisor.owner_tag(self.state / "wt" / "5-gone")
        self.sims([(f"Old {orphan}", "Shutdown")])
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(lists(), 1, "the sweep ran again within the hour")
        self.assertEqual(len(self.sims()), 1)
        self.sweep_due()
        self.cli("tick")
        self.assertEqual(lists(), 2)
        self.assertEqual(self.sims(), [])

    def test_a_live_tickets_simulator_is_kept_even_without_its_worktree(self):
        """Queued for its check, worktree off the row and folder gone: still its simulator."""
        tid = self.ticket()
        self.pause_queue()
        row = self.ticket_row(tid)
        tag = supervisor.owner_tag(self.state / "wt" / f"{tid}-{row['slug']}")
        self.sims([(f"Spreekuur iPhone {tag}", "Shutdown")])
        self.set_row(tid, status="queued", stage="check", worktree=None)
        self.sweep_due()
        self.cli("tick")
        self.assertEqual(len(self.sims()), 1, "a ticket in check lost its simulator")
        self.set_row(tid, status="running", stage="worker")
        self.sweep_due()
        self.cli("tick")
        self.assertEqual(len(self.sims()), 1, "a running ticket lost its simulator")
        self.set_row(tid, status="done", stage="worker", pid=None)
        self.sweep_due()
        self.cli("tick")
        self.assertEqual(self.sims(), [], "a finished ticket's leftover was not swept")


class NoXcrunTest(SimCase):
    def _count(self, needle: str) -> int:
        return self.supervisor_log().count(needle)

    def test_no_xcrun_is_logged_once_and_the_cleanup_goes_on(self):
        self._cfg(xcrun_bin=str(self.tmp / "no-such-xcrun"))
        tid = self.ticket()
        wt = self.started(tid)
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        self.assertFalse(wt.exists(), "a missing xcrun held the worktree cleanup")
        for _ in range(2):
            self.sweep_due()
            self.cli("tick")
        self.assertEqual(self._count("simulators not cleaned:"), 1, self.supervisor_log())
        self.assertIn("no-such-xcrun not found", self.supervisor_log())

    def test_a_failing_xcrun_is_logged_once_and_never_blocks(self):
        env = {**self.env, "FAKE_XCRUN_FAIL": "1"}
        self.sims([("Spreekuur iPhone 0badc0de", "Shutdown")])
        tid = self.ticket()
        wt = self.started(tid, env=env)
        self.assertIn("[done", self.run_until(tid, ENDED, env=env), self.events(tid))
        self.assertFalse(wt.exists())
        for _ in range(2):
            self.sweep_due()
            self.cli("tick", env=env)
        self.assertEqual(self._count("simulators not cleaned:"), 1, self.supervisor_log())
        self.assertIn("exit 1", self.supervisor_log())
        self.assertEqual(len(self.sims()), 1)

        # it works again: the next failure is a new episode and is said once more
        self.sweep_due()
        self.cli("tick")
        self.sweep_due()
        self.cli("tick", env=env)
        self.assertEqual(self._count("simulators not cleaned:"), 2)


class RuleTenTest(unittest.TestCase):
    def test_workers_are_told_to_tag_their_simulators(self):
        rules = prompts._build_rules(None)
        ten = rules.split("\n")[0]
        self.assertTrue(ten.startswith("10. "))
        self.assertIn("pwd | shasum | cut -c1-8", ten)
        self.assertIn("simulator", ten)
        self.assertIn("owner tag", ten)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- Xcode DerivedData (#374)

DD_HASH = "abcdefghijklmnopqrstuvwxyzab"  # 28 lowercase letters, as Xcode's


class DerivedDataCase(SimCase):
    def setUp(self):
        super().setUp()
        self.dd = self.tmp / "DerivedData"
        self.dd.mkdir()
        self._cfg(derived_data_dir=str(self.dd))

    def folder(self, name: str, workspace: str | None, age_min: int = 120) -> Path:
        d = self.dd / f"{name}-{DD_HASH}"
        d.mkdir()
        (d / "Build.bin").write_bytes(b"x" * 4096)
        if workspace is not None:
            with open(d / "info.plist", "wb") as f:
                plistlib.dump({"WorkspacePath": workspace}, f)
        old = time.time() - age_min * 60
        os.utime(d, (old, old))
        return d

    def shared(self) -> tuple[Path, Path, Path]:
        """What a sweep must never touch: the shared caches and a live workspace's folder."""
        cache = self.dd / "ModuleCache.noindex"
        stats = self.dd / "SDKStatCaches.noindex"
        for p in (cache, stats):
            p.mkdir()
            (p / "f").write_text("x")
        live = self.tmp / "atlas"
        live.mkdir()
        (live / "Atlas.xcworkspace").mkdir()
        return cache, stats, self.folder("Atlas", str(live / "Atlas.xcworkspace"))

    def hold_build_lock(self):
        p = self.state / "build.lock"  # where the queue's own processes look
        p.parent.mkdir(parents=True, exist_ok=True)
        f = open(p, "a+")
        fcntl.flock(f, fcntl.LOCK_EX)
        self.addCleanup(f.close)


class DerivedDataRemovalTest(DerivedDataCase):
    def test_a_merge_deletes_folders_built_from_the_worktree_and_names_them(self):
        tid = self.ticket()
        wt = self.started(tid)
        self.sweep_done_recently()
        cache, stats, live = self.shared()
        mine = self.folder("Wordgame", str(wt / "ios" / "Wordgame.xcworkspace"), age_min=1)
        sibling = self.folder("Other", str(wt) + "-2/x.xcworkspace")  # same prefix, not inside
        self.assertIn("[done", self.run_until(tid, ENDED), self.events(tid))
        self.assertFalse(wt.exists())
        self.assertFalse(mine.exists(), "no age limit when the worktree itself was removed")
        for p in (cache, stats, live, sibling):
            self.assertTrue(p.exists(), p)
        self.assertRegex(self.events(tid), rf"DerivedData {mine.name} deleted .*, \d+\.\d GB freed")

    def test_clean_n_deletes_them(self):
        tid, wt, _branch = self.blocked_unmerged()
        self.sweep_done_recently()
        mine = self.folder("Wordgame", str(wt / "ios" / "Wordgame.xcworkspace"))
        cache, _stats, live = self.shared()
        self.cli("clean", str(tid))
        self.assertFalse(wt.exists())
        self.assertFalse(mine.exists())
        self.assertTrue(cache.exists() and live.exists())
        self.assertIn(f"DerivedData {mine.name} deleted", self.events(tid))

    def test_a_build_holding_the_lock_keeps_them(self):
        tid, wt, _branch = self.blocked_unmerged()
        self.sweep_done_recently()
        mine = self.folder("Wordgame", str(wt / "Wordgame.xcworkspace"))
        self.hold_build_lock()
        self.cli("clean", str(tid))
        self.assertTrue(mine.exists())


class DerivedDataSweepTest(DerivedDataCase):
    def sweep(self) -> None:
        """The hourly turn, as a tick runs it."""
        self.cli("tick")  # makes the state db
        self.sweep_due()
        self.cli("tick")

    def test_deletes_old_orphans_only(self):
        cache, stats, live = self.shared()
        gone = self.folder("Wordgame", str(self.tmp / "removed" / "H.xcworkspace"))
        fresh = self.folder("Fresh", str(self.tmp / "removed2" / "F.xcworkspace"), age_min=5)
        noplist = self.folder("NoPlist", None)
        self.sweep()
        self.assertFalse(gone.exists())
        for p in (cache, stats, live, fresh, noplist):
            self.assertTrue(p.exists(), p)
        self.assertIn(f"DerivedData {gone.name} deleted", self.supervisor_log())

    def test_a_build_holding_the_lock_keeps_them(self):
        self.cli("tick")  # makes the state db; its first sweep has nothing to delete yet
        gone = self.folder("Wordgame", str(self.tmp / "removed" / "H.xcworkspace"))
        self.hold_build_lock()
        self.sweep_due()
        self.cli("tick")
        self.assertTrue(gone.exists())
