"""At most one iOS simulator booted on this Mac at a time (#327).

On 17 Oct 2026 two Wordgame tickets (#318, #319) each had a simulator booted at once while
disk and load were already tight. Tickets now take turns through `ustabasi sim -- <cmd>`,
which shuts down what its session booted before the next one gets in, and each tick shuts
down any second simulator it finds booted — but never one the owner booted by hand while no
ticket holds the simulator.

Simulators are the fake `xcrun` in tests/fakebin: a JSON file, never a real device.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_simulators import SimCase

from unittest import mock

from ustabasi import config, db, prompts, supervisor

ROOT = Path(__file__).resolve().parent.parent
FAKE_XCRUN = ROOT / "tests" / "fakebin" / "xcrun"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-18-2"


def write_sims(path: Path, devices: list[tuple[str, str, str | None]]) -> None:
    """(name, state, lastBootedAt) triples, as UDID-0, UDID-1, ..."""
    path.write_text(json.dumps({"devices": {RUNTIME: [
        {"name": name, "udid": f"UDID-{i}", "state": state, "isAvailable": True,
         "dataPathSize": 2_000_000_000, **({"lastBootedAt": at} if at else {})}
        for i, (name, state, at) in enumerate(devices)]}}))


def read_sims(path: Path) -> dict[str, str]:
    return {d["name"]: d["state"] for d in json.loads(path.read_text())["devices"][RUNTIME]}


def tag_of(d: Path) -> str:
    return supervisor.owner_tag(d.resolve())


class RuleTenTest(unittest.TestCase):
    def test_rule_ten_allows_one_simulator_through_the_lock(self):
        ten = prompts._build_rules(None).split("\n")[0]
        self.assertTrue(ten.startswith("10. "))
        self.assertIn("At most one simulator is booted on this Mac at any moment, machine-wide, never two.", ten)
        self.assertIn(f"`{ROOT / 'bin' / 'ustabasi'} sim -- <cmd>`", ten)
        self.assertIn("shuts it down when done", ten)
        # the build lock sentence is still there, unchanged
        self.assertIn(f"`{ROOT / 'bin' / 'ustabasi'} build-lock -- <the build command>`", ten)


class NoRealXcrunTest(unittest.TestCase):
    def test_xcrun_on_the_path_is_the_fake(self):
        import shutil
        self.assertEqual(Path(shutil.which("xcrun")).resolve(), FAKE_XCRUN.resolve())

    def test_the_live_state_dir_is_never_the_tests(self):
        live = Path.home() / "projects" / ".ustabasi"
        self.assertNotEqual(config.STATE_DIR.resolve(), live.resolve())
        self.assertIn("ustabasi-state-", str(config.STATE_DIR))
        self.assertNotEqual(config.CONFIG_FILE, config.REPO_DIR / "config.json")


class SimLockTest(unittest.TestCase):
    """Two tickets asking for the simulator at once, each from its own worktree."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-sim-"))
        self.devices = self.tmp / "devices.json"
        self.xlog = self.tmp / "xcrun.log"
        cfg = self.tmp / "config.json"
        cfg.write_text(json.dumps({"xcrun_bin": str(FAKE_XCRUN), "notify_cmd": [], "divan_push_cmd": []}))
        self.env = {**os.environ, "USTABASI_STATE_DIR": str(self.tmp / "state"), "USTABASI_CONFIG": str(cfg),
                    "PYTHONPATH": str(ROOT), "FAKE_XCRUN_DEVICES": str(self.devices),
                    "FAKE_XCRUN_LOG": str(self.xlog)}
        self.env.pop("FAKE_XCRUN_FAIL", None)
        self.wt = {}
        for n in ("a", "b"):
            d = self.tmp / f"wt-{n}"
            d.mkdir()
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            self.wt[n] = d
        self.procs: list[subprocess.Popen] = []

    def tearDown(self):
        # every holder runs in a session of its own: kill the whole group, so the command
        # under the lock never outlives the case waiting for a release file that is gone
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, name: str, udid: str, release: Path) -> subprocess.Popen:
        """A ticket's simulator session: boot its simulator, note how many are booted, wait for
        `release`, and exit leaving it booted — the lock is what shuts it down."""
        log = str(self.tmp / "log")
        script = (
            "import json, os, subprocess, sys, time\n"
            f"subprocess.run([{str(FAKE_XCRUN)!r}, 'simctl', 'boot', {udid!r}], check=True)\n"
            f"out = subprocess.run([{str(FAKE_XCRUN)!r}, 'simctl', 'list', 'devices', 'booted', '--json'],"
            " capture_output=True, text=True).stdout\n"
            "n = sum(len(v) for v in json.loads(out)['devices'].values())\n"
            f"open({log!r}, 'a').write('booted {name} %d\\n' % n)\n"
            f"while not os.path.exists({str(release)!r}): time.sleep(0.05)\n"
            f"open({log!r}, 'a').write('end {name} 0\\n')\n")
        p = subprocess.Popen([str(ROOT / "bin" / "ustabasi"), "sim", "--", sys.executable, "-c", script],
                             cwd=self.wt[name], env=self.env, stdout=subprocess.DEVNULL,
                             stderr=open(self.tmp / f"err-{name}", "w"), start_new_session=True)
        self.procs.append(p)
        return p

    def logged(self) -> list[str]:
        p = self.tmp / "log"
        return p.read_text().splitlines() if p.exists() else []

    def calls(self) -> list[list[str]]:
        return [json.loads(l) for l in self.xlog.read_text().splitlines()] if self.xlog.exists() else []

    def wait_for(self, cond, what: str, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cond():
                return
            time.sleep(0.05)
        self.fail(what)

    def test_the_second_waits_and_the_firsts_simulator_is_shut_down_before_it_boots(self):
        a_name, b_name = f"Wordgame iPhone {tag_of(self.wt['a'])}", f"Wordgame iPhone {tag_of(self.wt['b'])}"
        write_sims(self.devices, [(a_name, "Shutdown", None), (b_name, "Shutdown", None),
                                  ("iPhone 16", "Shutdown", None)])
        ra, rb = self.tmp / "release-a", self.tmp / "release-b"
        a = self.start("a", "UDID-0", ra)
        self.wait_for(lambda: "booted a 1" in self.logged(), "the first never booted its simulator")
        b = self.start("b", "UDID-1", rb)
        self.wait_for(lambda: "another ticket holds the simulator" in (self.tmp / "err-b").read_text(),
                      "the second never reported waiting for the simulator")
        time.sleep(1.0)
        self.assertNotIn(["simctl", "boot", "UDID-1"], self.calls(), "the second booted while the first held it")
        self.assertEqual(read_sims(self.devices)[a_name], "Booted")
        ra.write_text("go")
        self.assertEqual(a.wait(timeout=60), 0)
        self.wait_for(lambda: any(l.startswith("booted b") for l in self.logged()), "the second never booted")
        self.assertIn("booted b 1", self.logged(), "two simulators were booted at once")
        calls = self.calls()
        self.assertLess(calls.index(["simctl", "shutdown", "UDID-0"]), calls.index(["simctl", "boot", "UDID-1"]))
        self.assertIn("got the simulator after", (self.tmp / "err-b").read_text())
        rb.write_text("go")
        self.assertEqual(b.wait(timeout=60), 0)
        self.assertEqual(read_sims(self.devices), {a_name: "Shutdown", b_name: "Shutdown", "iPhone 16": "Shutdown"},
                         "shut down, never deleted")
        self.assertFalse([c for c in calls if c[1] == "delete"])

    def test_an_untagged_simulator_booted_in_the_session_is_shut_down_and_one_from_before_is_not(self):
        write_sims(self.devices, [("iPhone 16", "Shutdown", None), ("The owner's iPad", "Booted", "2026-10-17T08:00:00Z")])
        r = self.tmp / "release-a"
        r.write_text("go")
        a = self.start("a", "UDID-0", r)
        self.assertEqual(a.wait(timeout=60), 0)
        self.assertEqual(read_sims(self.devices), {"iPhone 16": "Shutdown", "The owner's iPad": "Booted"})

    def test_the_exit_code_is_the_commands_and_no_wait_does_not_wait(self):
        write_sims(self.devices, [])
        r = subprocess.run([str(ROOT / "bin" / "ustabasi"), "sim", "--", "sh", "-c", "exit 7"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 7)
        hold = self.tmp / "release-a"
        write_sims(self.devices, [("X", "Shutdown", None)])
        self.start("a", "UDID-0", hold)
        self.wait_for(lambda: "booted a 1" in self.logged(), "the holder never started")
        r = subprocess.run([str(ROOT / "bin" / "ustabasi"), "sim", "--no-wait", "--", "sh", "-c", "exit 0"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 75, r.stderr)
        hold.write_text("go")
        self.assertEqual(self.procs[-1].wait(timeout=60), 0)


class GuardCase(SimCase):
    def setUp(self):
        super().setUp()
        self.ticket()
        self.pause_queue()
        self.cli("tick")                       # makes the db; the hourly sweep is done
        self.xlog.unlink(missing_ok=True)

    def booted_sims(self, devices: list[tuple[str, str, str | None]]) -> None:
        write_sims(self.devices, devices)
        self.guard_due()

    def guard_due(self) -> None:
        """The check runs at most once a minute: make the next tick's pass due."""
        self.set_meta("sim_one_at", time.time() - supervisor.SIM_ONE_SECONDS - 1)

    def state_of(self) -> dict[str, str]:
        return read_sims(self.devices)

    def shutdowns(self) -> list[str]:
        return [c[2] for c in self.calls() if c[:2] == ["simctl", "shutdown"]]

    def global_events(self) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = conn.execute("SELECT msg FROM events WHERE kind='simulator'").fetchall()
        conn.close()
        return [r[0] for r in rows]


class TickGuardTest(GuardCase):
    def test_at_most_once_a_minute(self):
        lists = lambda: sum(1 for c in self.calls() if c[:3] == ["simctl", "list", "devices"] and "booted" in c)  # noqa: E731
        self.booted_sims([("A 1234abcd", "Booted", "2026-10-17T09:00:00Z"), ("B 5678abcd", "Booted", None)])
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(lists(), 1, "simctl was asked more than once within the minute")
        self.guard_due()
        self.cli("tick")
        self.assertEqual(lists(), 2)

    def test_the_real_xcrun_is_not_asked_without_two_launchd_sims(self):
        with mock.patch.object(config, "STATE_DIR", self.state), \
                mock.patch.object(supervisor, "list_simulators", return_value=[]) as ls:
            for running, asked in ((0, 0), (1, 0), (2, 1)):
                with mock.patch.object(supervisor, "_sims_running", return_value=running), db.tx() as conn:
                    db.meta_set(conn, "sim_one_at", None)
                    supervisor._one_simulator(conn, {"xcrun_bin": "xcrun"})
                self.assertEqual(ls.call_count, asked, f"{running} launchd_sim")
            # a configured xcrun (the fake one here) is always asked: pgrep cannot see its devices
            with mock.patch.object(supervisor, "_sims_running", return_value=0), db.tx() as conn:
                db.meta_set(conn, "sim_one_at", None)
                supervisor._one_simulator(conn, {"xcrun_bin": "/x/xcrun"})
            self.assertEqual(ls.call_count, 2)

    def test_sims_running_counts_launchd_sim(self):
        self.assertIsInstance(supervisor._sims_running(), int)

    def test_with_no_holder_all_but_the_most_recently_booted_go(self):
        old, new = supervisor.owner_tag(self.tmp / "wt" / "1-x"), supervisor.owner_tag(self.tmp / "wt" / "2-y")
        self.booted_sims([(f"Wordgame iPhone {old}", "Booted", "2026-10-17T09:00:00Z"),
                          (f"Wordgame iPhone {new}", "Booted", "2026-10-17T10:00:00Z"),
                          ("Spare 1234abcd", "Shutdown", None)])
        self.cli("tick")
        self.assertEqual(self.state_of(), {f"Wordgame iPhone {old}": "Shutdown",
                                           f"Wordgame iPhone {new}": "Booted", "Spare 1234abcd": "Shutdown"})
        self.assertEqual(self.shutdowns(), ["UDID-0"])
        self.assertFalse([c for c in self.calls() if c[1] == "delete"], "a simulator was deleted")
        msg = f"2 simulators booted, shut down 'Wordgame iPhone {old}' (UDID-0); kept 'Wordgame iPhone {new}'"
        self.assertIn(msg, self.supervisor_log())
        self.assertTrue(any(msg in m for m in self.global_events()), self.global_events())
        # one booted is the rule kept: the next tick does nothing
        self.guard_due()
        self.cli("tick")
        self.assertEqual(self.shutdowns(), ["UDID-0"])

    def test_hand_booted_simulators_are_counted_but_never_shut_down_without_a_holder(self):
        queue = supervisor.owner_tag(self.tmp / "wt" / "1-x")
        main = supervisor.owner_tag(self.repo)          # tagged by a run by hand in a main checkout
        self.booted_sims([("iPhone 16", "Booted", "2026-10-17T08:00:00Z"),
                          (f"Mine {main}", "Booted", "2026-10-17T08:30:00Z"),
                          (f"Wordgame iPhone {queue}", "Booted", "2026-10-17T09:00:00Z"),
                          ("iPhone 16 Pro", "Booted", "2026-10-17T10:00:00Z")])
        self.cli("tick")
        self.assertEqual(self.shutdowns(), ["UDID-2"], "only the queue's own simulator goes")
        self.assertEqual(self.state_of()["iPhone 16"], "Booted")
        self.assertEqual(self.state_of()[f"Mine {main}"], "Booted")
        self.assertIn(f"4 simulators booted, shut down 'Wordgame iPhone {queue}' (UDID-2); kept 'iPhone 16 Pro'",
                      self.supervisor_log())

    def test_only_hand_booted_ones_nothing_happens(self):
        self.booted_sims([("iPhone 16", "Booted", None), ("iPhone 16 Pro", "Booted", None)])
        self.cli("tick")
        self.assertEqual(self.shutdowns(), [])
        self.assertNotIn("simulators booted", self.supervisor_log())

    def test_with_a_holder_every_one_but_the_holders_goes(self):
        wt = self.tmp / "holder-wt"
        wt.mkdir()
        subprocess.run(["git", "init", "-q", str(wt)], check=True)
        mine = supervisor.owner_tag(wt.resolve())
        other = supervisor.owner_tag(self.tmp / "wt" / "2-y")
        self.booted_sims([(f"Wordgame iPhone {mine}", "Booted", "2026-10-17T09:00:00Z"),
                          (f"Wordgame iPhone {other}", "Booted", "2026-10-17T10:00:00Z"),
                          ("iPhone 16", "Booted", "2026-10-17T11:00:00Z")])
        release = self.tmp / "release"
        holder = subprocess.Popen(
            [str(ROOT / "bin" / "ustabasi"), "sim", "--", sys.executable, "-c",
             f"import os, time\nwhile not os.path.exists({str(release)!r}): time.sleep(0.05)\n"],
            cwd=wt, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 30
            while not (self.state / "sim.lock").exists() or "pid" not in (self.state / "sim.lock").read_text():
                self.assertLess(time.time(), deadline, "the holder never took the lock")
                time.sleep(0.05)
            self.cli("tick")
            self.assertEqual(sorted(self.shutdowns()), ["UDID-1", "UDID-2"])
            self.assertEqual(self.state_of()[f"Wordgame iPhone {mine}"], "Booted")
            log = self.supervisor_log()
            self.assertIn(f"3 simulators booted, shut down 'Wordgame iPhone {other}' (UDID-1), "
                          f"'iPhone 16' (UDID-2); kept 'Wordgame iPhone {mine}' (held by", log)
        finally:
            release.write_text("go")
            holder.wait(timeout=60)
        # and the holder's own goes with it when it is done
        self.assertEqual(set(self.state_of().values()), {"Shutdown"})


if __name__ == "__main__":
    unittest.main()
