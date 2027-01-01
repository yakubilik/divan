"""A red check that says it may not be the ticket's is looked at before a worker is sent after it.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase
from ustabasi import red


class RedTest(LoopCase):
    def red_ticket(self, *lines: str, then_green: bool = False) -> int:
        """A ticket whose check prints those lines and fails; `then_green`: only the first time."""
        out = self.tmp / f"red-{len(list(self.tmp.glob('red-*.sh')))}"
        out.write_text("\n".join(lines) + "\n")
        once = f"test -e {out}.seen && exit 0; touch {out}.seen; " if then_green else ""
        check = self.tmp / f"{out.name}.sh"
        check.write_text(f"{once}cat {out}; echo noise >&2; exit 1\n")
        return self.ticket(verify_cmd=f"sh {check}")

    def runs(self, tid: int, stage: str) -> int:
        return len(list((self.state / "runs").glob(f"{tid}-*/r*-{stage}-*/exit.code")))

    def until(self, tid: int, stage: str, n: int = 1, **env) -> str:
        """Tick until that many runs of `stage` are over; the ticket as `show` prints it."""
        for _ in range(15):
            self.tick_and_settle(tid, env={**self.env, **env})
            if self.runs(tid, stage) >= n:
                break
        show = self.cli("show", str(tid), "--events", "60")
        self.assertGreaterEqual(self.runs(tid, stage), n, show)
        return show

    def sql(self, query: str, *args) -> list:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = conn.execute(query, args).fetchall()
        conn.commit()
        conn.close()
        return rows

    def last_prompt(self, tid: int, stage: str) -> str:
        return max((self.state / "runs").glob(f"{tid}-r*-{stage}.prompt"), key=lambda p: p.stat().st_mtime).read_text()

    def test_a_red_of_its_own_goes_to_the_worker_with_all_of_it(self):
        tid = self.red_ticket("RED main api tests/a.py", "RED own api tests/b.py")
        self.until(tid, "worker", 2)
        self.assertEqual(self.runs(tid, "triage"), 0, "nothing to ask: the change is why")
        said = self.last_prompt(tid, "worker")
        self.assertIn("RED own api tests/b.py\nRED main api tests/a.py\n", said)
        self.assertIn("The whole output: ", said)

    def test_a_red_of_the_base_costs_the_ticket_nothing_and_rings_once(self):
        tid = self.red_ticket("RED main api tests/a.py")
        self.until(tid, "verifier", FAKE_RED_VERDICT="main")
        self.assertEqual((self.runs(tid, "triage"), self.runs(tid, "worker")), (1, 1))
        self.assertIn("not a finding against this ticket", self.last_prompt(tid, "verifier"))
        bells = "SELECT text FROM notifications WHERE kind='ci'"
        self.assertEqual(len(self.sql(bells)), 1)
        self.assertIn("api tests/a.py", self.sql(bells)[0][0])
        # the next ticket that meets it asks nobody and rings nobody
        other = self.red_ticket("RED main api tests/a.py")
        self.until(other, "verifier")
        self.assertEqual(self.runs(other, "triage"), 0)
        self.assertEqual(len(self.sql(bells)), 1)

    def test_a_check_that_did_not_get_to_its_end_never_counts_as_passed(self):
        stopped = self.red_ticket("RED main api tests/a.py", "RED unknown pnpm install")
        out = self.tmp / "chained"
        out.write_text("RED main api tests/a.py\n")
        chained = self.ticket(verify_cmd=f"(cat {out}; exit 1) && test -e never")
        for tid in (stopped, chained):
            self.until(tid, "worker", 2, FAKE_RED_VERDICT="main")
            self.assertEqual(self.runs(tid, "verifier"), 0)

    def test_the_machines_red_is_checked_again_and_not_worked_on(self):
        tid = self.red_ticket("RED unknown e2e web", then_green=True)
        show = self.until(tid, "verifier", FAKE_RED_VERDICT="environment")
        self.assertEqual((self.runs(tid, "check"), self.runs(tid, "worker")), (2, 1))
        self.assertIn("seen on the machine: environment", show, "why has to be on the ticket")

    def test_it_is_looked_at_twice_a_round_at_most(self):
        tid = self.red_ticket("RED unknown e2e web")
        self.until(tid, "worker", 2, FAKE_RED_VERDICT="environment")
        self.assertEqual((self.runs(tid, "triage"), self.runs(tid, "check")), (2, 3))

    def test_without_an_answer_it_is_the_workers_as_before(self):
        for verdict in ("crash", "ticket"):
            tid = self.red_ticket("RED unknown e2e web")
            self.until(tid, "worker", 2, FAKE_RED_VERDICT=verdict)
            self.assertEqual(self.notifications(tid, ("blocked", "failed")), [])

    def test_a_test_flaky_again_and_again_is_put_up_for_repair_once(self):
        tid = self.red_ticket("FLAKY api tests/f.py", then_green=True)
        self.cli("ls")
        old = [(1, time.time() - 60), (1, time.time() - 50)]
        for t, ts in old:
            self.sql("INSERT INTO events (ticket_id, ts, kind, msg) VALUES (?,?,'flaky','api tests/f.py')", t + 98, ts)
        self.until(tid, "check")
        self.cli("tick")
        said = self.sql("SELECT text FROM notifications WHERE kind='flaky'")
        self.assertEqual(len(said), 1)
        self.assertIn("api tests/f.py", said[0][0])

    def test_a_queue_that_does_not_move_wakes_hermes_once(self):
        tid = self.ticket()
        self.sql("UPDATE events SET ts=ts-9000")
        # a full house: the ticket could run and nothing starts it
        self._cfg(slots=0)
        for _ in range(2):
            self.cli("tick")
        said = self.sql("SELECT text FROM notifications WHERE kind='jam'")
        self.assertEqual(len(said), 1)
        self.assertIn(f"#{tid}", said[0][0])

    def test_tickets_that_wait_for_a_usage_window_are_no_jam(self):
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.tmp / "acct-a")},
                                   {"name": "p", "dir": str(self.tmp / "acct-p"), "pinned_only": True}])
        self.ticket()                               # on the shared account, held by the pause
        self.ticket(account="p")                    # pinned to an account that is limited
        self.pause_queue(4 * 3600)
        self.limit_account("a", 4 * 3600)
        self.limit_account("p", 4 * 3600)
        self.sql("UPDATE events SET ts=ts-9000")
        for _ in range(2):
            self.cli("tick")
        self.assertEqual(self.sql("SELECT text FROM notifications WHERE kind='jam'"), [])


class WaitedTest(unittest.TestCase):
    def test_a_wait_counts_once_and_only_from_the_moment_asked_about(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "turn-1").write_text("100 200")
            (Path(d) / "turn-2").write_text("150 260")
            (Path(d) / "turn-3").write_text("half")
            self.assertEqual(red.waited(Path(d)), 160)
            self.assertEqual(red.waited(Path(d), 190), 70)
        self.assertEqual(red.waited(None), 0)


if __name__ == "__main__":
    unittest.main()
