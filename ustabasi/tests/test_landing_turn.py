"""One landing at a time per repo: a verified ticket waits while another one is in its base check.

17 Dec 2026: #228 passed its base check three times and #231 three times, and each time the
base had moved because a ticket beside it landed meanwhile, so the 30-60 minute check started
over (or the merge conflicted in the migrations test, which every such ticket edits). Several
tickets of one repo finish together, so they kept invalidating each other. Now the ticket whose
base check is queued or running holds the turn; the others wait in the merge stage ("waits for
#N to land" in `ls`) and the oldest goes when it has landed, failed or been cancelled.

The loop cases run the whole supervisor with the fake `claude` (tests/fakebin), one tick at a
time; #a's base check blocks until the case releases it. The matrix case asks `landing_wait`
about rows built by hand.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import supervisor  # noqa: E402


class LandingCase(LoopCase):
    def setUp(self):
        super().setUp()
        self._cfg(slots=2, stale_minutes=60)    # a held worker is quiet, and 0 would call it stuck
        self.release = self.tmp / "release"
        self.red = self.tmp / "red"             # exists once released: the blocked check then fails
        self.red.unlink(missing_ok=True)
        self.hold_b = self.tmp / "hold-b"
        self.hold_c = self.tmp / "hold-c"

    def tearDown(self):
        # a held worker or check is let go, so a failed case leaves nothing running
        for f in (self.release, self.hold_b, self.hold_c):
            f.write_text("go\n")
        time.sleep(0.5)
        super().tearDown()

    def add(self, path: str, blocks: bool = False, hold: Path | None = None) -> int:
        """A ticket that adds `path`. With `blocks` its check is instant on the branch as cut
        and waits for `release` once OTHER.md is in the tree, which only its base check sees,
        then fails if `red` exists."""
        check = (f"test -f {path} && {{ test ! -f OTHER.md || "
                 f"{{ while [ ! -f {self.release} ]; do sleep 0.2; done; test ! -f {self.red}; }}; }}") if blocks \
            else f"test -f {path}"
        return self.ticket(goal=f"add {path} FAKE_FILE={path}" + (f" FAKE_HOLD={hold}" if hold else ""),
                           done_criteria=[f"{path} exists"], verify_cmd=check)

    def tick_until(self, what: str, cond, ticks: int = 80) -> None:
        for _ in range(ticks):
            self.cli("tick")
            if cond():
                return
            time.sleep(0.25)
        self.fail(f"never reached: {what}\n{self.cli('ls', '--all')}")

    def base_checking(self, tid: int) -> bool:
        r = self.ticket_row(tid)
        return bool(r["base_check_round"]) and r["base_check_round"] == r["round"] \
            and r["status"] in ("queued", "running") and r["stage"] == "check"

    def ls_line(self, tid: int) -> str:
        for line in self.cli("ls", "--all").splitlines():
            if f"#{tid} " in line:
                return line
        self.fail(f"#{tid} is not on the ls output")

    def check_runs(self, tid: int) -> int:
        return len(list((self.state / "runs").glob(f"{tid}-*/r*-check-*")))

    def event_ids(self, tid: int, like: str) -> list[int]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        try:
            return [r[0] for r in conn.execute(
                "SELECT id FROM events WHERE ticket_id=? AND msg LIKE ? ORDER BY id", (tid, like))]
        finally:
            conn.close()

    def in_base_check(self, a: int) -> None:
        """Main moves on behind #a (a human ships OTHER.md), so #a's verified work needs a base
        check, and that check is running and blocked."""
        self.commit_on_base(a, "OTHER.md", "someone else shipped this\n", "unrelated work on main")
        self.tick_until("#a in its base check", lambda: self.base_checking(a) and
                        self.ticket_row(a)["status"] == "running")


class LandingTurnTest(LandingCase):
    def test_a_verified_ticket_waits_while_another_is_in_its_base_check_and_goes_after_it_lands(self):
        a, b = self.add("a.txt", blocks=True), self.add("b.txt", hold=self.hold_b)
        self.in_base_check(a)
        self.hold_b.write_text("go\n")
        self.tick_until("#b through its verifier",
                        lambda: self.ticket_row(b)["stage"] == "merge" or self.base_checking(b))
        show = self.cli("show", str(b), "--events", "100")

        # one base check at a time: #b did not merge main in or start a check of its own
        rb = self.ticket_row(b)
        self.assertEqual((rb["status"], rb["stage"], rb["base_check_round"]), ("queued", "merge", 0), show)
        self.assertTrue(self.base_checking(a))
        self.assertIn(f"waits for #{a} to land", self.ls_line(b))
        self.assertNotIn("merge held", show)
        for _ in range(3):                      # asked again every tick, said once
            self.cli("tick")
        self.assertEqual(self.ticket_row(b)["base_check_round"], 0)
        self.assertEqual(len(self.event_ids(b, f"waits for #{a} to land%")), 1)

        # #a lands, and then #b goes: base merged in, one check of its own, landed
        self.release.write_text("go\n")
        self.tick_until("#a landed", lambda: self.ticket_row(a)["status"] == "done")
        self.assertTrue((self.repo / "a.txt").exists())
        self.tick_until("#b landed", lambda: self.ticket_row(b)["status"] == "done")
        show = self.cli("show", str(b), "--events", "100")
        self.assertTrue((self.repo / "b.txt").exists())
        self.assertTrue((self.repo / "OTHER.md").exists())
        self.assertLess(self.event_ids(a, "merged into main (%")[0], self.event_ids(b, "merge held%")[0], show)
        self.assertEqual(self.ticket_row(b)["base_check_round"], 0)
        # the check on the branch and one on the base that already had #a: not a third one, the
        # check that used to be thrown away because #a landed under it
        self.assertEqual(self.check_runs(b), 2, show)
        self.assertEqual(self.check_runs(a), 2)

    def test_a_ticket_that_needs_no_base_check_waits_too_and_a_cancelled_landing_hands_it_the_turn(self):
        a = self.add("a.txt", blocks=True)
        self.in_base_check(a)
        before = self.base_sha()
        b = self.add("b.txt")                   # cut from a main that has OTHER.md: nothing to merge in
        self.tick_until("#b through its verifier", lambda: self.ticket_row(b)["stage"] == "merge"
                        or self.ticket_row(b)["status"] == "done")
        # landing it now would move main under #a's base check
        self.assertEqual(self.ticket_row(b)["status"], "queued", self.cli("show", str(b), "--events", "100"))
        self.assertEqual(before, self.base_sha())
        self.assertIn(f"waits for #{a} to land", self.ls_line(b))

        self.cli("cancel", str(a))
        self.tick_until("#b landed", lambda: self.ticket_row(b)["status"] == "done")
        self.assertTrue((self.repo / "b.txt").exists())
        self.assertEqual(self.ticket_row(a)["status"], "cancelled")
        self.assertEqual(self.check_runs(b), 1)
        # it waited for another ticket, not for the network or the checkout, and is told once
        done = self.notifications(b, ("done",))
        self.assertEqual(len(done), 1)
        self.assertNotIn("⏳", done[0]["text"])


    def test_a_base_check_that_goes_red_hands_the_turn_to_the_waiting_ticket(self):
        a, b = self.add("a.txt", blocks=True), self.add("b.txt", hold=self.hold_b)
        self.in_base_check(a)
        self.hold_b.write_text("go\n")
        self.tick_until("#b waiting", lambda: self.ticket_row(b)["stage"] == "merge")
        self.assertIn(f"waits for #{a} to land", self.ls_line(b))
        self.red.write_text("red\n")
        self.release.write_text("go\n")
        self.tick_until("#b landed", lambda: self.ticket_row(b)["status"] == "done")
        self.assertIn("broke the check", self.cli("show", str(a), "--events", "100"))
        self.assertNotEqual(self.ticket_row(a)["status"], "done")
        self.assertFalse((self.repo / "a.txt").exists())

    def test_waiting_tickets_go_oldest_first_one_at_a_time(self):
        self._cfg(slots=3, stale_minutes=60)
        a, b = self.add("a.txt", blocks=True), self.add("b.txt", blocks=True, hold=self.hold_b)
        c = self.add("c.txt", hold=self.hold_c)
        self.in_base_check(a)
        self.hold_b.write_text("go\n")
        self.hold_c.write_text("go\n")
        self.tick_until("#b and #c waiting", lambda: all(self.ticket_row(t)["stage"] == "merge" for t in (b, c)))
        self.cli("cancel", str(a))
        # the older one takes the turn and its base check blocks; the other waits for it, not for #a
        self.tick_until("#b in its base check", lambda: self.base_checking(b))
        self.cli("tick")
        self.assertEqual(self.ticket_row(c)["stage"], "merge")
        self.assertIn(f"waits for #{b} to land", self.ls_line(c))
        self.release.write_text("go\n")
        self.tick_until("#c landed", lambda: self.ticket_row(c)["status"] == "done")
        self.assertEqual(self.ticket_row(b)["status"], "done")
        self.assertLess(self.event_ids(b, "merged into main (%")[0], self.event_ids(c, "merged into main (%")[0])


class LandingMatrixTest(LandingCase):
    """Who holds the turn, asked of rows built by hand: nothing runs."""

    def setUp(self):
        super().setUp()
        self.waiter = self.ticket()
        self.holder = self.ticket()
        self.sql("UPDATE tickets SET status='queued', stage='check', round=2, base_check_round=2 WHERE id=?",
                 self.holder)
        self.sql("UPDATE tickets SET worktree='/somewhere/wt' WHERE id IN (?,?)", self.waiter, self.holder)

    def sql(self, q: str, *args) -> None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute(q, args)
        conn.commit()
        conn.close()

    def wait_of(self, tid: int) -> str | None:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        try:
            return supervisor.landing_wait(conn, conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone())
        finally:
            conn.close()

    def test_only_a_live_base_check_of_the_same_repo_and_base_holds_the_turn(self):
        self.assertEqual(self.wait_of(self.waiter), f"waits for #{self.holder} to land")
        self.assertIsNone(self.wait_of(self.holder), "the ticket in its base check is the one landing")
        for status in ("running", "queued"):
            self.sql("UPDATE tickets SET status=? WHERE id=?", status, self.holder)
            self.assertIsNotNone(self.wait_of(self.waiter), status)
        # it failed, was cancelled or gave up, or is no longer in its base check: nobody waits
        for status in ("blocked", "failed", "cancelled", "done"):
            self.sql("UPDATE tickets SET status=? WHERE id=?", status, self.holder)
            self.assertIsNone(self.wait_of(self.waiter), status)
        self.sql("UPDATE tickets SET status='queued', stage='worker' WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter), "a restarted ticket's old base_check_round holds nothing")
        self.sql("UPDATE tickets SET stage='check', base_check_round=0 WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter))
        # another repo or another base is not landing on the same thing
        self.sql("UPDATE tickets SET base_check_round=2 WHERE id=?", self.holder)
        self.sql("UPDATE tickets SET repo='/somewhere/else' WHERE id=?", self.waiter)
        self.assertIsNone(self.wait_of(self.waiter))
        self.sql("UPDATE tickets SET repo=(SELECT repo FROM tickets WHERE id=?), base_branch='develop' WHERE id=?",
                 self.holder, self.waiter)
        self.assertIsNone(self.wait_of(self.waiter))

    def test_a_ticket_whose_landing_is_deferred_still_holds_the_turn_and_never_waits(self):
        """Its base check passed (base_check_round is 0 again) and the checkout was busy, or the
        network gone: it lands before anybody starts a check that its landing would invalidate."""
        self.sql("UPDATE tickets SET stage='merge', base_check_round=0, merge_wait_since=? WHERE id=?",
                 time.time(), self.holder)
        self.assertEqual(self.wait_of(self.waiter), f"waits for #{self.holder} to land")
        self.assertIsNone(self.wait_of(self.holder))
        self.sql("UPDATE tickets SET merge_wait_since=NULL WHERE id=?", self.holder)     # the network
        self.assertIsNotNone(self.wait_of(self.waiter))
        # a checkout that stays busy past its window blocks the ticket, and it can stay so for
        # days (test_held_checkout): the tickets behind it do not wait for it
        self.sql("UPDATE tickets SET status='blocked', checkout_held=1, escalation=? WHERE id=?",
                 supervisor.MERGE_ESCALATION_HEAD + ", the checkout is busy", self.holder)
        self.assertIsNone(self.wait_of(self.waiter))
        self.assertIsNone(self.wait_of(self.holder))
        self.sql("UPDATE tickets SET status='blocked', checkout_held=NULL WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter), "blocked for any other reason holds nothing")

    def test_a_ticket_in_its_merge_only_round_holds_the_turn(self):
        """The round that resolves a conflict is followed by a check on the resolution, and a
        landing under it undoes both: #228 on 17 Dec lost its merge-only round that way."""
        for status, stage in (("running", "worker"), ("queued", "worker"), ("queued", "check"), ("running", "check")):
            self.sql("UPDATE tickets SET status=?, stage=?, round=3, merge_round=3, base_check_round=0 WHERE id=?",
                     status, stage, self.holder)
            self.assertEqual(self.wait_of(self.waiter), f"waits for #{self.holder} to land", (status, stage))
            self.assertIsNone(self.wait_of(self.holder), (status, stage))
        self.sql("UPDATE tickets SET merge_round=0 WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter))

    def test_only_a_queued_holder_is_discounted_for_what_stops_it_starting(self):
        self.sql("UPDATE tickets SET lane='ios' WHERE id IN (?,?)", self.waiter, self.holder)
        self.sql("UPDATE tickets SET status='running', started_at=1 WHERE id IN (?,?)", self.waiter, self.holder)
        self.assertEqual(self.wait_of(self.waiter), f"waits for #{self.holder} to land",
                         "a running base check is under way whatever its lane says")
        self.sql("UPDATE tickets SET status='queued' WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter), "queued behind a lane mate that runs: it cannot start")

    def test_waiters_go_in_queue_order_and_a_fresh_ticket_does_not_overtake_an_older_one(self):
        old, fresh = self.waiter, self.holder
        self.sql("UPDATE tickets SET status='failed' WHERE id=?", fresh)        # nobody is landing
        self.sql("UPDATE tickets SET status='queued', stage='merge', started_at=1 WHERE id=?", old)
        self.mark_waiting(old)
        self.sql("UPDATE tickets SET status='queued', stage='verifier', base_check_round=0 WHERE id=?", fresh)
        self.assertEqual(self.wait_of(fresh), f"waits for #{old} to land")
        self.assertIsNone(self.wait_of(old), "the older one is first in line")
        # by priority, as the queue orders them: a ticket ahead in the queue is not held back
        self.sql("UPDATE tickets SET priority=1 WHERE id=?", fresh)
        self.assertIsNone(self.wait_of(fresh))
        self.sql("UPDATE tickets SET stage='merge' WHERE id=?", fresh)
        self.mark_waiting(fresh)
        self.assertEqual(self.wait_of(old), f"waits for #{fresh} to land")
        # a waiter that was cancelled is not in line
        self.sql("UPDATE tickets SET status='cancelled' WHERE id=?", fresh)
        self.assertIsNone(self.wait_of(old))

    def test_a_restarted_ticket_is_not_in_a_base_check_any_more(self):
        self.sql("UPDATE tickets SET status='cancelled' WHERE id=?", self.holder)
        self.cli("restart", str(self.holder))
        row = self.ticket_row(self.holder)
        self.assertEqual((row["stage"], row["base_check_round"]), ("worker", 0))

    def test_a_ticket_without_a_worktree_cannot_land_so_nobody_waits_for_it(self):
        """`ustabasi clean` empties the column; its merge then fails every tick for good."""
        self.assertIsNotNone(self.wait_of(self.waiter))
        self.sql("UPDATE tickets SET worktree=NULL WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter))
        # not as a deferred landing, and not as a waiter ahead in line either
        self.sql("UPDATE tickets SET stage='merge', merge_wait_since=1 WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter))
        self.mark_waiting(self.holder)
        self.sql("UPDATE tickets SET priority=0 WHERE id=?", self.holder)
        self.assertIsNone(self.wait_of(self.waiter))

    def test_a_ticket_waiting_to_land_is_not_cleaned_away_under_its_merge(self):
        self.sql("UPDATE tickets SET status='queued', stage='merge' WHERE id=?", self.waiter)
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "clean", str(self.waiter)], cwd=ROOT,
                           env=self.env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("merge stage", r.stderr)
        self.assertEqual(self.ticket_row(self.waiter)["worktree"], "/somewhere/wt")

    def test_a_finished_ticket_whose_worktree_is_gone_is_told_as_a_failed_merge_not_an_error_every_tick(self):
        self.sql("UPDATE tickets SET status='failed' WHERE id=?", self.holder)          # nobody is landing
        self.sql("UPDATE tickets SET status='running', stage='verifier', worktree=NULL WHERE id=?", self.waiter)
        code = ("from ustabasi import config, db, supervisor\n"
                "with db.tx() as conn:\n"
                f"    supervisor._finish_done(conn, db.get(conn, {self.waiter}), config.load(), {{}})\n")
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        # an ordinary failed merge: a merge-only round, which cuts the worktree again, or the
        # owner; not `done`, and no TypeError for `_retry_merges` to log on every tick
        self.assertIn(self.ticket_row(self.waiter)["status"], ("queued", "blocked"))
        self.assertEqual(len(self.event_ids(self.waiter, "merge failed%")), 1)
        self.assertEqual(self.event_ids(self.waiter, "TypeError%"), [])

    def mark_waiting(self, tid: int) -> None:
        self.sql("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)",
                 f"landing_wait:{tid}", "waits for #99 to land")

    def test_a_holder_that_cannot_start_holds_nothing_so_two_tickets_never_wait_for_each_other(self):
        """The holder's lane is in flight with an earlier ticket, which is the one waiting."""
        self.sql("UPDATE tickets SET lane='ios' WHERE id IN (?,?)", self.waiter, self.holder)
        self.sql("UPDATE tickets SET status='queued', stage='merge', started_at=1 WHERE id=?", self.waiter)
        self.mark_waiting(self.waiter)
        self.assertIsNone(self.wait_of(self.waiter))
        self.sql("UPDATE tickets SET lane=NULL WHERE id=?", self.holder)
        self.assertIsNotNone(self.wait_of(self.waiter))


if __name__ == "__main__":
    unittest.main()
