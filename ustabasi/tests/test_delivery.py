"""One app build per batch of tickets, after all of them have merged; one build at a time.

9 Oct 2026: #176 and #185, both on the Divan app, each ran a full Release xcodebuild from
its own worktree at the same moment. Load 73 on 8 cores, the phone's connection dropping
every few minutes. Delivery is now a supervisor stage that runs once per batch, and every
heavy build goes through one machine-wide lock.

Same harness as test_loop (the fake `claude` in tests/fakebin), with the fake delivery
command tests/fakebin/deliver recording its calls. Nothing here builds or installs anything.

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
from test_autoclean import AutoCleanCase  # noqa: E402
from test_loop import _git  # noqa: E402
from ustabasi import config, prompts, supervisor  # noqa: E402

FAKE_DELIVER = ROOT / "tests" / "fakebin" / "deliver"


class DeliveryCase(AutoCleanCase):
    def setUp(self):
        super().setUp()
        self.calls = self.tmp / "delivery-calls.jsonl"
        self._cfg(slots=3, stale_minutes=60, deliveries=[
            {"name": "App", "repo": str(self.repo), "branch": "main", "paths": ["app/"],
             "cmd": [sys.executable, str(FAKE_DELIVER), str(self.calls)]}])
        for k in ("FAKE_DELIVERY_HOLD", "FAKE_DELIVERY_EXIT", "FAKE_DELIVERY_PRINT"):
            self.env.pop(k, None)
        self.holds: list[Path] = []

    def tearDown(self):
        # a held worker or delivery is let go, so a failed case leaves nothing running
        for h in self.holds + ([Path(self.env["FAKE_DELIVERY_HOLD"])] if "FAKE_DELIVERY_HOLD" in self.env else []):
            h.write_text("go")
        time.sleep(0.5)
        super().tearDown()

    # ---- tickets

    def app_ticket(self, path: str, hold: Path | None = None, title: str | None = None) -> int:
        goal = f"FAKE_FILE={path}" + (f" FAKE_HOLD={hold}" if hold else "")
        if hold:
            self.holds.append(hold)
        spec = {"title": title or f"Change {path}", "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": goal, "done_criteria": [f"{path} exists"], "verify_cmd": f"test -f {path}"}}
        p = self.tmp / "t.json"
        p.write_text(json.dumps(spec))
        return int(self.cli("add", "--json", str(p)).split("#")[1].split()[0])

    def wait_for_commit(self, tid: int, timeout: float = 60) -> None:
        """Tick until the ticket's worker has committed its file (it then holds)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.cli("tick")
            wt = self.ticket_row(tid)["worktree"]
            if wt and subprocess.run(["git", "-C", wt, "log", "--oneline", "main..HEAD"],
                                     capture_output=True, text=True).stdout.strip():
                return
            time.sleep(0.3)
        self.fail(f"#{tid} never committed")

    def until_done(self, tid: int, ticks: int = 40) -> None:
        for _ in range(ticks):
            self.cli("tick")
            if self.ticket_row(tid)["status"] in ("done", "blocked", "failed"):
                break
            time.sleep(0.3)
        self.assertEqual(self.ticket_row(tid)["status"], "done", self.events(tid))

    # ---- the delivery

    def delivery_calls(self) -> list[dict]:
        if not self.calls.exists():
            return []
        return [json.loads(l) for l in self.calls.read_text().splitlines() if l.strip()]

    def dstate(self) -> dict:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        row = conn.execute("SELECT value FROM meta WHERE key='delivery:App'").fetchone()
        conn.close()
        return json.loads(row[0]) if row and row[0] else {}

    def settle_delivery(self, timeout: float = 60) -> None:
        """Tick until no delivery is running and none is pending."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.cli("tick")
            st = self.dstate()
            if not st.get("running") and not st.get("pending"):
                return
            time.sleep(0.3)
        self.fail(f"the delivery never settled: {self.dstate()}")

    def wait_delivery_running(self, timeout: float = 30) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.dstate().get("running") and self.delivery_calls():
                return
            time.sleep(0.2)
        self.fail(f"no delivery started: {self.dstate()}")

    def batch_notifications(self, kind: str) -> list[dict]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("SELECT * FROM notifications WHERE kind=? ORDER BY id", (kind,))]
        conn.close()
        return rows

    def delivery_events(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute(
            "SELECT msg FROM events WHERE ticket_id=? AND kind='delivery' ORDER BY id", (tid,))]
        conn.close()
        return rows


class BatchTest(DeliveryCase):
    def test_two_tickets_one_delivery_after_the_second_merges(self):
        release = self.tmp / "release-2"
        first = self.app_ticket("app/one.txt", title="First app change")
        second = self.app_ticket("app/two.txt", hold=release, title="Second app change")
        self.wait_for_commit(second)
        self.until_done(first)
        for _ in range(3):                     # the second is still running and touches app/
            self.cli("tick")
        self.assertEqual(self.ticket_row(second)["status"], "running")
        self.assertEqual(self.delivery_calls(), [], "a delivery ran while a ticket on app/ was in flight")
        self.assertEqual(self.dstate()["pending"], [first])
        self.assertIn("waiting for the next App delivery", self.delivery_events(first)[0])

        release.write_text("go")
        self.until_done(second)
        self.settle_delivery()
        for _ in range(3):
            self.cli("tick")
        calls = self.delivery_calls()
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0]["tickets"], f"{first},{second}")
        self.assertEqual(Path(calls[0]["cwd"]).resolve(), self.repo.resolve(), "runs in the main checkout")
        # it ran on main with both merges in it
        log = self.git("log", "--oneline", "-3").stdout
        self.assertIn(f"Merge ustabasi #{first}", log)
        self.assertIn(f"Merge ustabasi #{second}", log)

        # criterion 4: every covered ticket has the event, one notification names them all
        for tid in (first, second):
            self.assertTrue(any(e.startswith("App delivered") for e in self.delivery_events(tid)),
                            self.delivery_events(tid))
            self.assertEqual(self.ticket_row(tid)["status"], "done")
        sent = self.batch_notifications("delivered")
        self.assertEqual(len(sent), 1, sent)
        for text in (f"#{first} First app change", f"#{second} Second app change", "installed on the phone"):
            self.assertIn(text, sent[0]["text"])

    def test_untouched_paths_and_a_block_on_the_owner_do_not_hold_the_batch(self):
        release = self.tmp / "release-docs"
        # in flight, but only ever touching docs/
        other = self.app_ticket("docs/readme.txt", hold=release, title="Docs only")
        self.wait_for_commit(other)
        # blocked on the owner, with uncommitted work under app/ in its worktree
        blocked = self.app_ticket("app/blocked.txt", title="Blocked on the owner")
        wt = self.tmp / "wt-blocked"
        _git(self.repo, "worktree", "add", "-q", "-b", "ustabasi/blocked", str(wt))
        (wt / "app").mkdir()
        (wt / "app" / "half.txt").write_text("half done\n")
        self.set_row(blocked, status="blocked", started_at=time.time(), worktree=str(wt),
                     branch="ustabasi/blocked", escalation="which colour should the button be?")
        self.assertTrue(supervisor.touches(supervisor._worktree_files(self.ticket_row(blocked)), ["app/"]),
                        "the case needs a blocked ticket whose work touches app/")

        tid = self.app_ticket("app/one.txt")
        self.until_done(tid)
        self.wait_delivery_running()
        self.assertEqual(self.ticket_row(other)["status"], "running", "the docs ticket is still in flight")
        self.assertEqual(self.ticket_row(blocked)["status"], "blocked")
        self.settle_delivery()
        self.assertEqual([c["tickets"] for c in self.delivery_calls()], [str(tid)])
        release.write_text("go")
        self.until_done(other)
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(len(self.delivery_calls()), 1, "a docs-only merge must not deliver the app")
        self.assertEqual(self.delivery_events(other), [])

    def test_a_merge_during_a_delivery_causes_exactly_one_more(self):
        # the second ticket has to merge while the first's delivery holds the build lock;
        # by default its check would wait for that build (test_check_lock.BuildAndCheckTest)
        self._cfg(checks_wait_for_builds=False)
        hold = self.tmp / "delivery-may-finish"
        self.env["FAKE_DELIVERY_HOLD"] = str(hold)
        first = self.app_ticket("app/one.txt")
        self.until_done(first)
        self.wait_delivery_running()
        second = self.app_ticket("app/two.txt")
        self.until_done(second)
        st = self.dstate()
        self.assertEqual(st["running"]["tickets"], [first])
        self.assertEqual(st["pending"], [second])
        self.assertIn("one is running; another follows it", self.delivery_events(second)[0])
        self.assertEqual(len(self.delivery_calls()), 1, "a second build must not start beside the first")

        hold.write_text("go")
        self.settle_delivery()
        for _ in range(4):
            self.cli("tick")
        self.assertEqual([c["tickets"] for c in self.delivery_calls()], [str(first), str(second)])
        self.assertEqual(len(self.batch_notifications("delivered")), 2)


class MaxWaitTest(DeliveryCase):
    """Night watch A40 (19 Oct 2026): the Wordgame app delivery waited 15 h for #348 while
    eight merged fixes sat off the phone. It waits at most `delivery_max_wait_minutes`."""

    def age_pending(self, minutes: float) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        st = self.dstate()
        st["pending_since"] = {k: time.time() - minutes * 60 for k in st["pending_since"]}
        conn.execute("UPDATE meta SET value=? WHERE key='delivery:App'", (json.dumps(st),))
        conn.commit()
        conn.close()

    def test_a_holder_older_than_the_cap_no_longer_holds_the_delivery(self):
        release = self.tmp / "release-long"
        first = self.app_ticket("app/one.txt", title="Merged fix")
        long = self.app_ticket("app/long.txt", hold=release, title="Long readiness work")
        self.wait_for_commit(long)
        self.until_done(first)

        # younger than the cap: it waits
        self.age_pending(59)
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(self.delivery_calls(), [])
        self.assertEqual(self.dstate()["pending"], [first])

        # older than the cap: it starts with what is merged, and says whom it did not wait for
        self.age_pending(61)
        self.cli("tick")
        self.wait_delivery_running()
        self.assertEqual(self.ticket_row(long)["status"], "running")
        self.settle_delivery()
        self.assertEqual([c["tickets"] for c in self.delivery_calls()], [str(first)])
        skipped = [e for e in self.delivery_events(first) if "without waiting for" in e]
        self.assertEqual(len(skipped), 1, self.delivery_events(first))
        self.assertIn(f"without waiting for #{long}", skipped[0])
        self.assertIn("cap 60", skipped[0])
        self.assertIn(f"starts without waiting for #{long}", (self.state / "supervisor.log").read_text())

        # the one not waited for gets its own delivery when it merges
        release.write_text("go")
        self.until_done(long)
        self.settle_delivery()
        for _ in range(3):
            self.cli("tick")
        self.assertEqual([c["tickets"] for c in self.delivery_calls()], [str(first), str(long)])

    def test_the_cap_comes_from_config(self):
        self._cfg(delivery_max_wait_minutes=180)
        release = self.tmp / "release-cfg"
        first = self.app_ticket("app/one.txt")
        long = self.app_ticket("app/long.txt", hold=release)
        self.wait_for_commit(long)
        self.until_done(first)
        self.age_pending(120)
        for _ in range(3):
            self.cli("tick")
        self.assertEqual(self.delivery_calls(), [], "120 min is under a 180 min cap")
        self.age_pending(181)
        self.cli("tick")
        self.wait_delivery_running()
        self.settle_delivery()
        self.assertEqual([c["tickets"] for c in self.delivery_calls()], [str(first)])
        release.write_text("go")
        self.until_done(long)


class OutcomeTest(DeliveryCase):
    def test_a_failed_delivery_says_so_with_the_log_and_leaves_the_tickets_done(self):
        self.env["FAKE_DELIVERY_EXIT"] = "3"
        tid = self.app_ticket("app/one.txt", title="App change")
        self.until_done(tid)
        self.settle_delivery()
        self.assertEqual(self.ticket_row(tid)["status"], "done")
        self.assertIn(f"Merge ustabasi #{tid}", self.git("log", "--oneline", "-1").stdout, "nothing un-merged")
        failed = self.batch_notifications("delivery_failed")
        self.assertEqual(len(failed), 1, failed)
        log = Path(self.dstate()["last"]["log"])
        self.assertTrue(log.exists(), log)
        self.assertIn(str(log), failed[0]["text"])
        self.assertIn(f"#{tid} App change", failed[0]["text"])
        self.assertIn("exit 3", failed[0]["text"])
        self.assertTrue(any("delivery failed (exit 3)" in e for e in self.delivery_events(tid)))
        self.assertEqual(self.batch_notifications("delivered"), [])
        for _ in range(3):                       # no retry loop on its own
            self.cli("tick")
        self.assertEqual(len(self.delivery_calls()), 1)

        # the next delivery carries the ticket the failed one did not get to the phone
        self.env.pop("FAKE_DELIVERY_EXIT")
        nxt = self.app_ticket("app/two.txt")
        self.until_done(nxt)
        self.settle_delivery()
        self.assertEqual(self.delivery_calls()[-1]["tickets"], f"{tid},{nxt}")

    def test_an_unreachable_phone_is_reported_not_failed(self):
        self.env["FAKE_DELIVERY_PRINT"] = "INSTALL-PENDING: phone unreachable; build kept"
        tid = self.app_ticket("app/one.txt")
        self.until_done(tid)
        self.settle_delivery()
        self.assertEqual(self.batch_notifications("delivery_failed"), [])
        sent = self.batch_notifications("delivered")
        self.assertEqual(len(sent), 1)
        self.assertIn("not installed on the phone: phone unreachable", sent[0]["text"])
        self.assertTrue(any("not installed: phone unreachable" in e for e in self.delivery_events(tid)))

    def test_a_partial_install_names_both_devices(self):
        # night watch A40 (19 Oct 2026): the owner's iPhone had the build, the push said it was not
        self.env["FAKE_DELIVERY_PRINT"] = (
            "INSTALLED Owner iPhone\n"
            "INSTALL-PENDING Spare iPhone: unreachable or refused: device not connected\n"
            "INSTALL-PENDING: not installed on Spare iPhone; build kept")
        tid = self.app_ticket("app/one.txt", title="App change")
        self.until_done(tid)
        self.settle_delivery()
        sent = self.batch_notifications("delivered")
        self.assertEqual(len(sent), 1, sent)
        self.assertIn("installed on Owner iPhone, not on Spare iPhone: unreachable or refused: "
                      "device not connected", sent[0]["text"])
        self.assertNotIn("not installed on the phone", sent[0]["text"])
        self.assertIn(f"#{tid} App change", sent[0]["text"])
        self.assertTrue(any("installed on Owner iPhone, not on Spare iPhone" in e
                            for e in self.delivery_events(tid)), self.delivery_events(tid))

    def test_all_installed_and_all_failed_pushes_stay_as_they_were(self):
        self.env["FAKE_DELIVERY_PRINT"] = "INSTALLED Owner iPhone\nINSTALLED Spare iPhone (not launched: locked?)"
        first = self.app_ticket("app/one.txt")
        self.until_done(first)
        self.settle_delivery()
        self.env["FAKE_DELIVERY_PRINT"] = (
            "INSTALL-PENDING Owner iPhone: unreachable\nINSTALL-PENDING Spare iPhone: unreachable\n"
            "INSTALL-PENDING: not installed on Owner iPhone, Spare iPhone; build kept")
        second = self.app_ticket("app/two.txt")
        self.until_done(second)
        self.settle_delivery()
        sent = self.batch_notifications("delivered")
        self.assertEqual(len(sent), 2, sent)
        self.assertTrue(sent[0]["text"].startswith("📦 App installed on the phone"), sent[0]["text"])
        self.assertIn("📦 App build ready, not installed on the phone: not installed on Owner iPhone, Spare iPhone",
                      sent[1]["text"])

    def test_deliver_by_hand_and_status(self):
        self.cli("deliver", "App")
        self.settle_delivery()
        self.assertEqual([c["tickets"] for c in self.delivery_calls()], [""])
        out = self.cli("deliver")
        self.assertIn("build lock: free", out)
        self.assertIn("last: ok", out)


class BuildLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-lock-"))
        self.env = {**os.environ, "USTABASI_STATE_DIR": str(self.tmp / "state"),
                    "USTABASI_CONFIG": str(self.tmp / "config.json"), "PYTHONPATH": str(ROOT)}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, name: str, release: Path | None = None) -> subprocess.Popen:
        """A stand-in build under the lock: logs its start, waits for `release` (when given)
        and logs its end. Stderr goes to a file so a waiting one can be read without blocking."""
        log = str(self.tmp / "log")
        wait = (f"while not os.path.exists({str(release)!r}): time.sleep(0.05)\n" if release else "")
        script = (f"import os, time\nopen({log!r}, 'a').write('start {name} %f\\n' % time.time())\n"
                  f"{wait}open({log!r}, 'a').write('end {name} %f\\n' % time.time())\n")
        return subprocess.Popen([str(ROOT / "bin" / "ustabasi"), "build-lock", "--", sys.executable, "-c", script],
                                env=self.env, stdout=subprocess.DEVNULL,
                                stderr=open(self.tmp / f"err-{name}", "w"))

    def logged(self) -> dict[str, float]:
        p = self.tmp / "log"
        lines = p.read_text().splitlines() if p.exists() else []
        return {" ".join(l.split()[:2]): float(l.split()[2]) for l in lines}

    def wait_for(self, cond, what: str, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cond():
                return
            time.sleep(0.05)
        self.fail(what)

    def test_a_second_build_starts_only_after_the_first_exits(self):
        release = self.tmp / "release-a"
        a = self.start("a", release)
        self.wait_for(lambda: "start a" in self.logged(), "the first build never started")
        b = self.start("b")
        # the second is up and has said it is waiting, while the first still holds the lock
        self.wait_for(lambda: "another build holds the lock" in (self.tmp / "err-b").read_text(),
                      "the second build never reported waiting for the lock")
        time.sleep(1.0)
        self.assertNotIn("start b", self.logged(), "the second build ran while the first held the lock")
        release.write_text("go")
        self.assertEqual(a.wait(timeout=60), 0)
        self.assertEqual(b.wait(timeout=60), 0)
        events = self.logged()
        self.assertGreaterEqual(events["start b"], events["end a"], events)

    def test_the_exit_code_is_the_commands(self):
        r = subprocess.run([str(ROOT / "bin" / "ustabasi"), "build-lock", "--", "sh", "-c", "exit 7"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 7)


TICKET = {"round": 1, "title": "t", "worktree": "/w", "branch": "b", "base_branch": "main"}
CARD = {"goal": "g", "done_criteria": ["The signed build is delivered to the paired iPhone"]}
DIVAN = {"name": "Divan app", "repo": "/r", "branch": "main", "paths": ["app/"], "cmd": "true"}


class PromptTest(unittest.TestCase):
    def test_worker_and_verifier_leave_delivery_to_the_delivery_stage(self):
        w = prompts.worker_prompt(TICKET, CARD, [], delivery=DIVAN)
        self.assertIn('declared delivery, "Divan app", for `app/`', w)
        self.assertIn("you do NOT run device or Release builds", w)
        self.assertIn("belongs to the delivery stage", w)
        self.assertIn("do not report `blocked` over it", w)
        v = prompts.verifier_prompt(TICKET, CARD, [], None, "", "", None, delivery=DIVAN)
        self.assertIn('declared delivery, "Divan app"', v)
        self.assertIn("The worker does not build for delivery", v)
        self.assertIn("satisfied by that delivery stage", v)

    def test_a_repo_without_a_delivery_is_unchanged(self):
        w = prompts.worker_prompt(TICKET, CARD, [])
        v = prompts.verifier_prompt(TICKET, CARD, [], None, "", "", None)
        for text in (w, v):
            # the checkout's own path may say "delivery" (a ticket's worktree name does)
            self.assertNotIn("delivery", text.replace(str(ROOT), "<root>").lower())
        self.assertNotIn("\n11.", w)

    def test_every_worker_builds_through_the_lock(self):
        for d in (None, DIVAN):
            w = prompts.worker_prompt(TICKET, CARD, [], delivery=d)
            self.assertIn(f"{ROOT / 'bin' / 'ustabasi'} build-lock -- <the build command>", w)
            for tool in ("xcodebuild", "gradle", "eas build"):
                self.assertIn(tool, w)
        self.assertNotIn("Do not build the app", prompts.worker_prompt(TICKET, CARD, []))

    def test_the_supervisor_hands_the_repos_delivery_to_both_prompts(self):
        cfg = {"deliveries": [DIVAN]}
        self.assertEqual(supervisor.delivery_for(cfg, "/r", "main")["name"], "Divan app")
        self.assertIsNone(supervisor.delivery_for(cfg, "/elsewhere", "main"))
        self.assertIsNone(supervisor.delivery_for(cfg, "/r", "release"))


class ConfigTest(unittest.TestCase):
    def test_the_divan_app_delivery_is_declared(self):
        from isolate import DIVAN_CHECKOUT, example_config
        self.assertEqual(config.DEFAULTS["deliveries"], [], "a delivery is a machine's own")
        divan = str(DIVAN_CHECKOUT)
        d = supervisor.delivery_for(example_config(), divan, "main")
        self.assertIsNotNone(d)
        self.assertEqual(d["paths"], ["app/"])
        script = Path(d["cmd"][-1])
        self.assertTrue(script.exists(), script)
        text = script.read_text()
        self.assertIn("xcrun devicectl", text)
        self.assertIn("device install app --device", text)
        self.assertIn(supervisor.INSTALL_PENDING, text)
        self.assertEqual(subprocess.run(["sh", "-n", str(script)]).returncode, 0)

    def test_the_example_names_the_phone_in_the_commands_a_delivery_runs(self):
        """A delivery gets the allowlisted environment of wrap.run_env, so a DIVAN_DEVICE the
        owner exported stays behind: the example's commands carry the phone themselves."""
        from unittest import mock
        from isolate import DIVAN_CHECKOUT, example_config
        from ustabasi import wrap
        d = supervisor.delivery_for(example_config(), str(DIVAN_CHECKOUT), "main")
        self.assertEqual(d["install_cmd"], d["cmd"] + ["--install-only"])
        tmp = Path(tempfile.mkdtemp(prefix="ustabasi-phone-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "builds" / "divan" / "Divan.app").mkdir(parents=True)
        log = tmp / "xcrun.jsonl"
        outside = {**os.environ, "USTABASI_STATE_DIR": str(tmp), "FAKE_XCRUN_LOG": str(log),
                   "DIVAN_DEVICE": "exported-in-the-shell"}
        with mock.patch.dict(os.environ, outside, clear=True):
            env = wrap.run_env({"env": {"USTABASI_DELIVERY_TICKETS": "7"}})
        r = subprocess.run(d["install_cmd"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        install = [c for c in map(json.loads, log.read_text().splitlines()) if "install" in c]
        self.assertEqual(len(install), 1, log.read_text())
        self.assertEqual(install[0][install[0].index("--device") + 1], "<phone-devicectl-id>")

    def test_paths_match_by_directory(self):
        self.assertTrue(supervisor.touches(["app/src/x.ts"], ["app/"]))
        self.assertTrue(supervisor.touches(["app"], ["app/"]))
        self.assertFalse(supervisor.touches(["apps/x", "docs/app/x", "README.md"], ["app/"]))
        self.assertTrue(supervisor.touches(["README.md"], []))
        self.assertFalse(supervisor.touches([], []))


if __name__ == "__main__":
    unittest.main()
