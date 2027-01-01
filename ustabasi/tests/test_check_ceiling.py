"""The check ceiling, and the test entry point that keeps ustabasi's own suite under it.

Night watch A23 (16 Oct 2026): seven checks were killed at the 45-minute ceiling with no
failing test, and #301 went to the owner as FAILED ("check stuck 3x") for correct code. The suite
now runs six modules at a time through scripts/test.sh, a ticket on this repo gets that as its
check when it names none, and a check that ran out of clock while still passing is run once
more without counting as stuck.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402
from ustabasi import cli, config, supervisor  # noqa: E402

SCRIPT = ROOT / "scripts" / "test.sh"


class TestScriptTest(unittest.TestCase):
    """scripts/test.sh against a throwaway tests/ folder, so a red module is a real one."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-testsh-"))
        (self.tmp / "scripts").mkdir()
        shutil.copy(SCRIPT, self.tmp / "scripts" / "test.sh")
        (self.tmp / "tests").mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def module(self, name: str, body: str) -> None:
        (self.tmp / "tests" / name).write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n" + body + "\n")

    def run_script(self, *args, jobs: str = "6") -> subprocess.CompletedProcess:
        return subprocess.run(["sh", str(self.tmp / "scripts" / "test.sh"), *args],
                              capture_output=True, text=True, timeout=120,
                              env={"PATH": "/usr/bin:/bin", "PYTHON": sys.executable,
                                   "USTABASI_TEST_JOBS": jobs})

    def test_every_module_runs_and_all_green_exits_zero(self):
        for i in range(8):
            self.module(f"test_m{i}.py", "    def test_ok(self):\n        pass")
        (self.tmp / "tests" / "helper.py").write_text("raise SystemExit('not a test module')\n")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for i in range(8):
            self.assertIn(f"ok   test_m{i}.py", r.stdout)
        self.assertIn("OK: 8 test modules", r.stdout)

    def test_a_failing_module_prints_its_output_and_exits_non_zero(self):
        self.module("test_good.py", "    def test_ok(self):\n        pass")
        self.module("test_bad.py", "    def test_broken(self):\n        self.assertEqual(1, 2, 'the-reason-it-broke')")
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ok   test_good.py", r.stdout)
        self.assertIn("FAIL test_bad.py", r.stdout)
        self.assertIn("the-reason-it-broke", r.stdout, "the failing module's own output is missing")
        self.assertIn("FAILED: 1 of 2 test modules", r.stdout)
        self.assertTrue(supervisor.check_shows_failure(r.stdout),
                        "the check-timeout rule would not see this script's failure")

    def test_modules_run_in_parallel(self):
        """Six modules that each sleep 2 s finish in one wave, not in twelve seconds."""
        for i in range(6):
            self.module(f"test_s{i}.py", "    def test_slow(self):\n        import time; time.sleep(2)")
        import time
        t0 = time.monotonic()
        r = self.run_script()
        took = time.monotonic() - t0
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertLess(took, 9, f"6 x 2 s modules took {took:.1f} s: they did not run in parallel")

    def test_each_line_carries_its_seconds_and_the_run_ends_with_the_five_slowest(self):
        """19 Oct 2026: the suite took 37-40 min and nobody knew which modules were slow."""
        import re
        # 3 s apart: on a loaded Mac (load 15 on 8 cores, 21 Oct 2026) a module's wall clock
        # wobbles by 1-2 s, and with 1 s steps a 0 s module outran the 1 s one on every run
        for i, secs in enumerate([0, 0, 3, 6, 9, 0, 0]):
            self.module(f"test_t{i}.py", f"    def test_ok(self):\n        import time; time.sleep({secs})")
        self.module("test_bad.py", "    def test_broken(self):\n        import time; time.sleep(12); self.fail('x')")
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0)
        lines = r.stdout.splitlines()
        for i in range(7):
            self.assertTrue(any(re.fullmatch(rf"ok   test_t{i}\.py \d+s", l) for l in lines), r.stdout)
        fail = [l for l in lines if l.startswith("FAIL test_bad.py")]
        self.assertEqual(len(fail), 1, r.stdout)
        self.assertRegex(fail[0], r"^FAIL test_bad\.py \d+s$")
        self.assertGreaterEqual(int(fail[0].split()[-1][:-1]), 12)
        self.assertTrue(supervisor.check_shows_failure(r.stdout))
        head = lines.index("slowest modules:")
        slow = lines[head + 1:]
        self.assertEqual(len(slow), 5, r.stdout)
        self.assertEqual([l.split()[-1] for l in slow[:4]],
                         ["test_bad.py", "test_t4.py", "test_t3.py", "test_t2.py"], r.stdout)
        secs = [int(l.split()[0][:-1]) for l in slow]
        self.assertEqual(secs, sorted(secs, reverse=True))
        self.assertGreater(head, max(i for i, l in enumerate(lines) if l.startswith(("ok   ", "FAIL "))),
                           "the slowest list is not at the end")

    def test_a_green_run_ends_with_the_slowest_list_too(self):
        for i in range(3):
            self.module(f"test_g{i}.py", "    def test_ok(self):\n        pass")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertIn("OK: 3 test modules", lines)
        slow = lines[lines.index("slowest modules:") + 1:]
        self.assertEqual(sorted(l.split()[-1] for l in slow), ["test_g0.py", "test_g1.py", "test_g2.py"])

    def test_the_modules_get_a_divan_home_of_their_own(self):
        """Whoever starts the suite, a chat's DIVAN_HOME (the running daemon's) is not theirs."""
        caller = self.tmp / "callers-home"
        caller.mkdir()
        seen = self.tmp / "seen"
        for name in ("test_h1.py", "test_h2.py"):
            self.module(name, "    def test_home(self):\n        import os\n"
                              f"        open({str(seen)!r} + '-' + {name!r}, 'w').write(os.environ['DIVAN_HOME'])")
        r = subprocess.run(["sh", str(self.tmp / "scripts" / "test.sh")], capture_output=True, text=True,
                           timeout=120, env={"PATH": "/usr/bin:/bin", "PYTHON": sys.executable,
                                             "DIVAN_HOME": str(caller)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        homes = {Path(f"{seen}-{n}").read_text() for n in ("test_h1.py", "test_h2.py")}
        self.assertEqual(len(homes), 1, homes)
        home = homes.pop()
        self.assertNotEqual(os.path.realpath(home), os.path.realpath(caller))
        self.assertFalse(Path(home).exists(), "the suite's home outlived the run")
        self.assertEqual(list(caller.iterdir()), [])

    def test_the_modules_get_a_resolved_scratch_folder_of_their_own(self):
        """Even when the caller's TMPDIR goes through a symlink (macOS /tmp -> /private/tmp),
        modules get a physical TMPDIR and DIVAN_HOME of their own that vanish with the run."""
        real_tmp = self.tmp / "real-tmp"
        real_tmp.mkdir()
        linked_tmp = self.tmp / "linked-tmp"
        linked_tmp.symlink_to(real_tmp)
        seen = self.tmp / "seen-tmp.json"
        self.module("test_tmp.py",
                    "    def test_paths(self):\n        import json, os, tempfile\n"
                    "        paths = [os.environ['DIVAN_HOME'], os.environ['TMPDIR'], tempfile.mkdtemp()]\n"
                    f"        open({str(seen)!r}, 'w').write(json.dumps("
                    "[[p, os.path.realpath(p)] for p in paths]))")
        r = subprocess.run(["sh", str(self.tmp / "scripts" / "test.sh")], capture_output=True, text=True,
                           timeout=120, env={"PATH": "/usr/bin:/bin", "PYTHON": sys.executable,
                                             "TMPDIR": str(linked_tmp)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for path, real in json.loads(seen.read_text()):
            self.assertEqual(path, real)
            self.assertNotIn("linked-tmp", path)
            self.assertFalse(Path(path).exists(), f"{path} outlived the run")

    def test_a_named_module_that_does_not_exist_is_a_failure(self):
        self.module("test_good.py", "    def test_ok(self):\n        pass")
        r = self.run_script("test_good.py", "test_missing.py")
        self.assertNotEqual(r.returncode, 0, r.stdout)


class EntryPointTest(unittest.TestCase):

    def test_readme_points_to_the_script(self):
        readme = (ROOT / "README.md").read_text()
        tests = readme.split("## Tests", 1)[1].split("\n## ", 1)[0]
        self.assertIn("scripts/test.sh", tests)

    def test_this_repo_defaults_to_the_script_in_config_not_in_the_cli(self):
        from isolate import DIVAN_CHECKOUT, example_config
        self.assertEqual(config.DEFAULTS["default_verify_cmd"], {})
        default = example_config()["default_verify_cmd"]
        self.assertEqual(default.get(str(DIVAN_CHECKOUT)), "sh ustabasi/scripts/test.sh")
        self.assertTrue(SCRIPT.is_file())


class DefaultVerifyTest(LoopCase):

    def card(self, tid: int) -> dict:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        card = json.loads(conn.execute("SELECT card FROM tickets WHERE id=?", (tid,)).fetchone()[0])
        conn.close()
        return card

    def test_a_ticket_without_verify_cmd_gets_its_repos_default(self):
        self._cfg(default_verify_cmd={str(self.repo): "sh scripts/test.sh"})
        self.assertEqual(self.card(self.ticket(verify_cmd=None))["verify_cmd"], "sh scripts/test.sh")

    def test_a_verify_cmd_of_its_own_is_kept(self):
        self._cfg(default_verify_cmd={str(self.repo): "sh scripts/test.sh"})
        self.assertEqual(self.card(self.ticket(verify_cmd="make check"))["verify_cmd"], "make check")

    def test_another_repo_gets_nothing(self):
        self._cfg(default_verify_cmd={str(self.tmp / "elsewhere"): "sh scripts/test.sh"})
        self.assertFalse(self.card(self.ticket(verify_cmd=None)).get("verify_cmd"))


class WholeSuiteRunnerTest(unittest.TestCase):
    """Which commands count as the plain serial full-suite run the repo default replaces."""

    WHOLE = ["python3 -m pytest -q", "python3 -m pytest", "pytest -q", "pytest",
             "python -m pytest -q", "cd . && python3 -m pytest -q",
             "python3 -m unittest discover", "python3 -m unittest discover -s tests",
             "python3 -m unittest discover -s tests -p 'test_*.py' -v",
             "cd . && python3 -m unittest discover -s tests"]
    NARROWER = ["python3 -m pytest -q tests/test_cli.py", "pytest -k ceiling",
                "python3 -m pytest -q -k loop", "python3 -m pytest -q && npm test",
                "cd . && python3 -m pytest -q && ruff check .", "cd app && pytest -q",
                "python3 -m unittest discover -s tests -p test_loop.py",
                "python3 -m unittest tests.test_loop", "sh scripts/test.sh", "make check",
                "pytest -q | tee log", "", None]

    def test_plain_runners_are_whole_suite(self):
        for cmd in self.WHOLE:
            self.assertTrue(cli.whole_suite_runner(cmd), cmd)

    def test_narrower_or_chained_commands_are_not(self):
        for cmd in self.NARROWER:
            self.assertFalse(cli.whole_suite_runner(cmd), cmd)


class DefaultReplacesWholeSuiteTest(LoopCase):
    """A card naming the serial full-suite runner gets the repo default instead (18 Oct
    2026: #327's `python3 -m pytest -q` was killed at the check ceiling nine times)."""

    DEFAULT = "sh scripts/test.sh"

    def setUp(self):
        super().setUp()
        # `add` and `edit` refuse a check whose program is not on PATH; these cards name
        # runners this Mac may not have, so they get stand-ins
        bin_dir = self.tmp / "runners"
        bin_dir.mkdir()
        for name in ("pytest", "python", "ruff"):
            (bin_dir / name).write_text("#!/bin/sh\nexit 0\n")
            (bin_dir / name).chmod(0o755)
        self.env["PATH"] = f"{bin_dir}{os.pathsep}{self.env['PATH']}"

    def card(self, tid: int) -> dict:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        card = json.loads(conn.execute("SELECT card FROM tickets WHERE id=?", (tid,)).fetchone()[0])
        conn.close()
        return card

    def add(self, verify: str) -> tuple[int, str]:
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "add", "--repo", str(self.repo),
                            "--title", "Fake feature", "--goal", "add feature.txt",
                            "--done", "feature.txt exists", "--verify", verify],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return int(r.stdout.split("#")[1].split()[0]), r.stderr

    def edit(self, tid: int, verify: str) -> str:
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "edit", str(tid), "--verify", verify],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stderr

    def warnings(self, stderr: str) -> list[str]:
        return [l for l in stderr.splitlines() if l.startswith("warning:")]

    def test_replaced_on_add_with_one_warning_naming_both(self):
        self._cfg(default_verify_cmd={str(self.repo): self.DEFAULT})
        for cmd in ("python3 -m pytest -q", "cd . && python3 -m unittest discover -s tests"):
            tid, err = self.add(cmd)
            self.assertEqual(self.card(tid)["verify_cmd"], self.DEFAULT, cmd)
            lines = self.warnings(err)
            self.assertEqual(len(lines), 1, err)
            self.assertIn(cmd, lines[0])
            self.assertIn(self.DEFAULT, lines[0])

    def test_replaced_on_add_from_a_json_spec(self):
        self._cfg(default_verify_cmd={str(self.repo): self.DEFAULT})
        self.assertEqual(self.card(self.ticket(verify_cmd="pytest -q"))["verify_cmd"], self.DEFAULT)

    def test_replaced_on_edit_with_one_warning_naming_both(self):
        self._cfg(default_verify_cmd={str(self.repo): self.DEFAULT})
        tid = self.ticket()
        err = self.edit(tid, "python3 -m pytest")
        self.assertEqual(self.card(tid)["verify_cmd"], self.DEFAULT)
        lines = self.warnings(err)
        self.assertEqual(len(lines), 1, err)
        self.assertIn("python3 -m pytest", lines[0])
        self.assertIn(self.DEFAULT, lines[0])

    def test_a_narrower_command_is_kept_on_add_and_edit(self):
        self._cfg(default_verify_cmd={str(self.repo): self.DEFAULT})
        for cmd in ("python3 -m pytest -q tests/test_cli.py", "pytest -q -k ceiling",
                    "python3 -m pytest -q && ruff check ."):
            tid, err = self.add(cmd)
            self.assertEqual(self.card(tid)["verify_cmd"], cmd)
            self.assertEqual(self.warnings(err), [])
            err = self.edit(tid, cmd + " ")
            self.assertEqual(self.card(tid)["verify_cmd"], cmd + " ")
            self.assertEqual(self.warnings(err), [])

    def test_a_script_told_to_run_everything_is_replaced_too(self):
        self._cfg(default_verify_cmd={str(self.repo): self.DEFAULT})
        for cmd in ("sh scripts/test.sh --full", "make ci", "ruff check . && sh scripts/test.sh --full"):
            tid, err = self.add(cmd)
            self.assertEqual(self.card(tid)["verify_cmd"], self.DEFAULT, cmd)
            self.assertEqual(len(self.warnings(err)), 1, err)

    def test_a_criterion_no_worker_can_meet_is_refused(self):
        tid = self.ticket()
        for criterion, why in (
            ("An independent code review ran: a reviewer subagent (model opus) read the diff", "no other agent"),
            ("`sh scripts/test.sh --full` passes in the worktree", "after the merge"),
            ("the existing tests pass, and `make ci` stays green", "after the merge"),
        ):
            for args in (["add", "--repo", str(self.repo), "--title", "Fake", "--goal", "x", "--done", criterion],
                         ["edit", str(tid), "--criteria", criterion]):
                r = subprocess.run([sys.executable, "-m", "ustabasi.cli", *args],
                                   cwd=ROOT, env=self.env, capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0, criterion)
                self.assertIn(why, r.stderr)

    def test_a_criterion_about_agents_or_a_flag_is_kept(self):
        for criterion in ("The panel lists the chat's subagents", "--full, as before, runs every module",
                          "the tests of what this ticket changed pass"):
            self.assertIsNone(cli.impossible_criterion([criterion]), criterion)

    def test_a_repo_without_a_default_is_untouched(self):
        self._cfg(default_verify_cmd={str(self.tmp / "elsewhere"): self.DEFAULT})
        tid, err = self.add("python3 -m pytest -q")
        self.assertEqual(self.card(tid)["verify_cmd"], "python3 -m pytest -q")
        self.assertEqual(self.warnings(err), [])
        self.assertEqual(self.warnings(self.edit(tid, "pytest -q")), [])
        self.assertEqual(self.card(tid)["verify_cmd"], "pytest -q")

    def test_a_ticket_already_in_the_db_keeps_its_check(self):
        tid = self.ticket(verify_cmd="python3 -m pytest -q")
        self._cfg(default_verify_cmd={str(self.repo): self.DEFAULT})
        self.cli("edit", str(tid), "--goal", "something else")
        self.assertEqual(self.card(tid)["verify_cmd"], "python3 -m pytest -q")


class CheckCeilingTest(LoopCase):
    """A fake slow check: prints something, then sleeps far past a zero-minute ceiling.

    With that ceiling the first tick after the one that started the check kills it, so that
    tick waits until the check has printed everything. It used to follow at once, some 15 ms
    behind the check's output on an idle Mac; on a busy CI runner (6 Dec 2026) it won, the
    check died with an empty log and was rightly retried as a timeout with no failing test.
    """

    SLEEP = "sleep 60"
    #: left in the check's run directory between its last line of output and its sleep
    PRINTED = "printed"

    def setUp(self):
        super().setUp()
        # max_crashes 1: without the uncounted retry, the second kill would fail the ticket
        self._cfg(grace_minutes=0, max_crashes=1, stale_minutes=600,
                  max_runtime_minutes={"worker": 60, "check": 0, "verifier": 60})

    def ticket(self, **card) -> int:
        says, sleep, rest = card["verify_cmd"].rpartition(self.SLEEP)
        self.assertEqual((sleep, rest), (self.SLEEP, ""), "a check here prints, then sleeps past its ceiling")
        return super().ticket(**{**card, "verify_cmd": f'{says}touch "$USTABASI_RUN_DIR/{self.PRINTED}"; {sleep}'})

    def wait_until_printed(self, tid: int, timeout: float = 30) -> None:
        """If the ticket's check is running, block until all its output is in its log."""
        row = self.ticket_row(tid)
        if (row["stage"], row["status"]) != ("check", "running"):
            return
        run_dir = Path(row["run_dir"])
        deadline = time.time() + timeout
        while not (run_dir / self.PRINTED).exists():
            if time.time() > deadline:
                self.fail(f"the check never got to its sleep\n{supervisor._check_output(run_dir)}")
            time.sleep(0.02)

    def stuck_events(self, tid: int) -> int:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        n = conn.execute("SELECT COUNT(*) FROM events WHERE ticket_id=? AND kind='stuck'", (tid,)).fetchone()[0]
        conn.close()
        return n

    def tick_until_stuck(self, tid: int, n: int, ticks: int = 40) -> None:
        for _ in range(ticks):
            if self.stuck_events(tid) >= n:
                return
            self.wait_until_printed(tid)
            self.cli("tick")
        self.fail(f"the check was never killed {n}x\n{self.cli('show', str(tid), '--events', '60')}")

    def test_a_timeout_with_no_failing_test_is_retried_once_and_not_counted(self):
        tid = self.ticket(verify_cmd="echo 'Ran 12 tests so far'; sleep 60")
        self.tick_until_stuck(tid, 1)
        row = self.ticket_row(tid)
        self.assertEqual(row["crashes"], 0, "a still-passing check was counted as stuck")
        self.assertEqual(row["stage"], "check", "the retry is the check again, not a new round")
        self.assertIn(row["status"], ("queued", "running"))
        self.assertIn("no failing test; retried once", self.cli("show", str(tid), "--events", "60"))
        # the retry is the once: the next clean timeout in this round counts again
        self.tick_until_stuck(tid, 2)
        row = self.ticket_row(tid)
        self.assertEqual(row["crashes"], 1)
        self.assertNotEqual(row["status"], "failed",
                            "two kills with max_crashes 1 must still leave room: the first was free")
        self.tick_until_stuck(tid, 3)
        self.cli("tick")
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "failed", self.cli("show", str(tid), "--events", "60"))
        self.assertIn("stuck", row["escalation"] or "")

    def back_to_the_worker(self, tid: int, round_before: int) -> dict:
        row = self.ticket_row(tid)
        self.assertEqual(row["crashes"], 0, "a check that already failed a test was counted as stuck")
        self.assertEqual(row["stage"], "worker", self.cli("show", str(tid), "--events", "60"))
        self.assertEqual(row["round"], round_before + 1, "a failed check is the worker's next round")
        self.assertIn(row["status"], ("queued", "running"))
        events = self.cli("show", str(tid), "--events", "60")
        self.assertIn("handled as a failed check", events)
        self.assertNotIn("retried once", events)
        return row

    def noted_output(self, row: dict) -> str:
        """The check's output in the worker's note, without the words before it: those quote
        the command, and the commands here spell out every line they echo."""
        notes = "\n".join(n["text"] for n in json.loads(row["notes"] or "[]"))
        self.assertIn("ceiling", notes)
        _, label, output = notes.partition("Output tail:\n")
        self.assertTrue(label, notes)
        return output

    def test_a_timeout_whose_output_shows_a_failing_test_goes_back_to_the_worker(self):
        """Night watch A23, 19 Oct 2026: #375's check, killed at the ceiling with `FAIL
        test_clean_mac.py` already printed, was re-run as stuck instead of handed back."""
        tid = self.ticket(verify_cmd="echo 'ok   test_a.py 3s'; echo 'FAIL test_x.py 9s'; "
                                     "echo 'AssertionError: the-reason-it-broke'; sleep 60")
        round_before = self.ticket_row(tid)["round"]
        self.tick_until_stuck(tid, 1)
        row = self.back_to_the_worker(tid, round_before)
        output = self.noted_output(row)
        self.assertIn("FAIL test_x.py", output, "the failing output is not in the worker's note")
        self.assertIn("the-reason-it-broke", output)

    def test_unittest_failure_on_stderr_counts_too(self):
        tid = self.ticket(verify_cmd="echo 'FAIL: test_x (test_m.T.test_x)' >&2; sleep 60")
        round_before = self.ticket_row(tid)["round"]
        self.tick_until_stuck(tid, 1)
        self.back_to_the_worker(tid, round_before)

    def test_the_failure_is_in_the_note_when_ok_lines_bury_it(self):
        tid = self.ticket(verify_cmd="echo 'FAIL test_x.py 9s'; echo 'Traceback: buried-reason'; "
                                     "for i in $(seq 400); do echo \"ok   test_m$i.py 1s\"; done; sleep 60")
        round_before = self.ticket_row(tid)["round"]
        self.tick_until_stuck(tid, 1)
        row = self.back_to_the_worker(tid, round_before)
        output = self.noted_output(row)
        self.assertIn("FAIL test_x.py", output)
        self.assertIn("buried-reason", output)


class FailingExcerptTest(unittest.TestCase):

    def test_tail_when_it_shows_the_failure_else_from_the_first_failing_line(self):
        ex = supervisor._failing_excerpt("x" * 5000 + "\nFAIL test_a.py 2s\nboom\n")
        self.assertTrue(ex.endswith("\nFAIL test_a.py 2s\nboom\n"), ex[-40:])
        self.assertEqual(len(ex), 2500)
        out = "head\nFAIL test_a.py 2s\nwhy\n" + "ok   test_b.py 1s\n" * 500
        ex = supervisor._failing_excerpt(out)
        self.assertTrue(ex.startswith("FAIL test_a.py 2s\nwhy\n"), ex[:80])
        self.assertLessEqual(len(ex), 2500)


class FailureTextTest(unittest.TestCase):

    def test_what_counts_as_a_failing_test(self):
        for text in ("FAIL: test_a (m.T.test_a)", "ERROR: test_b (m.T.test_b)",
                     "FAILED (failures=2)", "FAIL test_loop.py", "FAILED tests/test_x.py::t - x",
                     "==== 3 failed, 10 passed in 2s ====", "Tests:       1 failed, 4 passed",
                     "  ✕ renders (12 ms)"):
            self.assertTrue(supervisor.check_shows_failure("ok\n" + text + "\n"), text)
        for text in ("", "Ran 40 tests\n....", "ok   test_loop.py\nok   test_lanes.py",
                     "test_failure_is_reported (m.T) ... ok", "0 failed? no: zero failures"):
            self.assertFalse(supervisor.check_shows_failure(text), text)


if __name__ == "__main__":
    unittest.main()
