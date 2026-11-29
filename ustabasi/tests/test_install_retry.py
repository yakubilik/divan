"""A build that could not reach the phone is installed again later, without a rebuild.

Night watch A39 (16 Oct 2026): three Divan app deliveries in a row ended "built, not
installed: phone unreachable" (#288, #291/#299, #292). deliver-divan.sh tried devicectl
once and nothing tried again until the next merge, so #291 and #292 never reached the
phone. Now a delivery that declares an `install_cmd` keeps `install_pending` in its state
and a pass runs only that command, every `install_retry_minutes`, while no build holds the
build lock. Failed tries are silent; the one that installs sends one push.

Same harness as test_delivery: the fake delivery tests/fakebin/deliver and the fake
install tests/fakebin/install record their calls. Nothing here builds or installs anything.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_delivery import FAKE_DELIVER, DeliveryCase  # noqa: E402

FAKE_INSTALL = ROOT / "tests" / "fakebin" / "install"
UNREACHABLE = "INSTALL-PENDING: phone unreachable; build kept"


class InstallRetryCase(DeliveryCase):
    def setUp(self):
        super().setUp()
        self.installs = self.tmp / "install-calls.jsonl"
        self._cfg(deliveries=[
            {"name": "App", "repo": str(self.repo), "branch": "main", "paths": ["app/"],
             "cmd": [sys.executable, str(FAKE_DELIVER), str(self.calls)],
             "install_cmd": [sys.executable, str(FAKE_INSTALL), str(self.installs)],
             "install_retry_minutes": 10}])
        for k in ("FAKE_INSTALL_PRINT", "FAKE_INSTALL_EXIT"):
            self.env.pop(k, None)

    def install_calls(self) -> list[dict]:
        if not self.installs.exists():
            return []
        return [json.loads(l) for l in self.installs.read_text().splitlines() if l.strip()]

    def set_dstate(self, **fields) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        st = json.loads(conn.execute("SELECT value FROM meta WHERE key='delivery:App'").fetchone()[0])
        for k, v in fields.items():
            st[k] = v
        conn.execute("UPDATE meta SET value=? WHERE key='delivery:App'", (json.dumps(st),))
        conn.commit()
        conn.close()

    def make_due(self) -> None:
        """Pretend the 10 minutes since the last try have passed."""
        ip = self.dstate()["install_pending"]
        ip["retry_at"] = time.time() - 1
        self.set_dstate(install_pending=ip)

    def unreachable_delivery(self, *paths: str) -> list[int]:
        """Land each ticket and deliver it with the phone out of reach, one by one."""
        self.env["FAKE_DELIVERY_PRINT"] = UNREACHABLE
        tids = []
        for path in paths:
            tid = self.app_ticket(path)
            self.until_done(tid)
            self.settle_delivery()
            tids.append(tid)
        self.env.pop("FAKE_DELIVERY_PRINT")
        return tids

    def settle_install(self, calls: int, timeout: float = 30) -> None:
        """Tick until `calls` install tries have been made and the last one is reaped."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.cli("tick")
            ip = self.dstate().get("install_pending")
            if len(self.install_calls()) >= calls and not (ip and ip.get("running")):
                return
            time.sleep(0.3)
        self.fail(f"the install retry never settled: {self.dstate()}")


