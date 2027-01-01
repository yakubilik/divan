"""Local CI fallback when GitHub Actions cannot run a pushed commit's CI.

Covers:
- config defaults, config.example.json and README documentation;
- GitHub passing or failing a real step -> local CI never runs;
- no GitHub run in the watch window, `startup_failure`, or GitHub billing/spending-limit
  refusal -> local CI runs on the pushed commit in a throwaway worktree outside the live
  checkout (deleted afterwards) and records `ci_result`, `ci` events and `ustabasi show`;
- forcing local-only (`local_ci_only` or `{"cmd": ..., "only": true}`);
- red local CI ringing the red `ci` bell naming local execution, why, and any commit range;
- coalescing: one local CI run per repo at a time, next run on the newest pushed commit;
- respecting disk, battery, load and slot gates, with queued workers taking slots first;
- distinguishing Docker/colima/Keycloak stack start failures from test failures and retrying
  once on a quieter machine before ringing a red bell.

Run: python3 -m unittest discover -s tests -p test_local_ci.py -v
"""
from __future__ import annotations

import json
import re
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
from test_ci_watch import CiCase, run  # noqa: E402
from ustabasi import config, supervisor  # noqa: E402

BILLING_ANNOTATION = (
    "The job was not started because recent account payments have failed or your spending "
    "limit needs to be increased. Please check the 'Billing & plans' section in your settings"
)


class LocalCiCase(CiCase):
    def ticket(self, **card):
        """Its check looks for the file its worker writes (`FAKE_FILE` in the goal): a red
        check never lands, so the default one would hold every ticket here."""
        own = re.search(r"FAKE_FILE=(\S+)", card.get("goal", ""))
        if own and "verify_cmd" not in card:
            card["verify_cmd"] = f"test -f {own.group(1)}"
        return super().ticket(**card)

    def wait_for_local_ci(self, count: int = 1, timeout: float = 20.0) -> list[Path]:
        """Wait until `count` local CI run(s) have written `exit.code`, without ticking."""
        deadline = time.time() + timeout
        pattern = "ci-*/r*-ci-*/exit.code"
        while time.time() < deadline:
            done = sorted((self.state / "runs").glob(pattern))
            if len(done) >= count:
                return [p.parent for p in done]
            time.sleep(0.1)
        self.fail(f"timed out waiting for {count} local CI run(s) to finish")

    def all_ci_notifications(self) -> list[dict]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM notifications WHERE kind='ci' ORDER BY id")]
        conn.close()
        return rows

    def worktrees(self) -> list[Path]:
        r = subprocess.run(["git", "-C", str(self.repo), "worktree", "list", "--porcelain"],
                           capture_output=True, text=True, check=True)
        return [Path(line[len("worktree "):]).resolve()
                for line in r.stdout.splitlines() if line.startswith("worktree ")]


class LocalCiConfigTest(unittest.TestCase):
    def test_defaults_example_and_readme_document_local_ci(self):
        self.assertEqual(config.DEFAULTS["local_ci"], {})
        self.assertEqual(config.DEFAULTS["local_ci_only"], [])
        self.assertEqual(config.DEFAULTS["max_runtime_minutes"]["local_ci"], 120)

        ex = isolate.example_config()
        divan = str(Path(isolate.DIVAN_CHECKOUT).resolve())
        lci = supervisor.local_ci_for(ex, divan)
        self.assertIsNotNone(lci)
        self.assertEqual(lci["cmd"], "sh scripts/check.sh")
        self.assertFalse(lci["only"])

        readme = (ROOT / "README.md").read_text()
        self.assertIn("`local_ci`", readme)
        self.assertIn("`local_ci_only`", readme)


