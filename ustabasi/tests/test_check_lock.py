"""The check lock: one mechanical check at a time, the others queued behind it.

On 25 Oct 2026 the checks of #489, #525, #526 and #546 ran together on the 8-core Air at load
13-37 and were killed at the 45-minute ceiling again and again (#526 seven times, with no red
test). The load gate only holds new starts, so four suites still started at load 13-16 and
slowed each other past the ceiling. A check now takes a machine-wide lock
(`max_parallel_checks`, default 1); one that cannot get it waits queued in its check stage,
its clock not started.

Only mobile-app checks take it (The owner, 27 Oct 2026: checks may run in parallel; the lock is
for mobile apps), so the cases below that are about the lock run in an Expo repo.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase, _git  # noqa: E402

from ustabasi import buildlock, config, supervisor  # noqa: E402


EXPO_APP = {"app.json": json.dumps({"expo": {"name": "app", "slug": "app"}}),
            "package.json": json.dumps({"dependencies": {"expo": "^51.0.0", "react-native": "0.74.0"}})}
# shop's shape: a python backend with a vitest frontend, no ios/ and no expo
PY_VITEST = {"pyproject.toml": "[project]\nname = 'app'\n", "tests/test_x.py": "",
             "package.json": json.dumps({"devDependencies": {"vitest": "^1.0.0"}}),
             "vitest.config.ts": "export default {}\n"}


def commit_files(repo: Path, files: dict) -> None:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "app")


class HeldChecksCase(LoopCase):
    """Two tickets, two slots, and checks that hold until the test releases them."""

    repo_files = EXPO_APP

    def setUp(self):
        super().setUp()
        commit_files(self.repo, self.repo_files)
        self._cfg(slots=2, max_parallel_checks=1)
        self.release = {}

    def tearDown(self):
        for r in self.release.values():
            r.write_text("go\n")
        super().tearDown()

    def held_ticket(self, name: str) -> int:
        rel = self.tmp / f"release-{name}"
        tid = self.ticket(verify_cmd=f"while [ ! -f {rel} ]; do sleep 0.2; done; echo 'Ran 1 test'")
        self.release[tid] = rel
        return tid

    def sql(self, q: str, *args):
        conn = sqlite3.connect(self.state / "ustabasi.db")
        try:
            rows = conn.execute(q, args).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def events(self, tid: int) -> list[str]:
        return [r[0] for r in self.sql("SELECT msg FROM events WHERE ticket_id=? ORDER BY id", tid)]

    def check_runs(self, tid: int) -> int:
        return len(list((self.state / "runs").glob(f"{tid}-*/r*-check-*")))

    def until_one_holds_and_one_waits(self, a: int, b: int) -> tuple[int, int]:
        """Tick until one ticket runs its check and the other is queued for its own."""
        for _ in range(60):
            self.cli("tick")
            ra, rb = self.ticket_row(a), self.ticket_row(b)
            for h, w in ((ra, rb), (rb, ra)):
                if (h["status"], h["stage"]) == ("running", "check") \
                        and (w["status"], w["stage"]) == ("queued", "check"):
                    return h["id"], w["id"]
            time.sleep(0.2)
        self.fail(f"never had one check running and one waiting\n{self.cli('ls')}")

    def release_and_wait(self, tid: int) -> None:
        self.release[tid].write_text("go\n")
        self.wait_for_run_to_end(tid, "check")


class CheckLockTest(HeldChecksCase):
    """The lock itself, in an Expo repo."""

    def test_the_second_check_waits_for_the_first_and_says_for_whom(self):
        a, b = self.held_ticket("a"), self.held_ticket("b")
        holder, waiter = self.until_one_holds_and_one_waits(a, b)
        for _ in range(3):
            self.cli("tick")
        row = self.ticket_row(waiter)
        self.assertEqual((row["status"], row["stage"]), ("queued", "check"))
        self.assertEqual(self.check_runs(waiter), 0, "the waiting check started anyway")
        self.assertEqual(row["crashes"], 0)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM events WHERE ticket_id=? AND kind='stuck'", waiter)[0][0], 0)
        waits = [e for e in self.events(waiter) if e.startswith("check waits for")]
        self.assertEqual(waits, [waits[0]], "one event per holder, not one per pass")
        self.assertIn(f"check waits for #{holder}", waits[0])
        ls = [l for l in self.cli("ls").splitlines() if f"#{waiter} " in l]
        self.assertEqual(len(ls), 1)
        self.assertIn(f"check waits for #{holder}", ls[0])
        # the holder lets go: the waiter gets the lock on the pass that reaps it
        self.release_and_wait(holder)
        self.cli("tick")
        row = self.ticket_row(waiter)
        self.assertEqual((row["status"], row["stage"]), ("running", "check"), self.cli("show", str(waiter)))
        self.assertTrue(any(e.startswith("got the check lock") for e in self.events(waiter)))
        self.assertNotIn("check waits", [l for l in self.cli("ls").splitlines() if f"#{waiter} " in l][0])

    def test_the_ceiling_counts_from_the_lock_not_from_the_queue(self):
        # one-minute ceiling, no grace: a clock started at the queueing would kill on sight
        self._cfg(grace_minutes=0, stale_minutes=600,
                  max_runtime_minutes={"worker": 60, "check": 1, "verifier": 60})
        a, b = self.held_ticket("a"), self.held_ticket("b")
        holder, waiter = self.until_one_holds_and_one_waits(a, b)
        # the waiter has sat queued for three hours as far as any clock on its row can tell
        self.sql("UPDATE tickets SET started_at=? WHERE id=?", time.time() - 3 * 3600, waiter)
        self.cli("tick")
        released = time.time()
        self.release_and_wait(holder)
        self.cli("tick")
        row = self.ticket_row(waiter)
        self.assertEqual((row["status"], row["stage"]), ("running", "check"))
        self.assertGreaterEqual(row["started_at"], released, "the check's clock did not start at the lock")
        self.cli("tick")
        self.cli("tick")
        row = self.ticket_row(waiter)
        self.assertEqual((row["status"], row["stage"]), ("running", "check"), self.cli("show", str(waiter)))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM events WHERE ticket_id=? AND kind IN ('stuck','grace')",
                                  waiter)[0][0], 0)
        self.release_and_wait(waiter)
        self.cli("tick")
        self.assertIn("verify_cmd passed", "\n".join(self.events(waiter)))

    def test_a_holder_whose_process_died_frees_the_lock_on_the_next_tick(self):
        # max_crashes 0: the dead holder is given up rather than retried, so the one check
        # that can take the freed lock is the waiter's
        self._cfg(max_crashes=0)
        a, b = self.held_ticket("a"), self.held_ticket("b")
        holder, waiter = self.until_one_holds_and_one_waits(a, b)
        pid = self.ticket_row(holder)["pid"]
        os.killpg(pid, signal.SIGKILL)
        for _ in range(50):
            if not supervisor._pid_alive(pid):
                break
            time.sleep(0.1)
        # still `running` on its row, nothing reaped yet, and already holding nothing
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        try:
            self.assertEqual(conn.execute("SELECT status FROM tickets WHERE id=?", (holder,)).fetchone()[0], "running")
            row = conn.execute("SELECT * FROM tickets WHERE id=?", (waiter,)).fetchone()
            self.assertEqual(supervisor.check_lock_holders(conn), [])
            self.assertIsNone(supervisor.check_lock_wait(conn, {"max_parallel_checks": 1}, row))
        finally:
            conn.close()
        self.cli("tick")
        row = self.ticket_row(waiter)
        self.assertEqual((row["status"], row["stage"]), ("running", "check"), self.cli("show", str(waiter)))

    def test_zero_turns_it_off(self):
        self._cfg(max_parallel_checks=0)
        a, b = self.held_ticket("a"), self.held_ticket("b")
        for _ in range(60):
            self.cli("tick")
            if all((self.ticket_row(t)["status"], self.ticket_row(t)["stage"]) == ("running", "check")
                   for t in (a, b)):
                return
            time.sleep(0.2)
        self.fail(f"both checks never ran together with the lock off\n{self.cli('ls')}")

    def test_only_a_queued_check_with_a_command_is_held(self):
        """Verifier and triage runs never take the lock, nor a check stage that runs nothing."""
        a, b = self.held_ticket("a"), self.held_ticket("b")
        holder, waiter = self.until_one_holds_and_one_waits(a, b)
        cfg = {"max_parallel_checks": 1}
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT * FROM tickets WHERE id=?", (waiter,)).fetchone()
            holders = [h for h in conn.execute("SELECT * FROM tickets WHERE status='running' AND stage='check'")]
            self.assertEqual([h["id"] for h in holders], [holder])
            for stage in ("verifier", "triage", "worker"):
                fake = {**dict(row), "stage": stage}
                self.assertIsNone(supervisor.check_lock_wait(conn, cfg, fake), stage)
            no_cmd = {**dict(row), "card": json.dumps({**json.loads(row["card"]), "verify_cmd": ""})}
            self.assertIsNone(supervisor.check_lock_wait(conn, cfg, no_cmd))
            self.assertEqual(supervisor.check_lock_wait(conn, cfg, row), holder)
        finally:
            conn.close()

    def test_the_default_is_one(self):
        self.assertEqual(config.DEFAULTS["max_parallel_checks"], 1)
        self.assertTrue(config.DEFAULTS["checks_wait_for_builds"])
        self.assertEqual(config.DEFAULTS["build_waits_for_check_minutes"], 60)


class ParallelChecksCase(HeldChecksCase):
    """Driven: with max_parallel_checks 1, two queued checks of a python+vitest repo start in
    the same pass, while two queued checks of an Expo repo start one at a time. Both pairs are
    first held queued in their check stage behind a heavy build, so one pass sees both."""

    build = None

    def tearDown(self):
        if self.build:
            proc, rel = self.build
            rel.write_text("go\n")
            proc.communicate(timeout=30)
        super().tearDown()

    def both_queued_behind_a_build(self) -> tuple[int, int]:
        rel = self.tmp / "release-build"
        started = self.tmp / "build-started"
        proc = subprocess.Popen(
            [sys.executable, "-m", "ustabasi.cli", "build-lock", "--", "/bin/sh", "-c",
             f"touch {started}; while [ ! -f {rel} ]; do sleep 0.2; done"],
            cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.build = (proc, rel)
        for _ in range(100):
            if started.exists():
                break
            time.sleep(0.1)
        else:
            self.fail("the build never got the lock")
        a, b = self.held_ticket("a"), self.held_ticket("b")
        for _ in range(60):
            self.cli("tick")
            if all((self.ticket_row(t)["status"], self.ticket_row(t)["stage"]) == ("queued", "check")
                   for t in (a, b)):
                break
            time.sleep(0.2)
        else:
            self.fail(f"both checks never queued behind the build\n{self.cli('ls')}")
        rel.write_text("go\n")
        proc.communicate(timeout=30)
        return a, b

    def stages(self, *tids):
        return [(self.ticket_row(t)["status"], self.ticket_row(t)["stage"]) for t in tids]


class ParallelNonMobileChecksTest(ParallelChecksCase):
    repo_files = PY_VITEST

    def test_two_python_vitest_checks_start_in_the_same_pass(self):
        a, b = self.both_queued_behind_a_build()
        self.cli("tick")
        self.assertEqual(self.stages(a, b), [("running", "check")] * 2, self.cli("ls"))
        for t in (a, b):
            self.assertFalse([e for e in self.events(t) if e.startswith("check waits for #")])


class ParallelMobileChecksTest(ParallelChecksCase):
    repo_files = EXPO_APP

    def test_two_expo_checks_start_one_at_a_time(self):
        a, b = self.both_queued_behind_a_build()
        self.cli("tick")
        st = self.stages(a, b)
        self.assertEqual(sorted(st), [("queued", "check"), ("running", "check")], self.cli("ls"))
        holder, waiter = (a, b) if st[0][0] == "running" else (b, a)
        self.assertTrue(any(e.startswith(f"check waits for #{holder}") for e in self.events(waiter)))
        self.release_and_wait(holder)
        self.cli("tick")
        self.assertEqual(self.stages(waiter), [("running", "check")], self.cli("show", str(waiter)))


class MobileCheckRuleTest(unittest.TestCase):
    """is_mobile_check, and check_lock_wait / check_lock_holders with mobile and non-mobile rows."""

    def setUp(self):
        import tempfile, shutil
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-mobile-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.orig = (supervisor.db.all_tickets, supervisor._pid_alive)
        self.addCleanup(lambda: setattr(supervisor.db, "all_tickets", self.orig[0]))
        self.addCleanup(lambda: setattr(supervisor, "_pid_alive", self.orig[1]))
        self.running = []
        supervisor.db.all_tickets = lambda conn, statuses=None: list(self.running)
        supervisor._pid_alive = lambda pid: True
        self.n = 0

    def repo(self, files: dict) -> Path:
        self.n += 1
        d = self.tmp / f"r{self.n}"
        d.mkdir()
        for name, text in files.items():
            p = d / name
            if name.endswith("/"):
                p.mkdir(parents=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
        return d

    def row(self, repo: Path, status="queued", verify_cmd="sh scripts/test.sh", started=0.0):
        self.n += 1
        return {"id": self.n, "status": status, "stage": "check", "pid": 1, "started_at": started,
                "repo": str(repo), "worktree": None, "card": json.dumps({"verify_cmd": verify_cmd})}

    def test_what_counts_as_mobile(self):
        m = supervisor.is_mobile_check
        self.assertTrue(m(self.row(self.repo(EXPO_APP))))
        self.assertTrue(m(self.row(self.repo({"ios/": ""}))))
        self.assertTrue(m(self.row(self.repo({"App.xcodeproj/": ""}))))
        self.assertTrue(m(self.row(self.repo({"app.config.ts": "export default { expo: { name: 'a' } }"}))))
        self.assertFalse(m(self.row(self.repo(PY_VITEST))))
        self.assertFalse(m(self.row(self.repo({"app.json": json.dumps({"name": "not expo"})}))))
        # the directory the verify_cmd cd's into
        mono = self.repo({"backend/pyproject.toml": "", "mobile/app.json": json.dumps({"expo": {}})})
        self.assertTrue(m(self.row(mono, verify_cmd="cd mobile && npx jest")))
        self.assertFalse(m(self.row(mono, verify_cmd="cd backend && pytest")))
        # or the command itself
        plain = self.repo(PY_VITEST)
        for cmd in ("xcodebuild test -scheme A", "npx expo export", "eas build --local", "x && cd . && xcodebuild"):
            self.assertTrue(m(self.row(plain, verify_cmd=cmd)), cmd)
        for cmd in ("pytest tests/test_expo_api.py", "npm run seas", "python -m unittest"):
            self.assertFalse(m(self.row(plain, verify_cmd=cmd)), cmd)

    def test_a_non_mobile_check_never_waits(self):
        cfg = {"max_parallel_checks": 1}
        self.running = [self.row(self.repo(EXPO_APP), "running"), self.row(self.repo(PY_VITEST), "running")]
        self.assertIsNone(supervisor.check_lock_wait(None, cfg, self.row(self.repo(PY_VITEST))))

    def test_non_mobile_running_checks_do_not_hold_it_for_a_mobile_check(self):
        cfg = {"max_parallel_checks": 1}
        web = [self.row(self.repo(PY_VITEST), "running") for _ in range(3)]
        self.running = web
        self.assertEqual(supervisor.check_lock_holders(None, mobile_only=True), [])
        # every running check still counts for a heavy build
        self.assertEqual(len(supervisor.check_lock_holders(None)), 3)
        self.assertIsNone(supervisor.check_lock_wait(None, cfg, self.row(self.repo(EXPO_APP))))

    def test_a_mobile_check_still_waits_for_mobile_holders(self):
        ios = self.row(self.repo({"ios/": ""}), "running", started=10.0)
        expo = self.row(self.repo(EXPO_APP), "running", started=5.0)
        self.running = [self.row(self.repo(PY_VITEST), "running"), ios]
        t = self.row(self.repo(EXPO_APP))
        self.assertEqual(supervisor.check_lock_wait(None, {"max_parallel_checks": 1}, t), ios["id"])
        self.running.append(expo)
        self.assertIsNone(supervisor.check_lock_wait(None, {"max_parallel_checks": 3}, t))
        self.assertEqual(supervisor.check_lock_wait(None, {"max_parallel_checks": 2}, t), expo["id"])


class BuildAndCheckTest(LoopCase):
    """A suite and a heavy build never start side by side (25 Oct 2026: load 36, checks killed
    with no red test while #552 and #554 built under #545's and #553's suites)."""

    def setUp(self):
        super().setUp()
        self._cfg(slots=2, max_parallel_checks=1)
        self.files = []

    def tearDown(self):
        for f in self.files:
            f.write_text("go\n")
        super().tearDown()

    def hold_build(self) -> tuple[subprocess.Popen, Path]:
        """A `build-lock` build that runs until the test releases it."""
        rel = self.tmp / "release-build"
        self.files.append(rel)
        started = self.tmp / "build-started"
        proc = subprocess.Popen(
            [sys.executable, "-m", "ustabasi.cli", "build-lock", "--", "/bin/sh", "-c",
             f"touch {started}; while [ ! -f {rel} ]; do sleep 0.2; done"],
            cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(100):
            if started.exists():
                return proc, rel
            time.sleep(0.1)
        proc.kill()
        self.fail(f"the build never got the lock: {proc.communicate()}")

    def events(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        try:
            return [r[0] for r in conn.execute("SELECT msg FROM events WHERE ticket_id=? ORDER BY id", (tid,))]
        finally:
            conn.close()

    def test_a_check_waits_while_a_build_holds_the_lock(self):
        proc, rel = self.hold_build()
        tid = self.ticket(verify_cmd="echo 'Ran 1 test'")
        for _ in range(60):
            self.cli("tick")
            row = self.ticket_row(tid)
            if (row["status"], row["stage"]) == ("queued", "check"):
                break
            time.sleep(0.2)
        for _ in range(3):
            self.cli("tick")
        row = self.ticket_row(tid)
        self.assertEqual((row["status"], row["stage"]), ("queued", "check"), self.cli("show", str(tid)))
        self.assertFalse(list((self.state / "runs").glob(f"{tid}-*/r*-check-*")), "the check started under a build")
        waits = [e for e in self.events(tid) if e.startswith("check waits for a build")]
        self.assertEqual(len(waits), 1, self.events(tid))
        self.assertIn("build lock", waits[0])
        self.assertIn("check waits for a build", [l for l in self.cli("ls").splitlines() if f"#{tid} " in l][0])
        rel.write_text("go\n")
        proc.communicate(timeout=30)
        self.cli("tick")
        row = self.ticket_row(tid)
        self.assertIn(row["stage"], ("check", "verifier"), self.cli("show", str(tid)))
        self.assertTrue(any(e.startswith("got the check lock") for e in self.events(tid)))

    def test_turned_off_a_check_runs_beside_a_build(self):
        self._cfg(checks_wait_for_builds=False)
        proc, rel = self.hold_build()
        tid = self.ticket(verify_cmd="echo 'Ran 1 test'")
        for _ in range(60):
            self.cli("tick")
            if list((self.state / "runs").glob(f"{tid}-*/r*-check-*")):
                break
            time.sleep(0.2)
        else:
            self.fail(f"the check never started\n{self.cli('show', str(tid))}")
        rel.write_text("go\n")
        proc.communicate(timeout=30)


class BuildWaitsForCheckTest(unittest.TestCase):
    """The build side, in-process: `wait_for_checks` holds while a check runs, not for its own."""

    def setUp(self):
        self.orig = (buildlock.running_checks, buildlock.CHECK_POLL_SECONDS)
        buildlock.CHECK_POLL_SECONDS = 0.05
        os.environ.pop("USTABASI_CHECK_TICKET", None)

    def tearDown(self):
        buildlock.running_checks, buildlock.CHECK_POLL_SECONDS = self.orig
        os.environ.pop("USTABASI_CHECK_TICKET", None)

    def test_it_waits_until_the_check_ends(self):
        calls = iter([[7], [7], [7], []])
        buildlock.running_checks = lambda: next(calls)
        err = io.StringIO()
        buildlock.wait_for_checks(err, max_minutes=1)
        self.assertIn("waiting for the test suite of #7", err.getvalue())
        self.assertIn("the check finished", err.getvalue())

    def test_it_never_waits_for_its_own_check(self):
        os.environ["USTABASI_CHECK_TICKET"] = "7"
        buildlock.running_checks = lambda: [7]
        err = io.StringIO()
        t = time.time()
        buildlock.wait_for_checks(err, max_minutes=1)
        self.assertLess(time.time() - t, 1)
        self.assertEqual(err.getvalue(), "")

    def test_it_builds_anyway_after_the_cap(self):
        buildlock.running_checks = lambda: [7]
        err = io.StringIO()
        buildlock.wait_for_checks(err, max_minutes=0.005)
        self.assertIn("building anyway", err.getvalue())

    def test_zero_never_waits(self):
        buildlock.running_checks = lambda: [7]
        err = io.StringIO()
        buildlock.wait_for_checks(err, max_minutes=0)
        self.assertEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
