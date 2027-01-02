"""A usage limit has to be reported in a form a person can act on.

Two windows come back from `claude -p` and they behave nothing alike: the five-hour one is
worth waiting out, the weekly one parks an account for days. Both used to be printed as a
bare %H:%M. On 29 Sep 2026 a `seven_day` rejection parked an account until 1 October and
`ls` said "limited until 15:02" — off a phone that is this afternoon, not the day after
tomorrow — while the queue pause announced the same bare time.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import re
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import notify  # noqa: E402

DAY = 24 * 3600


class WhenTest(unittest.TestCase):
    """`notify.when`: the date appears exactly when it changes the meaning."""

    def setUp(self):
        # midday, so neither case is one of those that happens to straddle midnight
        self.now = time.mktime(time.strptime("2026-09-29 12:00", "%Y-%m-%d %H:%M"))

    def test_today_is_just_a_clock_time(self):
        self.assertEqual(notify.when(self.now + 3 * 3600, self.now), "15:00")

    def test_another_day_carries_its_date(self):
        self.assertEqual(notify.when(self.now + 2 * DAY + 3 * 3600, self.now), "01.10 15:00")

    def test_tomorrow_early_is_not_mistaken_for_today(self):
        """The failure in the field: 10:02 two days out read like ten hours away."""
        self.assertEqual(notify.when(self.now + 22 * 3600, self.now), "30.09 10:00")


class WeeklyLimitTest(LoopCase):
    """A weekly rejection must not read like a five-hour one."""

    def test_a_weekly_limit_says_so_and_carries_its_date(self):
        tid = self.ticket()
        reset = int(time.time()) + 2 * DAY
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_TYPE": "seven_day",
               "FAKE_RESETS_AT": str(reset)}
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)

        dated = notify.when(reset + 120)
        self.assertIn(".", dated, "a reset two days out must be formatted with its date")
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("weekly limit", show, show)
        self.assertIn(dated, show, "the event prints a bare time for a two-day window")
        self.assertIn(dated, self.cli("ls", "--all"))
        texts = " ".join(n["text"] for n in self.notifications(tid, ("limit",)))
        self.assertIn("weekly limit", texts, texts)
        self.assertIn(dated, texts)
        self.cli("resume")

    def test_a_five_hour_limit_is_named_as_one(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real",
               "FAKE_RESETS_AT": str(int(time.time()) + 40 * 60)}
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        self.assertIn("session limit", self.cli("show", str(tid), "--events", "100"))
        self.cli("resume")


class PauseEtaTest(LoopCase):
    """What the pause announces and what the queue honours must be the same instant."""

    def test_the_announced_pause_is_the_pause_that_is_kept(self):
        tid = self.ticket()
        reset = int(time.time()) + 2 * DAY
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_TYPE": "seven_day",
               "FAKE_RESETS_AT": str(reset)}
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)

        announced = [n["text"] for n in self.notifications(tid, ("limit",))]
        self.assertTrue(announced, "a paused queue told nobody")
        said = re.search(r"(\d{2}\.\d{2} \d{2}:\d{2}|\d{2}:\d{2})", announced[-1])
        self.assertTrue(said, announced[-1])
        self.assertEqual(said.group(1), notify.when(reset + 120),
                         "the queue announced a time other than the reset it recorded")

        # and it is kept: while the pause stands nothing starts, whatever else is queued
        runs_before = self.finished_runs(tid)
        self.cli("tick", env=env)
        self.cli("tick", env=env)
        self.assertEqual(self.finished_runs(tid), runs_before,
                         "a run started inside the window the queue said it would wait out")
        self.assertIn("PAUSED", self.cli("ls"))
        self.cli("resume")
        self.assertNotIn("PAUSED", self.cli("ls"))


class OneAccountTest(LoopCase):
    """An account that is limited or signed out holds the tickets bound to it, those pinned to
    it and the one waiting out its short window, and no other: the rest of the queue runs on
    the accounts that are free."""

    def setUp(self):
        super().setUp()
        self._cfg(auth_second_try_seconds=0,
                  claude_accounts=[{"name": "a", "dir": str(self.tmp / "acct-a")},
                                   {"name": "b", "dir": str(self.tmp / "acct-b")}])

    def account_of(self, tid: int) -> str:
        return self.last_run_cmd(tid, "worker")["env"]["USTABASI_ACCOUNT"]

    def assert_the_rest_runs_on_b(self, held: int, env=None) -> None:
        other = self.ticket()
        self.cli("tick", env=env)
        self.assertNotIn("PAUSED", self.cli("ls"))
        self.assertIn("[queued", self.status(held))
        self.assertIn("[running", self.status(other))
        self.assertEqual(self.account_of(other), "b")
        self.wait_for_run_to_end(other, "worker")

    def test_a_pinned_ticket_waits_for_its_limited_account_and_the_others_start(self):
        pinned = self.ticket(account="a")
        self.limit_account("a")
        self.assert_the_rest_runs_on_b(pinned)
        self.assertFalse(list((self.state / "runs").glob(f"{pinned}-*/r*-worker-*")), "the pinned one never ran")

    def test_a_limit_hit_by_a_pinned_ticket_pauses_nothing_else(self):
        pinned = self.ticket(account="a")
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
               "FAKE_RESETS_AT": str(int(time.time()) + 3 * 3600)}
        self.tick_and_settle(pinned, env=env)
        self.cli("tick", env=env)
        self.assertIn("pinned to it", self.cli("show", str(pinned), "--events", "50"))
        self.assert_the_rest_runs_on_b(pinned, env)

    def test_a_short_window_is_waited_out_by_its_own_ticket_alone(self):
        tid = self.ticket()
        reset = int(time.time()) + 10 * 60
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
               "FAKE_RESETS_AT": str(reset)}
        self.tick_and_settle(tid, env=env)
        self.cli("tick", env=env)
        self.assertIn("waiting it out", self.cli("show", str(tid), "--events", "50"))
        self.assertAlmostEqual(self.ticket_row(tid)["wake_at"], reset + 120, delta=5)
        self.assert_the_rest_runs_on_b(tid, env)

    def test_a_pinned_ticket_whose_account_signed_out_pauses_nothing_else(self):
        pinned = self.ticket(account="a")
        env = {**self.env, "FAKE_WORKER_MODE": "signed_out", "FAKE_LIMIT_ACCOUNT": "a"}
        self.tick_and_settle(pinned, env=env)
        self.cli("tick", env=env)
        self.assertIn("pinned to it and waits", self.cli("show", str(pinned), "--events", "50"))
        self.assert_the_rest_runs_on_b(pinned, env)


class OneSharedAccountTest(LoopCase):
    """One account the unpinned tickets share (a) beside one kept for the tickets pinned to it
    (p, `pinned_only`): a limit on a holds the unpinned tickets, and the pinned one still runs."""

    def setUp(self):
        super().setUp()
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.tmp / "acct-a")},
                                   {"name": "p", "dir": str(self.tmp / "acct-p"), "pinned_only": True}])

    def assert_only_the_pinned_one_runs(self, unpinned: int, pinned: int, env=None) -> None:
        self.cli("tick", env=env)
        self.assertIn("PAUSED", self.cli("ls"))
        self.assertIn("[queued", self.status(unpinned))
        self.assertIn("[running", self.status(pinned))
        self.assertEqual(self.last_run_cmd(pinned, "worker")["env"]["USTABASI_ACCOUNT"], "p")
        self.wait_for_run_to_end(pinned, "worker")

    def test_a_short_window_on_the_shared_account_leaves_a_pinned_ticket_running(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
               "FAKE_RESETS_AT": str(int(time.time()) + 10 * 60)}
        self.tick_and_settle(tid, env=env)
        pinned = self.ticket(account="p")
        self.assert_only_the_pinned_one_runs(tid, pinned, env)
        self.assertIn("waiting it out", self.cli("show", str(tid), "--events", "50"))

    def test_an_unpinned_ticket_with_no_account_does_not_hold_the_pinned_one_behind_it(self):
        tid = self.ticket()
        pinned = self.ticket(account="p")
        self.limit_account("a")
        self.assert_only_the_pinned_one_runs(tid, pinned)
        self.assertFalse(list((self.state / "runs").glob(f"{tid}-*/r*-worker-*")), "the unpinned one ran")


class SignedOutTest(LoopCase):
    """An account that cannot sign in is the account's problem, not the ticket's.

    4 Oct 2026: the main account's OAuth session expired; every run died in thirty seconds
    with "Failed to authenticate", was counted as a crash, and three tickets went red in
    ninety seconds while the second account was free.
    """

    def setUp(self):
        super().setUp()
        self._cfg(auth_second_try_seconds=0.5)

    def test_a_signed_out_account_hands_the_ticket_to_the_next_one(self):
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.tmp / "acct-a")},
                                   {"name": "b", "dir": str(self.tmp / "acct-b")}])
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "signed_out", "FAKE_LIMIT_ACCOUNT": "a"}
        self.run_until(tid, ["[done", "[failed", "[blocked"], env=env)
        self.assertIn("[done", self.status(tid))
        self.assertIn("switching to b", self.cli("show", str(tid), "--events", "100"))
        self.assertEqual(len(self.notifications(tid, ("auth",))), 1)
        self.assertIn("a signed out", self.cli("ls", "--all"))

    def test_one_failed_sign_in_tries_the_same_account_again_without_a_message(self):
        """5 Nov 2026: three "/login needed" pushes for an account that worked in Divan minutes later."""
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.tmp / "acct-a")},
                                   {"name": "b", "dir": str(self.tmp / "acct-b")}])
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "signed_out_once", "FAKE_MARK": str(self.tmp / "mark")}
        self.run_until(tid, ["[done", "[failed", "[blocked"], env=env)
        self.assertIn("[done", self.status(tid))
        events = self.cli("show", str(tid), "--events", "100")
        self.assertIn("trying it once more", events)
        self.assertNotIn("switching to b", events)
        self.assertEqual(self.notifications(tid, ("auth",)), [], "no /login message for one blip")
        self.assertNotIn("signed out", self.cli("ls", "--all"))

    def test_with_no_account_left_the_queue_waits_instead_of_failing(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "signed_out"}
        for _ in range(3):
            self.cli("tick", env=env)
            time.sleep(0.8)
            self.cli("tick", env=env)
            self.cli("resume")          # skip the retry wait: the next tick signs in again
        self.assertIn("[queued", self.status(tid))
        self.assertEqual(self.ticket_row(tid)["crashes"], 0)
        self.assertEqual(len(self.notifications(tid, ("auth",))), 1, "one outage, one message")

        # somebody ran /login: the next clean run closes the outage
        self.run_until(tid, ["[done", "[failed", "[blocked"])
        self.assertIn("[done", self.status(tid))
        self.assertIn("signs in again", self.cli("show", str(tid), "--events", "100"))
        self.assertNotIn("signed out", self.cli("ls", "--all"))

    def test_a_sign_in_divan_saw_after_the_outage_ends_it(self):
        """5-6 Nov 2026: `ls` said "main needs /login" for 35 h while chats ran on it."""
        import sqlite3
        dv = self.tmp / "divan.sqlite"
        conn = sqlite3.connect(dv)
        conn.execute("CREATE TABLE limits (account_key TEXT, window TEXT, payload TEXT, at REAL)")
        conn.execute("INSERT INTO limits VALUES (?, 'five_hour', '{}', ?)", (self.acct.name, time.time() - 600))
        conn.commit()
        self._cfg(divan_db=str(dv))
        self.cli("tick")            # the queue's database exists from the first pass on
        state = sqlite3.connect(self.state / "ustabasi.db")
        state.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('auth_lost:a', ?)", (str(time.time() - 60),))
        state.commit()
        state.close()

        self.cli("tick")
        self.assertIn("a signed out", self.cli("ls", "--all"), "a reading from before the outage proves nothing")

        conn.execute("UPDATE limits SET at=?", (time.time(),))
        conn.commit()
        conn.close()
        self.cli("tick")
        self.assertNotIn("signed out", self.cli("ls", "--all"))

    def test_claude_account_near_limit_in_divan_db_is_skipped_before_starting(self):
        """A Claude account whose active Divan usage window is rejected or >= threshold
        is skipped before starting a ticket, picking the next healthy account instead."""
        import json as _json
        import sqlite3

        acct_a = self.tmp / "acct-a"
        acct_b = self.tmp / "acct-b"
        acct_a.mkdir(exist_ok=True)
        acct_b.mkdir(exist_ok=True)
        dv = self.tmp / "divan-preflight.sqlite"
        conn = sqlite3.connect(dv)
        conn.execute("CREATE TABLE limits (account_key TEXT, window TEXT, payload TEXT, at REAL)")
        now = time.time()
        # Account a is at 92% on five_hour (above 0.90 threshold) and resets in 1h -> skip
        conn.execute(
            "INSERT INTO limits VALUES (?, 'five_hour', ?, ?)",
            (acct_a.name, _json.dumps({"status": "allowed_warning", "utilization": 0.92, "resets_at": now + 3600}), now),
        )
        # Account b is at 40% on five_hour and its old rejected row already reset -> usable
        conn.execute(
            "INSERT INTO limits VALUES (?, 'five_hour', ?, ?)",
            (acct_b.name, _json.dumps({"status": "allowed", "utilization": 0.40, "resets_at": now + 3600}), now),
        )
        conn.execute(
            "INSERT INTO limits VALUES (?, 'seven_day', ?, ?)",
            (acct_b.name, _json.dumps({"status": "rejected", "utilization": 1.0, "resets_at": now - 60}), now - 120),
        )
        conn.commit()
        conn.close()

        self._cfg(
            claude_accounts=[{"name": "a", "dir": str(acct_a)}, {"name": "b", "dir": str(acct_b)}],
            divan_db=str(dv),
            claude_limit_threshold=0.90,
        )
        tid = self.ticket()
        self.run_until(tid, ["[done", "[failed", "[blocked"])
        self.assertIn("[done", self.status(tid))
        events = self.cli("show", str(tid), "--events", "100")
        self.assertIn("account b", events)
        self.assertNotIn("account a", events)


class PinnedAccountLimitTest(LoopCase):
    """An account at its limit stops only the tickets bound to it."""

    def _pinned_ticket(self, title: str, account: str | None, file_name: str) -> int:
        import json as _json
        card = {
            "goal": f"FAKE_FILE={file_name}",
            "done_criteria": [f"{file_name} exists"],
            "verify_cmd": f"test -f {file_name}",
        }
        if account:
            card["account"] = account
        spec = {"title": title, "repo": str(self.repo), "base_branch": "main", "card": card}
        p = self.tmp / f"spec-{file_name}.json"
        p.write_text(_json.dumps(spec))
        return int(self.cli("add", "--json", str(p)).split("#")[1].split()[0])

    def test_one_account_at_its_limit_stops_only_the_tickets_bound_to_it(self):
        acct_a = self.tmp / "acct-a"
        acct_b = self.tmp / "acct-b"
        acct_c = self.tmp / "acct-c"
        for d in (acct_a, acct_b, acct_c):
            self.install_hermes(d)
        self._cfg(
            slots=1,
            claude_accounts=[
                {"name": "a", "dir": str(acct_a)},
                {"name": "b", "dir": str(acct_b)},
                {"name": "c", "dir": str(acct_c), "pinned_only": True},
            ],
        )
        bound_a1 = self._pinned_ticket("bound to a first", "a", "a1.txt")
        bound_a2 = self._pinned_ticket("bound to a second", "a", "a2.txt")
        unbound = self._pinned_ticket("unbound ticket", None, "free.txt")
        bound_c = self._pinned_ticket("bound to c", "c", "c.txt")

        # Even a short limit window (8 min <= limit_wait_minutes) on `a` must not pause the queue
        # or hold back unbound tickets or tickets bound to `c`.
        env = {
            **self.env,
            "FAKE_WORKER_MODE": "limit_real",
            "FAKE_LIMIT_ACCOUNT": "a",
            "FAKE_RESETS_AT": str(int(time.time()) + 8 * 60),
        }
        self.cli("tick", env=env)
        self.wait_for_run_to_end(bound_a1, "worker")
        self.cli("tick", env=env)

        self.assertNotIn("PAUSED", self.cli("ls"))
        self.assertIn("[queued", self.status(bound_a1))
        self.assertIn("[queued", self.status(bound_a2))

        self.run_until(unbound, ["[done", "[failed", "[blocked"], ticks=30, env=env)
        self.run_until(bound_c, ["[done", "[failed", "[blocked"], ticks=30, env=env)
        self.assertIn("[done", self.status(unbound), self.cli("show", str(unbound), "--events", "100"))
        self.assertIn("[done", self.status(bound_c), self.cli("show", str(bound_c), "--events", "100"))
        # Both tickets bound to `a` stayed waiting for `a` the entire time.
        self.assertEqual(self.ticket_row(bound_a1)["status"], "queued")
        self.assertEqual(self.ticket_row(bound_a2)["status"], "queued")
        self.assertEqual(self.finished_runs(bound_a2), 0)

        # Even if `b` also hits a short limit window on an unbound ticket (pausing the shared pool),
        # a ticket bound to free `c` still runs to completion while tickets on `a`/`b` wait.
        unbound2 = self._pinned_ticket("second unbound ticket", None, "free2.txt")
        bound_c2 = self._pinned_ticket("second bound to c", "c", "c2.txt")
        env_b = {
            **self.env,
            "FAKE_WORKER_MODE": "limit_real",
            "FAKE_LIMIT_ACCOUNT": "b",
            "FAKE_RESETS_AT": str(int(time.time()) + 8 * 60),
        }
        self.cli("tick", env=env_b)
        self.wait_for_run_to_end(unbound2, "worker")
        self.cli("tick", env=env_b)
        self.assertIn("PAUSED", self.cli("ls"))
        self.run_until(bound_c2, ["[done", "[failed", "[blocked"], ticks=30, env=env_b)
        self.assertIn("[done", self.status(bound_c2), self.cli("show", str(bound_c2), "--events", "100"))
        self.assertEqual(self.ticket_row(unbound2)["status"], "queued")
        self.assertEqual(self.ticket_row(bound_a1)["status"], "queued")


class SharedClaudeLimitTableTest(unittest.TestCase):
    def test_shared_plan_window_and_overage_cases(self):
        import json as _json
        import shutil
        import sqlite3
        import tempfile
        from ustabasi import db, supervisor

        sys.path.insert(0, str(ROOT.parent / "scripts"))
        from claude_limit_cases import limit_cases

        tmp = Path(tempfile.mkdtemp(prefix="ustabasi-limits-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        acct_dir = tmp / "acct-2"
        acct_dir.mkdir()
        now_t = time.time()

        for case in limit_cases(now_t):
            dv = tmp / f"{case['name']}.sqlite"
            toml_path = tmp / f"{case['name']}.toml"
            conn = sqlite3.connect(dv)
            conn.execute("CREATE TABLE limits (account_key TEXT, window TEXT, payload TEXT, at REAL)")
            for row in case["windows"]:
                payload = {k: v for k, v in row.items() if k not in ("window", "at")}
                at_val = row["at"] if "at" in row else now_t
                conn.execute(
                    "INSERT INTO limits VALUES (?, ?, ?, ?)",
                    ("acct-2", row["window"], _json.dumps(payload), at_val),
                )
            conn.commit()
            conn.close()

            pool_lines = ["[pool]"]
            for k, v in case["pool"].items():
                if isinstance(v, str):
                    pool_lines.append(f'{k} = "{v}"')
                elif isinstance(v, (int, float)):
                    pool_lines.append(f"{k} = {v}")
            toml_path.write_text("\n".join(pool_lines) + "\n", encoding="utf-8")

            orig_now = db.now
            db.now = lambda: now_t
            try:
                got = supervisor._claude_divan_limits(
                    {
                        "divan_db": str(dv),
                        "divan_config": str(toml_path),
                        "claude_limit_threshold": case["queue_threshold"],
                    },
                    [{"name": "a", "dir": str(acct_dir)}],
                )
            finally:
                db.now = orig_now

            self.assertEqual("a" in got, case["queue_blocked"], case["name"])
            if case["queue_blocked"] and case["until"] is not None:
                self.assertAlmostEqual(got["a"], case["until"], delta=2.0, msg=case["name"])


if __name__ == "__main__":
    unittest.main()