class LocalCiFallbackTest(LocalCiCase):
    def test_github_green_and_real_github_test_failure_do_not_run_local_ci(self):
        marker = self.tmp / "local-ran"
        self._cfg(local_ci={str(self.repo): f"echo ran >> {marker}"})
        self.github_remote()

        # 1. GitHub passes -> recorded from GitHub, local CI never runs
        self.set_runs([run("merge-gate", rid=10)])
        tid1 = self.done_and_pushed(goal="add one.txt FAKE_FILE=one.txt")
        self.cli("tick")
        self.assertFalse(marker.exists(), "local CI ran despite green GitHub CI")
        self.assertIn("ok — merge-gate success", self.cli("show", str(tid1)))
        self.assertEqual(self.notifications(tid1, ("ci",)), [])

        # 2. GitHub runs steps and fails a real step -> GitHub red bell, no local CI fallback
        self.set_runs([run("merge-gate", conclusion="failure", rid=20)])
        tid2 = self.done_and_pushed(goal="add two.txt FAKE_FILE=two.txt")
        self.cli("tick")
        self.assertFalse(marker.exists(), "local CI ran on a real GitHub step failure")
        self.assertEqual(len(self.notifications(tid2, ("ci",))), 1)
        self.assertNotIn("ran locally", self.notifications(tid2, ("ci",))[0]["text"])

    def test_no_run_seen_in_window_runs_local_ci_outside_live_checkout(self):
        probe = self.tmp / "probe.json"
        script = self.tmp / "ci.py"
        script.write_text(
            "import json, os, subprocess, sys\n"
            "head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
            "open('build-artifact.tmp', 'w').write('scratch')\n"
            f"open({str(probe)!r}, 'w').write(json.dumps({{\n"
            "    'cwd': os.getcwd(), 'head': head, 'tmpdir': os.environ.get('TMPDIR', ''),\n"
            "}))\n"
        )
        self._cfg(local_ci={str(self.repo): f"{sys.executable} {script}"})
        self.github_remote()
        self.set_runs([])

        tid = self.done_and_pushed()
        sha = self.ticket_row(tid)["ci_sha"]

        # Within the watch window: still waiting on GitHub, no local run yet.
        self.cli("tick")
        self.assertFalse(probe.exists())
        self.assertIsNone(self.ticket_row(tid)["ci_result"])
        self.assertIn("watching since", self.cli("show", str(tid)))

        # Watch window expires with zero GitHub runs -> local CI starts on `sha`.
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET ci_since=ci_since-46*60 WHERE id=?", (tid,))
        conn.commit()
        conn.close()

        self.cli("tick")
        self.wait_for_local_ci(1)
        self.cli("tick")

        recorded = json.loads(probe.read_text())
        self.assertEqual(recorded["head"], sha)
        self.assertNotEqual(Path(recorded["cwd"]).resolve(), self.repo.resolve())
        self.assertFalse(Path(recorded["cwd"]).exists(), "throwaway worktree was not deleted")
        self.assertFalse((self.repo / "build-artifact.tmp").exists(), "live checkout was touched")
        self.assertEqual(self.worktrees(), [self.repo.resolve()])

        res = json.loads(self.ticket_row(tid)["ci_result"])
        self.assertTrue(res[0]["local"])
        self.assertEqual(res[0]["conclusion"], "success")
        self.assertIn("no GitHub Actions run seen", res[0]["why"])
        show = self.cli("show", str(tid))
        self.assertIn(f"CI {sha[:10]}: ok — local", show)
        self.assertIn("no GitHub Actions run seen", show)
        self.assertEqual(self.notifications(tid, ("ci",)), [])

    def test_startup_failure_and_billing_refusal_run_local_ci(self):
        seen = self.tmp / "shas.jsonl"
        self._cfg(local_ci={str(self.repo): f"git rev-parse HEAD >> {seen}"})
        self.github_remote()

        # 1. startup_failure -> local CI
        self.set_runs([run("merge-gate", conclusion="startup_failure", rid=101)])
        tid1 = self.done_and_pushed(goal="add s1.txt FAKE_FILE=s1.txt")
        sha1 = self.ticket_row(tid1)["ci_sha"]
        self.cli("tick")
        self.wait_for_local_ci(1)
        self.cli("tick")
        self.assertIn("startup_failure", self.cli("show", str(tid1)))
        self.assertIn("ok — local", self.cli("show", str(tid1)))

        # 2. GitHub billing / spending-limit refusal (conclusion="failure", 0 steps, annotation) -> local CI
        billing_run = {**run("merge-gate", conclusion="failure", rid=202),
                       "annotations": [BILLING_ANNOTATION]}
        other_run = {**run("source-maps", conclusion="failure", rid=203),
                     "annotations": [BILLING_ANNOTATION]}
        self.set_runs([billing_run, other_run])
        tid2 = self.done_and_pushed(goal="add s2.txt FAKE_FILE=s2.txt")
        sha2 = self.ticket_row(tid2)["ci_sha"]
        self.cli("tick")
        self.wait_for_local_ci(2)
        self.cli("tick")

        ran_shas = [ln.strip() for ln in seen.read_text().splitlines() if ln.strip()]
        self.assertEqual(ran_shas, [sha1, sha2])
        show2 = self.cli("show", str(tid2))
        self.assertIn("ok — local", show2)
        self.assertIn("billing/spending limit", show2)
        self.assertEqual(self.all_ci_notifications(), [], "green fallback must not ring red")

    def test_local_only_skips_github_altogether(self):
        ran = self.tmp / "local-only.txt"
        self._cfg(local_ci={str(self.repo): {"cmd": f"git rev-parse HEAD > {ran}", "only": True}})
        self.github_remote()
        self.set_runs([run("merge-gate", conclusion="failure", rid=99)])

        tid = self.done_and_pushed()
        sha = self.ticket_row(tid)["ci_sha"]
        self.wait_for_local_ci(1)
        self.cli("tick")

        self.assertEqual(self.gh_calls(), [], "local-only repo must not query gh")
        self.assertEqual(ran.read_text().strip(), sha)
        self.assertIn("configured local-only", self.cli("show", str(tid)))

    def test_red_local_ci_rings_red_bell_saying_local_and_why(self):
        fail_script = self.tmp / "fail.sh"
        fail_script.write_text("#!/bin/sh\necho 'FAILED tests/test_auth.py::test_login'\necho '1 failed in 0.4s'\nexit 1\n")
        self._cfg(local_ci={str(self.repo): f"sh {fail_script}"})
        self.github_remote()
        self.set_runs([{**run("merge-gate", conclusion="failure", rid=301),
                        "annotations": [BILLING_ANNOTATION]}])

        tid = self.done_and_pushed(origin_chat="chat-origin-1")
        self.cli("tick")
        self.wait_for_local_ci(1)
        self.cli("tick")

        self.assertEqual(self.ticket_row(tid)["status"], "done")
        msgs = self.notifications(tid, ("ci",))
        self.assertEqual(len(msgs), 1, msgs)
        text = msgs[0]["text"]
        self.assertIn(f"#{tid}", text)
        self.assertIn("CI is red", text)
        self.assertIn("ran locally", text)
        self.assertIn("billing/spending limit", text)
        self.assertIn("stdout.log", text)

        show = self.cli("show", str(tid))
        self.assertIn("RED — local", show)
        self.assertIn("billing/spending limit", show)


