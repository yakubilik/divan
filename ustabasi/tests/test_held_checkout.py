"""A merge held by somebody else's uncommitted files keeps retrying and is told once per repo.

Night watch A57, 25 Oct 2026: a chat's reels work sat uncommitted in shop's main checkout,
in files #540 and #541 both touched. After the 30-minute wait each went blocked with a push of
its own and five hourly reminders (12 pushes) saying only "there were other uncommitted
changes", nothing tried the merge again, and both were merged by hand at 13:00.

The loop cases run the whole supervisor with the fake `claude` (tests/fakebin), one tick at
a time. The schedule cases drive the reminder checks in a child process with `db.now`
replaced by a clock the case moves itself, five minutes a step, like test_device_reminder.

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
from test_autoclean import ENDED, AutoCleanCase  # noqa: E402
from test_loop import _git  # noqa: E402
from ustabasi import supervisor  # noqa: E402


class HeldCheckoutCase(AutoCleanCase):
    def repo_pushes(self) -> list[dict]:
        """The per-repo messages about a held checkout (they belong to no single ticket)."""
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM notifications WHERE kind='checkout_held' ORDER BY id")]
        conn.close()
        return rows

    def held_ticket(self) -> int:
        tid = self.ticket()
        head = self.run_until(tid, ENDED)
        self.assertIn("[blocked", head, self.events(tid))
        self.assertTrue(self.ticket_row(tid)["checkout_held"], self.events(tid))
        return tid


class RetriedAfterTheWindowTest(HeldCheckoutCase):
    def test_a_held_merge_is_retried_every_tick_and_merges_by_itself_when_the_files_go(self):
        self._cfg(merge_retry_minutes=0)
        self.dirty_a_file_the_branch_touches("the reels chat is editing this\n")
        before = self.git("rev-parse", "HEAD").stdout
        tid = self.held_ticket()
        for _ in range(3):
            self.cli("tick")
            self.assertIn("[blocked", self.status(tid))
        self.assertEqual(before, self.git("rev-parse", "HEAD").stdout, "main must not move")
        # never touched: the other chat's edit is exactly as it was, uncommitted
        self.assertEqual((self.repo / "feature.txt").read_text(), "the reels chat is editing this\n")
        self.assertEqual(self.git("status", "--porcelain").stdout, " M feature.txt\n")
        self.assertEqual(self.git("stash", "list").stdout, "")
        # no per-ticket push, no per-ticket reminder: one message for the repo
        self.assertEqual(self.notifications(tid, ("blocked", "reminder", "last_call")), [])
        self.assertEqual(len(self.repo_pushes()), 1)

        _git(self.repo, "checkout", "feature.txt")           # the chat throws its edit away
        self.cli("tick")
        row, show = self.ticket_row(tid), self.events(tid)
        self.assertEqual(row["status"], "done", show)
        self.assertIn("checkout free again: merged by itself", show)
        self.assertIn(f"Merge ustabasi #{tid}", self.git("log", "--oneline", "-1").stdout)
        self.assertIsNone(row["checkout_held"])
        self.assertIsNone(row["escalation"])
        done = self.notifications(tid, ("done",))
        self.assertEqual(len(done), 1)
        self.assertIn("the merge went through once it was free", done[0]["text"])
        self.cli("tick")
        self.assertEqual(len(self.repo_pushes()), 1, "the episode is over; nothing more is said")

    def test_a_held_merge_retries_while_another_branch_is_checked_out(self):
        self._cfg(merge_retry_minutes=0)
        tid = self.ticket()
        self.started(tid)
        _git(self.repo, "checkout", "-q", "-b", "someone-else")
        self.assertIn("[blocked", self.run_until(tid, ENDED))
        self.assertTrue(self.ticket_row(tid)["checkout_held"])
        pushes = self.repo_pushes()
        self.assertEqual(len(pushes), 1)
        self.assertIn("on another branch", pushes[0]["text"])
        self.assertIn("someone-else", pushes[0]["text"])
        self.cli("tick")
        self.assertIn("[blocked", self.status(tid))

        _git(self.repo, "checkout", "-q", "main")
        self.cli("tick")
        self.assertEqual(self.ticket_row(tid)["status"], "done", self.events(tid))
        self.assertIn("checkout free again: merged by itself", self.events(tid))

    def test_an_answer_stops_the_retry(self):
        self._cfg(merge_retry_minutes=0)
        self.dirty_a_file_the_branch_touches()
        tid = self.held_ticket()
        self.cli("note", str(tid), "I will handle it")
        row = self.ticket_row(tid)
        self.assertEqual((row["status"], row["checkout_held"]), ("queued", None))


class OnePushPerRepoTest(HeldCheckoutCase):
    def test_two_tickets_held_by_the_same_repo_make_one_push(self):
        self._cfg(merge_retry_minutes=0)
        self.dirty_a_file_the_branch_touches("the reels chat is editing this\n")
        first = self.held_ticket()
        pushes = self.repo_pushes()
        self.assertEqual(len(pushes), 1)
        text = pushes[0]["text"]
        self.assertIn(self.repo.name, text)                 # the repo folder
        self.assertIn("feature.txt", text)                  # the file git named
        self.assertIn(f"#{first}", text)
        self.assertIn("uncommitted", text)
        self.assertIn("in the main checkout", text)                 # not the ticket's own changes

        second = self.held_ticket()
        self.cli("tick")
        self.cli("tick")
        self.assertEqual(len(self.repo_pushes()), 1, "a second ticket held by the same repo adds no push")
        for tid in (first, second):
            self.assertEqual(self.notifications(tid, ("blocked", "reminder", "last_call")), [])
            self.assertIn("[blocked", self.status(tid))
        self.assertEqual((self.repo / "feature.txt").read_text(), "the reels chat is editing this\n")


class MessageTest(unittest.TestCase):
    def test_at_most_five_files_and_every_waiting_ticket(self):
        files = [f"marketing/instagram-reels/archive/r{i}.tsx" for i in range(7)]
        outcome = f"merge skipped: /x/shop has uncommitted changes the merge would overwrite ({', '.join(files)})"
        msg = supervisor._held_message("/x/shop", outcome, [{"id": 540}, {"id": 541}])
        self.assertTrue(msg.startswith("🔒 shop: 2 finished ticket(s) waiting to merge (#540, #541)"), msg)
        for f in files[:5]:
            self.assertIn(f, msg)
        for f in files[5:]:
            self.assertNotIn(f, msg)
        self.assertIn("+2 more files", msg)
        self.assertIn("in the main checkout", msg)

    def test_only_the_busy_checkout_is_held(self):
        """A real conflict and the ticket's own dirty worktree are not this (criterion 4)."""
        self.assertTrue(supervisor._checkout_busy("merge skipped: /r has uncommitted changes the merge would overwrite (a)"))
        self.assertTrue(supervisor._checkout_busy("merge skipped: /r is on 'x', not 'main'"))
        self.assertFalse(supervisor._checkout_busy("merge skipped: worktree has uncommitted changes (worker left work outside commits)"))
        self.assertFalse(supervisor._checkout_busy("merge failed (aborted, main untouched): conflicts in a.txt"))
        self.assertFalse(supervisor._checkout_busy("merge blocked: main moved on and conflicts with the branch in a.txt; main untouched"))