class RetryTest(InstallRetryCase):
    def test_a_failed_retry_is_silent_and_waits_ten_minutes(self):
        [tid] = self.unreachable_delivery("app/one.txt")
        ip = self.dstate()["install_pending"]
        self.assertEqual(ip["tickets"], [tid])
        self.assertGreater(ip["retry_at"], time.time() + 9 * 60)
        for _ in range(4):                     # not due yet: nothing is tried
            self.cli("tick")
        self.assertEqual(self.install_calls(), [])

        self.env["FAKE_INSTALL_PRINT"] = "INSTALL-PENDING: phone unreachable"
        self.make_due()
        self.settle_install(1)
        ip = self.dstate()["install_pending"]
        self.assertEqual(ip["tries"], 1)
        self.assertEqual(ip["tickets"], [tid])
        self.assertGreater(ip["retry_at"], time.time() + 9 * 60)
        for _ in range(4):                     # the next try is ten minutes away
            self.cli("tick")
        self.assertEqual(len(self.install_calls()), 1)
        # silent: only the original "built, not installed" push, and no rebuild
        self.assertEqual(len(self.batch_notifications("delivered")), 1)
        self.assertEqual(len(self.delivery_calls()), 1)

        self.env["FAKE_INSTALL_EXIT"] = "1"     # a crashing install counts as a failed try too
        self.env.pop("FAKE_INSTALL_PRINT")
        self.make_due()
        self.settle_install(2)
        self.assertEqual(self.dstate()["install_pending"]["tries"], 2)
        self.assertEqual(len(self.batch_notifications("delivered")), 1)

    def test_a_retry_that_installs_sends_one_push_naming_every_ticket(self):
        a, b = self.unreachable_delivery("app/one.txt", "app/two.txt")
        # the second delivery replaced the first pending one and carries both tickets
        self.assertEqual(sorted(self.dstate()["install_pending"]["tickets"]), [a, b])
        self.assertEqual(len(self.batch_notifications("delivered")), 2)

        self.make_due()
        self.settle_install(1)
        st = self.dstate()
        self.assertIsNone(st["install_pending"])
        self.assertEqual(self.install_calls()[0]["tickets"], f"{b},{a}")
        sent = self.batch_notifications("delivered")
        self.assertEqual(len(sent), 3)
        self.assertIn(f"App installed on the phone: #{a}, #{b}", sent[-1]["text"])
        for tid in (a, b):
            self.assertTrue(any("installed on the phone" in e for e in self.delivery_events(tid)))
        self.assertIn("last: ok", self.cli("deliver"))
        self.assertNotIn("not installed", self.cli("deliver"))

        for _ in range(4):                     # nothing pending any more: no tries, no pushes
            self.cli("tick")
        self.assertEqual(len(self.install_calls()), 1)
        self.assertEqual(len(self.batch_notifications("delivered")), 3)
        self.assertEqual(len(self.delivery_calls()), 2)   # never rebuilt by the retry

    def test_a_new_build_supersedes_the_pending_install(self):
        [a] = self.unreachable_delivery("app/one.txt")
        hold = self.tmp / "release-delivery"
        self.env["FAKE_DELIVERY_HOLD"] = str(hold)
        b = self.app_ticket("app/two.txt")
        self.until_done(b)
        self.wait_delivery_running()
        self.make_due()                        # due, but a delivery is building: no retry under it
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(self.install_calls(), [])
        hold.write_text("go")
        self.settle_delivery()
        st = self.dstate()
        self.assertIsNone(st["install_pending"])
        sent = self.batch_notifications("delivered")
        self.assertIn("installed on the phone", sent[-1]["text"])
        self.assertIn(f"#{a}", sent[-1]["text"])
        self.assertIn(f"#{b}", sent[-1]["text"])
        self.assertTrue(any("installed with a newer delivery" in e for e in self.delivery_events(a)))
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(self.install_calls(), [])

    def test_no_retry_while_a_build_holds_the_lock(self):
        self.unreachable_delivery("app/one.txt")
        self.make_due()
        with open(self.state / "build.lock", "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0); f.truncate(); f.write(json.dumps({"pid": os.getpid(), "cmd": "xcodebuild"})); f.flush()
            for _ in range(4):
                self.cli("tick")
            time.sleep(0.5)
            self.assertEqual(self.install_calls(), [])
            self.assertTrue(self.dstate()["install_pending"])
        self.settle_install(1)
        self.assertIsNone(self.dstate()["install_pending"])

    def test_a_build_kept_before_retries_existed_is_retried_too(self):
        # Night watch A39 (17 Oct 2026): the 16 Oct build was recorded only as a string in
        # `last.install_pending`, so the retry never saw it
        [tid] = self.unreachable_delivery("app/one.txt")
        last = self.dstate()["last"]
        self.set_dstate(install_pending=None,
                        last={**last, "install_pending": "phone unreachable; build kept"})
        self.settle_install(1)
        st = self.dstate()
        self.assertIsNone(st["install_pending"])
        self.assertIsNone(st["last"]["install_pending"])
        self.assertEqual(self.install_calls()[0]["tickets"], str(tid))
        self.assertIn(f"App installed on the phone: #{tid}", self.batch_notifications("delivered")[-1]["text"])
        for _ in range(3):                     # installed: not lifted again
            self.cli("tick")
        self.assertEqual(len(self.install_calls()), 1)

    def test_without_install_cmd_nothing_is_kept_pending(self):
        self._cfg(deliveries=[
            {"name": "App", "repo": str(self.repo), "branch": "main", "paths": ["app/"],
             "cmd": [sys.executable, str(FAKE_DELIVER), str(self.calls)]}])
        self.unreachable_delivery("app/one.txt")
        self.assertIsNone(self.dstate().get("install_pending"))


class BuildLockNoWaitTest(unittest.TestCase):
    def test_no_wait_runs_nothing_when_the_lock_is_held(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "USTABASI_STATE_DIR": tmp}
            marker = Path(tmp) / "ran"
            with open(Path(tmp) / "build.lock", "a+") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "build-lock", "--no-wait", "--",
                                    "touch", str(marker)], cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 75, r.stderr)
            self.assertFalse(marker.exists())
            r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "build-lock", "--no-wait", "--",
                                "touch", str(marker)], cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(marker.exists())


class InstallOnlyScriptTest(unittest.TestCase):
    """bin/deliver-divan.sh --install-only, with fake xcrun and xcodebuild on PATH."""

    def run_script(self, xcrun_exit: int):
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(tmp)])
        fake = tmp / "bin"
        fake.mkdir()
        calls = tmp / "calls"
        for name, code in (("xcrun", xcrun_exit), ("xcodebuild", 0), ("npx", 0), ("pod", 0), ("npm", 0)):
            (fake / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{calls}"\nexit {code}\n')
            (fake / name).chmod(0o755)
        out = tmp / "builds"
        (out / "Divan.app").mkdir(parents=True)
        env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "DIVAN_BUILD_DIR": str(out),
               "DIVAN_REPO": str(tmp / "no-repo"), "DIVAN_DEVICE": "DEV-1"}
        r = subprocess.run(["/bin/sh", str(ROOT / "bin" / "deliver-divan.sh"), "--install-only"],
                           env=env, capture_output=True, text=True)
        return r, calls.read_text().splitlines() if calls.exists() else []

    def test_installs_the_kept_build_and_builds_nothing(self):
        r, calls = self.run_script(0)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("INSTALLED on DEV-1", r.stdout)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("xcrun devicectl"), calls)
        self.assertIn("Divan.app", calls[0])

    def test_an_unreachable_phone_prints_install_pending(self):
        r, calls = self.run_script(1)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("INSTALL-PENDING: phone unreachable", r.stdout)
        self.assertEqual([c.split()[0] for c in calls], ["xcrun"])


if __name__ == "__main__":
    unittest.main()