class LocalCiCoalesceAndGatesTest(LocalCiCase):
    def test_coalesces_concurrent_merges_onto_newest_commit_and_names_range_on_red(self):
        hold1 = self.tmp / "hold-first"
        runs_log = self.tmp / "invocations.txt"
        ci_script = self.tmp / "coalesce_ci.py"
        ci_script.write_text(
            "import pathlib, subprocess, sys, time\n"
            "sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
            f"log = pathlib.Path({str(runs_log)!r})\n"
            "prev = log.read_text().splitlines() if log.exists() else []\n"
            "log.write_text('\\n'.join(prev + [sha]) + '\\n')\n"
            "if len(prev) == 0:\n"
            f"    while not pathlib.Path({str(hold1)!r}).exists():\n"
            "        time.sleep(0.05)\n"
            "    sys.exit(0)\n"
            "print('FAILED tests/test_ feature.py::test_regression')\n"
            "print('1 failed in 0.2s')\n"
            "sys.exit(1)\n"
        )
        self._cfg(slots=4, local_ci={str(self.repo): f"{sys.executable} {ci_script}"},
                  local_ci_only=[str(self.repo)])
        self.github_remote()

        try:
            # Ticket 1 merges & pushes sha1; Run 1 starts immediately and holds.
            tid1 = self.done_and_pushed(goal="add c1.txt FAKE_FILE=c1.txt")
            sha1 = self.ticket_row(tid1)["ci_sha"]
            deadline = time.time() + 10
            while not runs_log.exists() and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(runs_log.read_text().splitlines(), [sha1])

            # While Run 1 is running, Ticket 2 (sha2) and Ticket 3 (sha3) merge & push.
            tid2 = self.done_and_pushed(goal="add c2.txt FAKE_FILE=c2.txt")
            tid3 = self.done_and_pushed(goal="add c3.txt FAKE_FILE=c3.txt")
            sha2 = self.ticket_row(tid2)["ci_sha"]
            sha3 = self.ticket_row(tid3)["ci_sha"]
            self.assertNotEqual(sha2, sha3)

            # Ticking while Run 1 runs must not start a second local CI process.
            self.cli("tick")
            self.assertEqual(runs_log.read_text().splitlines(), [sha1])
            self.assertIn("queued", self.cli("ls"))

            # Release Run 1 -> reaps green for #1, and starts ONE coalesced Run 2 on sha3 only.
            hold1.write_text("go\n")
            self.wait_for_local_ci(1)
            self.cli("tick")
            self.wait_for_local_ci(2)
            self.cli("tick")
        finally:
            hold1.write_text("go\n")

        # Only sha1 and sha3 ran; sha2 was coalesced into sha3's run.
        self.assertEqual(runs_log.read_text().splitlines(), [sha1, sha3])
        self.assertIn("ok — local", self.cli("show", str(tid1)))

        expected_range = f"{sha1[:10]}..{sha3[:10]}"
        for tid in (tid2, tid3):
            res = json.loads(self.ticket_row(tid)["ci_result"])
            self.assertEqual(res[0]["conclusion"], "failure")
            self.assertEqual(res[0]["tested_sha"], sha3)
            self.assertEqual(res[0]["range"], expected_range)
            self.assertIn(expected_range, self.cli("show", str(tid)))

        bells = self.all_ci_notifications()
        self.assertEqual(len(bells), 1, bells)
        self.assertEqual(bells[0]["ticket_id"], tid3)
        self.assertIn(f"#{tid2}, #{tid3}", bells[0]["text"])
        self.assertIn(expected_range, bells[0]["text"])
        self.assertIn("ran locally", bells[0]["text"])

    def test_gates_hold_local_ci_and_queued_worker_takes_slot_first(self):
        ran = self.tmp / "gated.txt"
        cores = os.cpu_count() or 1
        self._cfg(slots=1, max_load_per_core=2.0,
                  local_ci={str(self.repo): f"git rev-parse HEAD > {ran}"})
        self.github_remote()
        # GitHub run is still queued while tid1 merges & pushes, so local CI is not triggered yet.
        self.set_runs([run("merge-gate", "in_progress", rid=501)])
        tid1 = self.done_and_pushed(goal="add g1.txt FAKE_FILE=g1.txt")
        self.assertFalse(ran.exists())

        # Now GitHub fails with billing refusal while disk gate is closed -> queued, not started.
        self.set_runs([{**run("merge-gate", conclusion="failure", rid=501),
                        "annotations": [BILLING_ANNOTATION]}])
        self.cli("tick", env={**self.env, "USTABASI_FAKE_FREE_GB": "1"})
        self.assertFalse(ran.exists())
        self.assertIn("queued for local", self.cli("show", str(tid1)))

        # Battery gate closed -> still held.
        self.cli("tick", env={**self.env, "USTABASI_FAKE_BATTERY": "battery:10"})
        self.assertFalse(ran.exists())

        # Queue a ticket worker on the same 1-slot queue: worker takes the 1 slot ahead of local CI.
        release = self.tmp / "release-worker"
        tid2 = self.ticket(goal=f"add g2.txt FAKE_FILE=g2.txt FAKE_HOLD={release}")
        try:
            self.cli("tick")
            self.assertEqual(self.ticket_row(tid2)["status"], "running")
            self.assertFalse(ran.exists(), "pending local CI stole the slot from a queued worker")

            # Even with a second slot opened, high load holds local CI behind the load gate.
            self._cfg(slots=2, max_load_per_core=2.0,
                      local_ci={str(self.repo): f"git rev-parse HEAD > {ran}"})
            self.cli("tick", env={**self.env, "USTABASI_FAKE_LOAD": str(4 * cores)})
            self.assertFalse(ran.exists(), "pending local CI bypassed the load gate")
        finally:
            release.write_text("go\n")

        # Finish tid2 and restore normal load -> local CI runs and finishes.
        self.run_until(tid2, ["[done"])
        self.wait_for_local_ci(1)
        self.cli("tick")
        self.assertTrue(ran.exists())
        self.assertIn("ok — local", self.cli("show", str(tid1)))

    def test_infra_start_failure_retries_once_on_quieter_machine_before_red_bell(self):
        attempts = self.tmp / "attempts.txt"
        infra_script = self.tmp / "infra_ci.py"
        infra_script.write_text(
            "import pathlib, sys\n"
            f"p = pathlib.Path({str(attempts)!r})\n"
            "n = int(p.read_text()) + 1 if p.exists() else 1\n"
            "p.write_text(str(n))\n"
            "if n == 1:\n"
            "    print('Error: backend: exited with 1')\n"
            "    print(\"docker.errors.DockerException: ('Connection aborted.', 'colima/default/docker.sock')\")\n"
            "    print('AssertionError: Keycloak exited during start-up: UnknownHostException: postgres')\n"
            "    print('playwright.sh: apps/web failed twice', file=sys.stderr)\n"
            "    sys.exit(1)\n"
            "print('155 passed in 18.0s')\n"
            "sys.exit(0)\n"
        )
        cores = os.cpu_count() or 1
        self._cfg(slots=2, max_load_per_core=2.0,
                  local_ci={str(self.repo): f"{sys.executable} {infra_script}"},
                  local_ci_only=[str(self.repo)])
        self.github_remote()

        # Attempt 1 runs and hits Docker/Keycloak stack start failure under machine load.
        tid = self.done_and_pushed()
        self.wait_for_local_ci(1)
        loaded_env = {**self.env, "USTABASI_FAKE_LOAD": str(1.5 * cores)}
        self.cli("tick", env=loaded_env)

        self.assertEqual(attempts.read_text(), "1")
        self.assertIsNone(self.ticket_row(tid)["ci_result"], "infra failure must retry before finalizing")
        self.assertEqual(self.all_ci_notifications(), [], "no red bell before the quiet retry")
        self.assertIn("waiting for a quiet machine to retry", self.cli("show", str(tid)))

        # Still loaded on the next pass -> retry still waits even with no worker running.
        self.cli("tick", env=loaded_env)
        self.assertEqual(attempts.read_text(), "1", "retry started while load was still high")

        # Concurrent running worker also holds the quiet-machine retry even at load 0.
        release = self.tmp / "release-concurrent"
        other = self.ticket(goal=f"add busy.txt FAKE_FILE=busy.txt FAKE_HOLD={release}")
        try:
            self.cli("tick")
            self.assertEqual(self.ticket_row(other)["status"], "running")
            self.assertEqual(attempts.read_text(), "1", "retry started alongside a concurrent worker")
        finally:
            release.write_text("go\n")

        # Worker finishes and load is 0 -> quiet machine -> retry runs once and passes 155/155!
        self.run_until(other, ["[done"])
        self.wait_for_local_ci(2)
        self.cli("tick")

        self.assertEqual(attempts.read_text(), "2")
        self.assertIn("ok — local", self.cli("show", str(tid)))
        self.assertEqual(self.all_ci_notifications(), [])

    def test_second_infra_failure_rings_red_bell_instead_of_looping(self):
        always_infra = self.tmp / "always_infra.sh"
        always_infra.write_text(
            "#!/bin/sh\necho 'Cannot connect to the Docker daemon at unix:///colima/docker.sock'\nexit 1\n"
        )
        self._cfg(local_ci={str(self.repo): f"sh {always_infra}"}, local_ci_only=[str(self.repo)])
        self.github_remote()

        tid = self.done_and_pushed()
        # Attempt 1 -> infra failure -> queued for 1 quiet retry
        self.wait_for_local_ci(1)
        self.cli("tick")
        self.assertIsNone(self.ticket_row(tid)["ci_result"])
        # Same tick started Attempt 2 since machine was already quiet (0 workers, load 0)!
        self.wait_for_local_ci(2)
        self.cli("tick")

        res = json.loads(self.ticket_row(tid)["ci_result"])
        self.assertEqual(res[0]["conclusion"], "failure")
        self.assertEqual(len(self.notifications(tid, ("ci",))), 1)


if __name__ == "__main__":
    unittest.main()