DRIVER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
spec = json.loads(sys.argv[2])
from ustabasi import config, db, supervisor
clock = [spec["start"]]
db.now = lambda: clock[0]
cfg = config.load()
outcome = "merge skipped: /x/shop has uncommitted changes the merge would overwrite (a.tsx, b.tsx)"
with db.tx() as conn:
    ids = []
    for n in range(2):
        tid = db.add_ticket(conn, title=f"done #{n}", repo="/x/shop", card={})
        db.update(conn, tid, branch=f"b{n}", base_branch="main")
        supervisor._hold_for_checkout(conn, db.get(conn, tid), outcome, 1)
        ids.append(tid)
    supervisor._check_held_checkouts(conn, cfg)
while clock[0] < spec["end"]:
    clock[0] += 300
    with db.tx() as conn:
        supervisor._check_reminders(conn, cfg)
        supervisor._check_last_call(conn, cfg)
        supervisor._check_red_digest(conn, cfg)
        supervisor._check_held_checkouts(conn, cfg)
with db.tx() as conn:
    rows = conn.execute("SELECT kind, ts, ticket_id, text FROM notifications ORDER BY ts, id").fetchall()
with open(sys.argv[3], "w") as f:
    json.dump({"ids": ids, "sent": [dict(r) for r in rows]}, f)
"""


def at(day: int, hour: int, minute: int = 0) -> float:
    """A local wall-clock time on 25 (or 26, 27) Oct 2026, the night of A57."""
    return time.mktime((2026, 10, day, hour, minute, 0, 0, 0, -1))


def hm(ts: float) -> str:
    return time.strftime("%d %H:%M", time.localtime(ts))


class DailyReminderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-held-"))
        self.cfg = self.tmp / "config.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def simulate(self, start: float, end: float, **cfg) -> dict:
        # the shipped reminder defaults (hourly, six, quiet 02-08): the schedule the owner gets
        self.cfg.write_text(json.dumps({"notify_cmd": [], "divan_push_cmd": [], **cfg}))
        out = self.tmp / "out.json"
        env = {**os.environ, "USTABASI_STATE_DIR": str(self.tmp / "state"),
               "USTABASI_CONFIG": str(self.cfg), "PYTHONPATH": str(ROOT)}
        r = subprocess.run([sys.executable, "-c", DRIVER, str(ROOT), json.dumps({"start": start, "end": end}),
                            str(out)], env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(out.read_text())

    def test_one_push_then_one_reminder_a_day_at_the_evening_hour(self):
        """A57 again: held at 03:45, watched for two and a half days."""
        res = self.simulate(at(25, 3, 45), at(27, 23, 0))
        sent = [(n["kind"], hm(n["ts"])) for n in res["sent"]]
        self.assertEqual(sent, [("checkout_held", "25 03:45"), ("checkout_held", "25 20:00"),
                                ("checkout_held", "26 20:00"), ("checkout_held", "27 20:00")],
                         "no hourly reminders, no last call, no digest line: one push and one a day")
        self.assertTrue(all(n["ticket_id"] is None for n in res["sent"]))
        a, b = res["ids"]
        self.assertIn(f"#{a}, #{b}", res["sent"][0]["text"])
        self.assertIn("reminder", res["sent"][1]["text"])

    def test_the_hour_is_device_reminder_hour(self):
        res = self.simulate(at(25, 3, 45), at(26, 23, 0), device_reminder_hour=18)
        self.assertEqual([hm(n["ts"]) for n in res["sent"]], ["25 03:45", "25 18:00", "26 18:00"])

    def test_held_after_the_hour_is_reminded_the_next_evening(self):
        res = self.simulate(at(25, 21, 30), at(26, 23, 0))
        self.assertEqual([hm(n["ts"]) for n in res["sent"]], ["25 21:30", "26 20:00"])


if __name__ == "__main__":
    unittest.main()
