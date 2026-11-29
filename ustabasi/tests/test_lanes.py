"""Lanes and dependencies: the two ways a queue runs itself in order without a human.

Same harness as test_loop (the fake `claude` in tests/fakebin), so a whole ordered queue
runs offline. The tickets here allow nothing but `push`, so no run ever merges into the
one shared repo: what is under test is which ticket the supervisor starts and when, and a
merge race between two finished tickets would only add noise to that.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import ROOT, LoopCase

from ustabasi import db  # noqa: E402

FINISHED = ("done", "failed", "cancelled")


class LaneCase(LoopCase):
    def set_slots(self, n: int) -> None:
        """More slots than tickets: a lane that still runs one at a time then proves it is
        the lane doing it and not the slot count."""
        cfg = json.loads(self.cfg.read_text())
        cfg["slots"] = n
        self.cfg.write_text(json.dumps(cfg))

    def queue(self, title: str, *, lane: str | None = None, depends: int | None = None) -> int:
        spec = {"title": title, "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": f"do {title}", "done_criteria": ["feature.txt exists"],
                         "allowed": ["push"]}}
        if lane:
            spec["lane"] = lane
        if depends:
            spec["depends_on"] = depends
        p = self.tmp / f"t-{title.replace(' ', '-')}.json"
        p.write_text(json.dumps(spec))
        return int(self.cli("add", "--json", str(p)).split("#")[1].split()[0])

    def ls_line(self, tid: int) -> str:
        for line in self.cli("ls", "--all").splitlines():
            if line.split()[1:2] == [f"#{tid}"]:
                return line
        self.fail(f"#{tid} is not on the ls output")

    def tick_until(self, tid: int, statuses: tuple[str, ...], ticks: int = 40, env=None,
                   after_each=None) -> dict:
        for _ in range(ticks):
            self.tick_and_settle(tid, env=env)   # one tick, one stage — see LoopCase
            if after_each:
                after_each()
            row = self.ticket_row(tid)
            if row["status"] in statuses:
                return row
        self.fail(f"#{tid} never reached {statuses}; last: {self.ticket_row(tid)['status']}\n"
                  f"{self.cli('show', str(tid))}")


class LaneTest(LaneCase):
    def test_two_tickets_in_one_lane_run_one_after_the_other_and_never_together(self):
        self.set_slots(3)                       # room for both; the lane is what holds #2 back
        a = self.queue("mobile one", lane="mobile")
        b = self.queue("mobile two", lane="mobile")

        def never_together():
            ra, rb = self.ticket_row(a), self.ticket_row(b)
            self.assertFalse(ra["status"] == "running" and rb["status"] == "running",
                             "two tickets of one lane were running at the same time")
            if rb["started_at"]:
                self.assertIn(ra["status"], FINISHED,
                              "#2 started while #1 was still in flight")

        self.tick_until(a, ("done",), after_each=never_together)
        rb = self.tick_until(b, ("done",), after_each=never_together)
        self.assertTrue(rb["started_at"], "the second ticket never ran at all")
        self.assertIn("lane mobile", self.ls_line(a))
        self.assertIn("lane mobile", self.ls_line(b))

    def test_a_lane_never_holds_a_ticket_that_has_no_lane(self):
        """The hold skips the laned ticket and keeps going: everything else starts as before."""
        self.set_slots(2)
        a = self.queue("mobile one", lane="mobile")
        b = self.queue("mobile two", lane="mobile")
        c = self.queue("web one")
        self.cli("tick")
        ra, rb, rc = (self.ticket_row(x) for x in (a, b, c))
        self.assertEqual(ra["status"], "running")
        self.assertEqual(rb["status"], "queued")
        self.assertIsNone(rb["started_at"], "the second ticket of the lane must not have started")
        self.assertEqual(rc["status"], "running", "an unlaned ticket is unaffected by a busy lane")

    def test_two_lanes_run_in_parallel(self):
        """One mobile agent and one web agent at a time — not one agent at a time."""
        self.set_slots(4)
        m1 = self.queue("mobile one", lane="mobile")
        m2 = self.queue("mobile two", lane="mobile")
        w1 = self.queue("web one", lane="web")
        w2 = self.queue("web two", lane="web")
        self.cli("tick")
        running = [t for t in (m1, m2, w1, w2) if self.ticket_row(t)["status"] == "running"]
        self.assertEqual(running, [m1, w1])


class DependencyTest(LaneCase):
    def test_a_dependent_ticket_waits_and_then_runs(self):
        self.set_slots(3)
        a = self.queue("groundwork")
        b = self.queue("on top", depends=a)

        self.cli("tick")
        rb = self.ticket_row(b)
        self.assertEqual(rb["status"], "queued")
        self.assertIsNone(rb["started_at"])
        self.assertIsNone(rb["escalation"], "an unmet dependency is not a block")
        self.assertEqual(self.notifications(b), [], "waiting for #1 must never wake the owner")
        self.assertIn(f"waiting for #{a}", self.ls_line(b))

        def never_before_its_dependency():
            if self.ticket_row(b)["started_at"]:
                self.assertEqual(self.ticket_row(a)["status"], "done",
                                 "#2 started before its dependency was done")

        self.tick_until(a, ("done",), after_each=never_before_its_dependency)
        rb = self.tick_until(b, ("done",), after_each=never_before_its_dependency)
        self.assertTrue(rb["started_at"], "the dependent ticket never ran")
        self.assertEqual(self.notifications(b, ("blocked", "failed", "reminder")), [])
        self.assertNotIn("waiting for", self.ls_line(b), "a met dependency is not worth a word")

    def test_a_cancelled_dependency_leaves_the_ticket_waiting_and_says_so(self):
        a = self.queue("groundwork")
        self.cli("cancel", str(a))
        b = self.queue("on top", depends=a)
        for _ in range(3):
            self.cli("tick")
            time.sleep(0.3)
        rb = self.ticket_row(b)
        self.assertEqual(rb["status"], "queued", "a cancelled dependency is not a reason to start")
        self.assertIsNone(rb["started_at"])
        self.assertIsNone(rb["escalation"])
        self.assertEqual(self.notifications(b), [])
        self.assertIn(f"waiting for #{a} (cancelled)", self.ls_line(b))

    def test_a_failed_dependency_leaves_the_ticket_waiting_and_says_so(self):
        a = self.queue("groundwork")
        b = self.queue("on top", depends=a)
        env = {**self.env, "FAKE_WORKER_MODE": "crash"}       # max_crashes is 1 in this config
        self.tick_until(a, ("failed",), env=env)
        for _ in range(2):
            self.cli("tick", env=env)
            time.sleep(0.3)
        rb = self.ticket_row(b)
        self.assertEqual(rb["status"], "queued")
        self.assertIsNone(rb["started_at"], "work whose groundwork failed must not start")
        self.assertEqual(self.notifications(b), [], "the failed dependency is the only red line")
        self.assertIn(f"waiting for #{a} (failed)", self.ls_line(b))

    def test_a_dependency_does_not_hold_up_the_rest_of_the_queue(self):
        self.set_slots(2)
        a = self.queue("groundwork")
        b = self.queue("on top", depends=a)
        c = self.queue("unrelated")
        self.cli("tick")
        self.assertEqual(self.ticket_row(a)["status"], "running")
        self.assertEqual(self.ticket_row(b)["status"], "queued")
        self.assertEqual(self.ticket_row(c)["status"], "running")


class SpecTest(LaneCase):
    def test_the_json_spec_and_the_flags_both_carry_lane_and_depends_on(self):
        a = self.queue("groundwork")
        b = self.queue("from json", lane="web", depends=a)
        rb = self.ticket_row(b)
        self.assertEqual(rb["lane"], "web")
        self.assertEqual(rb["depends_on"], a)

        out = self.cli("add", "--repo", str(self.repo), "--title", "from flags", "--goal", "g",
                       "--done", "it exists", "--lane", "mobile", "--depends", str(a))
        c = int(out.split("#")[1].split()[0])
        self.assertIn("lane mobile", out)
        self.assertIn(f"after #{a}", out)
        rc = self.ticket_row(c)
        self.assertEqual(rc["lane"], "mobile")
        self.assertEqual(rc["depends_on"], a)

        d = self.queue("plain")
        rd = self.ticket_row(d)
        self.assertIsNone(rd["lane"])
        self.assertIsNone(rd["depends_on"])
        self.assertNotIn("lane", self.ls_line(d))
        self.assertNotIn("waiting", self.ls_line(d))

    def test_depends_on_a_ticket_that_does_not_exist_is_refused_at_add_time(self):
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "add", "--repo", str(self.repo),
                            "--title", "orphan", "--goal", "g", "--done", "d", "--depends", "999"],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no such ticket", r.stderr)

    def test_show_names_the_lane_and_the_dependency(self):
        a = self.queue("groundwork")
        b = self.queue("on top", lane="web", depends=a)
        show = self.cli("show", str(b))
        self.assertIn("lane web", show)
        self.assertIn(f"depends on #{a} [queued]", show)


class MigrationTest(LaneCase):
    def test_an_existing_database_gains_the_columns_without_losing_rows(self):
        """The database on the Mac predates both columns; it must migrate in place."""
        self.state.mkdir(parents=True, exist_ok=True)
        old_schema = "\n".join(l for l in db.SCHEMA.splitlines()
                               if not l.strip().startswith(("lane", "depends_on")))
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.executescript(old_schema)
        self.assertNotIn("lane", {r[1] for r in conn.execute("PRAGMA table_info(tickets)")})
        t = time.time()
        conn.execute("INSERT INTO tickets (slug,title,card,repo,base_branch,created_at,updated_at)"
                     " VALUES (?,?,?,?,?,?,?)",
                     ("old-ticket", "an older ticket", json.dumps({"goal": "g"}), str(self.repo),
                      "main", t, t))
        conn.commit()
        conn.close()

        ls = self.cli("ls", "--all")                    # goes through db.connect -> _migrate
        self.assertIn("an older ticket", ls, "the migration must not lose a row")
        row = self.ticket_row(1)
        self.assertIsNone(row["lane"])
        self.assertIsNone(row["depends_on"])

        tid = self.queue("a new one", lane="mobile")    # and the migrated table takes lanes
        self.assertEqual(self.ticket_row(tid)["lane"], "mobile")
        self.assertIn("lane mobile", self.ls_line(tid))
        self.assertIn("an older ticket", self.cli("ls", "--all"))


if __name__ == "__main__":
    unittest.main()
