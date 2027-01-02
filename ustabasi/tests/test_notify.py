"""Notification tests: does a block actually reach the owner, and does it keep trying?

Both notify paths are the fake in tests/fakebin/notify, so nothing here ever messages
anybody. Elapsed time is simulated by moving the recorded timestamps backwards in the
test's own database (USTABASI_STATE_DIR), never by sleeping.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKE = ROOT / "tests" / "fakebin" / "claude"
FAKE_NOTIFY = ROOT / "tests" / "fakebin" / "notify"
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import notify, supervisor  # noqa: E402


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


class NotifyBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-notify-"))
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "README.md").write_text("hello\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "init")
        self.state = self.tmp / "state"
        self.sent = self.tmp / "sent.jsonl"
        self.cfg_path = self.tmp / "config.json"
        self.write_cfg()
        self.env = {**os.environ, "USTABASI_STATE_DIR": str(self.state),
                    "USTABASI_CONFIG": str(self.cfg_path), "PYTHONPATH": str(ROOT),
                    "FAKE_NOTIFY_FILE": str(self.sent),
                    # the network probe is faked: no test may depend on this Mac being online
                    "USTABASI_FAKE_NET": "up",
                    # and so is free space, as in test_loop: with the Mac at min_free_gb the
                    # disk gate held every ticket here in `queued` and 17 cases failed on #286
                    "USTABASI_FAKE_FREE_GB": "100",
                    # and machine load, for the same reason (the load gate, test_load_gate)
                    "USTABASI_FAKE_LOAD": "0"}
        self.env.pop("FAKE_WORKER_MODE", None)
        self.env.pop("FAKE_NOTIFY_FAIL", None)
        self.env.pop("FAKE_NOTIFY_ABSENT", None)

    def write_cfg(self, **over):
        cfg = {
            # stale_minutes is not 0: on a loaded Mac a tick that came before the fake worker
            # had written a line killed it as "stuck" instead of seeing it crash (#286 check)
            "claude_bin": str(FAKE), "stale_minutes": 60, "max_crashes": 1,
            # every pass sweeps simulators: a test must never list, let alone delete, a real one
            "xcrun_bin": str(FAKE.parent / "xcrun"),
            "notify_cmd": [sys.executable, str(FAKE_NOTIFY), "telegram"],
            "divan_push_cmd": [sys.executable, str(FAKE_NOTIFY), "rac"],
            "claude_accounts": [{"name": "a", "dir": str(self.tmp / "acct-a")}],
            "max_runtime_minutes": {"worker": 60, "check": 60, "verifier": 60},
            "quiet_hours": [],           # per test; off by default so the clock cannot flake
        }
        cfg.update(over)
        self.cfg_path.write_text(json.dumps(cfg))

    def cli(self, *args, env=None, check=True):
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", *args], cwd=ROOT,
                           env=env or self.env, capture_output=True, text=True)
        if check and r.returncode != 0:
            self.fail(f"cli {args} failed: {r.stdout}\n{r.stderr}")
        return r.stdout

    def ticket(self, **card):
        spec = {"title": "Fake feature", "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": "add feature.txt", "done_criteria": ["feature.txt exists"],
                         "verify_cmd": "test -f feature.txt", **card}}
        p = self.tmp / "t.json"
        p.write_text(json.dumps(spec))
        return int(self.cli("add", "--json", str(p)).split("#")[1].split()[0])

    def blocked_ticket(self, env=None):
        """A ticket that reached a red state: the fake worker crashes past max_crashes."""
        tid = self.ticket()
        env = {**(env or self.env), "FAKE_WORKER_MODE": "crash"}
        for _ in range(4):
            self.cli("tick", env=env)
            time.sleep(0.4)
            if "[failed" in self.cli("show", str(tid)).splitlines()[0]:
                break
        self.assertIn("[failed", self.cli("show", str(tid)).splitlines()[0])
        return tid

    # -- the test's clock: rewind what the scheduler reads instead of waiting ------------
    def rewind(self, tid: int, seconds: float):
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE notifications SET ts = ts - ? WHERE ticket_id=?", (seconds, tid))
        conn.execute("UPDATE tickets SET finished_at = finished_at - ? WHERE id=?", (seconds, tid))
        conn.commit()
        conn.close()

    def sent_lines(self) -> list[dict]:
        """What each fake path was handed, in the order the paths were tried."""
        return [json.loads(l) for l in self.sent.read_text().splitlines()] if self.sent.exists() else []

    def sent_for(self, tid: int) -> list[dict]:
        """What was pushed *about one ticket*, in the order the paths were tried.

        The daily red line is about the queue rather than a ticket, so it carries no ticket
        id; without this it would count as another message the block under test sent.
        """
        out = []
        for s in self.sent_lines():
            if s["path"] == "telegram":
                if s["text"].startswith(f"#{tid} "):
                    out.append(s)
                continue
            try:
                if (json.loads(s["text"]).get("data") or {}).get("ticket") == tid:
                    out.append(s)
            except ValueError:
                pass
        return out

    def ls_line(self, tid: int) -> str:
        """The one `ustabasi ls` line about this ticket."""
        hits = [l for l in self.cli("ls").splitlines() if f"#{tid} " in l]
        self.assertEqual(len(hits), 1, f"expected one ls line for #{tid}: {hits}")
        return hits[0]

    def rows(self, tid: int, kind: str | None = None) -> list[dict]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        q = "SELECT * FROM notifications WHERE ticket_id=?" + (" AND kind=?" if kind else "")
        out = [dict(r) for r in conn.execute(q + " ORDER BY id", (tid, kind) if kind else (tid,))]
        conn.close()
        return out


class RecordingTest(NotifyBase):
    def test_block_is_recorded_on_both_paths(self):
        tid = self.blocked_ticket()
        rows = self.rows(tid, "failed")
        self.assertEqual(len(rows), 1, rows)
        paths = json.loads(rows[0]["paths"])
        self.assertTrue(paths["rac"]["ok"], paths)
        self.assertTrue(paths["telegram"]["ok"], paths)
        self.assertEqual(rows[0]["ok"], 1)
        # both fakes were really invoked, each with its own payload shape, push first
        sent = self.sent_for(tid)
        self.assertEqual([s["path"] for s in sent], ["rac", "telegram"])
        rac = json.loads(sent[0]["text"])
        self.assertEqual(rac["data"], {"source": "ustabasi", "ticket": tid, "kind": "failed",
                                       "screen": "ustabasi"})
        self.assertIn(f"#{tid}", rac["title"])
        self.assertIn("Fake feature", rac["body"], "the push says which ticket it is about")
        self.assertTrue(sent[1]["text"].startswith(f"#{tid} "),
                        f"the message must open with the ticket id: {sent[1]['text'][:40]!r}")
        self.assertIn(f'ustabasi note {tid} "..."', sent[1]["text"])

    def test_the_push_itself_carries_no_detail(self):
        """The banner travels through Expo; the escalation stays on this Mac."""
        tid = self.blocked_ticket()
        rac = json.loads([s for s in self.sent_lines() if s["path"] == "rac"][-1]["text"])
        escalation = self.rows(tid, "failed")[0]["text"]
        self.assertIn("worker crashed", escalation)      # it is in the Telegram message
        whole_push = json.dumps(rac, ensure_ascii=False)
        for leak in ("worker crashed", "boom", "exited"):
            self.assertNotIn(leak, whole_push, f"{leak!r} leaked into the push: {whole_push}")

    def test_a_daemon_that_is_not_there_is_not_an_incident(self):
        """No Divan on this Mac: fall to Telegram quietly, do not cry WARN."""
        env = {**self.env, "FAKE_NOTIFY_ABSENT": "rac"}
        tid = self.blocked_ticket(env=env)
        paths = json.loads(self.rows(tid, "failed")[0]["paths"])
        self.assertIsNone(paths["rac"]["ok"], paths)
        self.assertTrue(paths["telegram"]["ok"], paths)
        self.assertEqual(self.rows(tid, "failed")[0]["ok"], 1)
        log = (self.state / "supervisor.log").read_text()
        self.assertEqual([l for l in log.splitlines() if "WARN" in l and "notify" in l], [], log)
        self.assertIn("rac –", self.cli("show", str(tid)))

    def test_show_prints_the_notification_history(self):
        tid = self.blocked_ticket()
        show = self.cli("show", str(tid))
        self.assertIn("Notifications:", show)
        self.assertIn("telegram ✓", show)
        self.assertIn("rac ✓", show)
        self.assertIn("failed", show)
        line = self.ls_line(tid)
        self.assertIn("· told ", line)               # a real delivery, so `ls` may say so
        self.assertNotIn("NOT TOLD", line)

    def test_failing_path_is_logged_as_warn_and_the_other_still_delivers(self):
        env = {**self.env, "FAKE_NOTIFY_FAIL": "telegram"}
        tid = self.blocked_ticket(env=env)
        paths = json.loads(self.rows(tid, "failed")[0]["paths"])
        self.assertFalse(paths["telegram"]["ok"], paths)
        self.assertIn("exit 5", paths["telegram"]["detail"])
        self.assertTrue(paths["rac"]["ok"], paths)
        self.assertEqual(self.rows(tid, "failed")[0]["ok"], 1, "rac delivered, so the send counts")
        log = (self.state / "supervisor.log").read_text()
        warn = [l for l in log.splitlines() if "WARN" in l and "notify" in l]
        self.assertTrue(warn, log)
        self.assertIn("telegram failed (5)", "\n".join(warn))
        self.assertIn("telegram ✗", self.cli("show", str(tid)))

    def test_every_path_failing_is_still_recorded(self):
        env = {**self.env, "FAKE_NOTIFY_FAIL": "telegram,rac"}
        tid = self.blocked_ticket(env=env)
        row = self.rows(tid, "failed")[0]
        self.assertEqual(row["ok"], 0)
        self.assertIn("no path delivered", (self.state / "supervisor.log").read_text())
        self.assertIn("telegram ✗", self.cli("show", str(tid)))
        self.assertIn("rac ✗", self.cli("show", str(tid)))

    def test_a_send_nobody_received_is_not_told(self):
        """An attempt is not a delivery: `ls` may only say `told` when a path took it.

        The dangerous failure here is the quiet one — rac and Telegram both refuse, the row
        is written, and the queue overview still reassures the owner that he was told.
        """
        env = {**self.env, "FAKE_NOTIFY_FAIL": "rac,telegram"}
        tid = self.blocked_ticket(env=env)
        self.assertEqual([r["ok"] for r in self.rows(tid)], [0], self.rows(tid))
        line = self.ls_line(tid)
        self.assertIn("NOT TOLD", line, f"a failed send was reported as told: {line!r}")
        self.assertNotIn("· told ", line)
        self.assertIn("attempt", line, f"`ls` should say an attempt was made: {line!r}")
        # `show` still has the whole attempt, with the reason each path is a cross
        show = self.cli("show", str(tid))
        self.assertIn("rac ✗", show)
        self.assertIn("telegram ✗", show)
        self.assertIn("NOT TOLD", show, "`show`'s header must not read like a delivery either")

    def test_a_delivered_limit_notice_does_not_stand_in_for_the_block(self):
        """Kinds are not interchangeable: "the queue is paused" is not "your ticket is stuck".

        The nastiest shape of the false `told`: this ticket really did reach the owner once —
        with a `limit` and a `deadline` notice — and then blocked while both paths were
        down. Only the block's own notifications may answer "was he told about the block".
        """
        env = {**self.env, "FAKE_NOTIFY_FAIL": "rac,telegram"}
        tid = self.blocked_ticket(env=env)
        probe = ("from ustabasi import notify\n"
                 f"notify.send('#{tid} queue paused', ticket_id={tid}, kind='limit',\n"
                 "            title='Fake feature')\n"
                 f"notify.send('#{tid} deadline passed', ticket_id={tid}, kind='deadline',\n"
                 "            title='Fake feature')\n")
        r = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        # the ground truth: the two green kinds arrived, the block itself never did
        got = {(n["kind"], n["ok"]) for n in self.rows(tid)}
        self.assertIn(("limit", 1), got)
        self.assertIn(("deadline", 1), got)
        self.assertIn(("failed", 0), got)
        line = self.ls_line(tid)
        self.assertIn("NOT TOLD", line, f"a delivered limit notice passed for the block: {line!r}")
        self.assertNotIn("· told ", line)
        show = self.cli("show", str(tid))
        header = [l for l in show.splitlines() if l.startswith("Notifications:")]
        self.assertEqual(len(header), 1, show)
        self.assertIn("NOT TOLD", header[0], f"`show`'s header reads like a delivery: {header[0]!r}")
        self.assertIn("rac ✗", show)          # and the attempt is all still there to read
        self.assertIn("telegram ✗", show)
        self.assertIn("limit", show)

    def test_a_ticket_that_was_never_notified_is_not_told_either(self):
        """A block from before any of this existed (tickets 5 and 6): no row at all."""
        tid = self.ticket()
        probe = ("from ustabasi import db\n"
                 "with db.tx() as conn:\n"
                 f"    db.update(conn, {tid}, status='blocked', escalation='needs a decision',\n"
                 "              finished_at=db.now())\n")
        r = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rows(tid), [], "this ticket was never notified about")
        line = self.ls_line(tid)
        self.assertIn("NOT TOLD", line)
        self.assertNotIn("· told ", line)
        self.assertIn("never", line, f"nothing was even tried: {line!r}")
        self.assertIn("Notifications: none", self.cli("show", str(tid)))


    def test_a_push_command_that_is_not_installed_is_absence_too(self):
        """No daemon venv on this Mac at all: same verdict as the daemon saying so."""
        self.write_cfg(divan_push_cmd=[str(self.tmp / "no-such-python"), "divan_push.py"])
        probe = ("from ustabasi import notify\n"
                 "print('sent', notify.send('#1 hello', ticket_id=1, kind='blocked', title='t'))\n")
        r = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sent True", r.stdout)
        paths = json.loads(self.rows(1)[0]["paths"])
        self.assertIsNone(paths["rac"]["ok"], paths)
        self.assertIn("not installed", paths["rac"]["detail"])
        self.assertTrue(paths["telegram"]["ok"], paths)
        log = self.state / "supervisor.log"
        self.assertNotIn("WARN", log.read_text() if log.exists() else "")


class ReminderTest(NotifyBase):
    def test_one_reminder_after_thirty_minutes_and_none_before(self):
        tid = self.blocked_ticket()
        self.cli("tick")                                   # nothing is due yet
        self.assertEqual(self.rows(tid, "reminder"), [])
        self.rewind(tid, 31 * 60)
        self.cli("tick")
        rem = self.rows(tid, "reminder")
        self.assertEqual(len(rem), 1, rem)
        self.assertIn(f'ustabasi note {tid} "..."', rem[0]["text"])
        self.assertIn("reminder 1/6", rem[0]["text"])
        self.cli("tick")                                   # the hour has not passed
        self.assertEqual(len(self.rows(tid, "reminder")), 1)

    def test_nothing_is_sent_inside_the_quiet_window(self):
        tid = self.blocked_ticket()
        h = time.localtime().tm_hour
        # "now" is inside the window, also when the clock turns the hour during the case
        self.write_cfg(quiet_hours=[h, (h + 2) % 24])
        self.rewind(tid, 31 * 60)
        self.cli("tick")
        self.assertEqual(self.rows(tid, "reminder"), [], "a reminder escaped the quiet window")
        self.write_cfg(quiet_hours=[(h + 2) % 24, (h + 3) % 24])
        self.cli("tick")
        self.assertEqual(len(self.rows(tid, "reminder")), 1, "the reminder should resume after it")

    def test_hourly_backoff_stops_at_six(self):
        tid = self.blocked_ticket()
        self.rewind(tid, 31 * 60)
        for _ in range(9):
            self.cli("tick")
            self.rewind(tid, 61 * 60)
        self.assertEqual(len(self.rows(tid, "reminder")), 6)

    def test_a_note_cancels_pending_reminders(self):
        tid = self.blocked_ticket()
        self.rewind(tid, 31 * 60)
        self.cli("note", str(tid), "deps were missing, try again")
        self.assertIn("[queued", self.cli("show", str(tid)).splitlines()[0])
        self.cli("tick")
        self.assertEqual(self.rows(tid, "reminder"), [], "an answered ticket must not be nagged")

    def test_a_cancel_cancels_pending_reminders(self):
        tid = self.blocked_ticket()
        self.rewind(tid, 31 * 60)
        self.cli("cancel", str(tid))
        self.cli("tick")
        self.assertEqual(self.rows(tid, "reminder"), [])

    def test_an_answered_ticket_left_red_is_not_reminded(self):
        """Belt and braces: a user note counts even if the status somehow stayed red."""
        tid = self.blocked_ticket()
        self.rewind(tid, 31 * 60)
        probe = f"""
import time
from ustabasi import config, db, supervisor
cfg = config.load()
with db.tx() as conn:
    t = db.get(conn, {tid})
    print("due-before", supervisor.reminder_due(conn, t, cfg, time.time()))
    db.add_note(conn, {tid}, "answered but the status stayed red", "user")
    t = db.get(conn, {tid})
    print("due-after", supervisor.reminder_due(conn, t, cfg, time.time()))
"""
        r = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("due-before 1", r.stdout)
        self.assertIn("due-after None", r.stdout)

    def test_a_stale_red_ticket_is_not_woken_up(self):
        """Older than reminder_max_age_hours: the owner has long known; do not restart the nagging."""
        tid = self.blocked_ticket()
        self.rewind(tid, 40 * 3600)
        self.cli("tick")
        self.assertEqual(self.rows(tid, "reminder"), [])


class DeadmanTest(NotifyBase):
    """The supervisor going quiet is the one alert nothing else can raise, so it uses the
    same two paths as a block — and still says it once per outage, not once per run."""

    def deadman(self, minutes: str = "30"):
        env = {**self.env, "USTABASI_TELEGRAM_FALLBACK": str(FAKE_NOTIFY)}  # never the real one
        return subprocess.run(["/bin/sh", str(ROOT / "bin" / "deadman.sh"), minutes],
                              capture_output=True, text=True, env=env)

    def test_a_fresh_heartbeat_says_nothing(self):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "supervisor.heartbeat").write_text(str(time.time()))
        r = self.deadman()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sent_lines(), [])

    def test_silence_reaches_both_paths_once_per_outage(self):
        self.cli("ls")                                   # create the db the way the CLI would
        r = self.deadman()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([s["path"] for s in self.sent_lines()], ["rac", "telegram"])
        rac = json.loads(self.sent_lines()[0]["text"])
        self.assertEqual(rac["data"]["kind"], "deadman")
        self.assertIn("went quiet", rac["body"])
        self.assertIn("heartbeat", self.sent_lines()[1]["text"])
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        recorded = [dict(x) for x in conn.execute(
            "SELECT * FROM notifications WHERE kind='deadman'")]
        conn.close()
        self.assertEqual(len(recorded), 1, recorded)
        self.assertEqual(recorded[0]["ok"], 1)
        self.assertIsNone(recorded[0]["ticket_id"])
        paths = json.loads(recorded[0]["paths"])
        self.assertTrue(paths["rac"]["ok"] and paths["telegram"]["ok"], paths)
        # second run, same outage: still one message
        self.deadman()
        self.assertEqual(len([s for s in self.sent_lines() if s["path"] == "rac"]), 1)

    def test_a_boot_after_the_last_heartbeat_says_the_mac_was_off(self):
        # night watch A65: the battery died at ~07:39, the 09:46 boot's push said "went quiet"
        self.cli("ls")
        stamp = self.state / "supervisor.heartbeat"
        stamp.write_text("x")
        beat = time.time() - 2 * 3600
        os.utime(stamp, (beat, beat))
        env = {**self.env, "USTABASI_TELEGRAM_FALLBACK": str(FAKE_NOTIFY),
               "USTABASI_FAKE_BOOTTIME": str(int(time.time() - 120))}
        r = subprocess.run(["/bin/sh", str(ROOT / "bin" / "deadman.sh"), "30"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        rac = json.loads(self.sent_lines()[0]["text"])
        self.assertIn("Machine was off, booted", rac["body"])
        self.assertIn("Machine was off: last heartbeat", self.sent_lines()[1]["text"])

    def test_an_old_boot_is_still_silence(self):
        self.cli("ls")
        stamp = self.state / "supervisor.heartbeat"
        stamp.write_text("x")
        beat = time.time() - 2 * 3600
        os.utime(stamp, (beat, beat))
        env = {**self.env, "USTABASI_TELEGRAM_FALLBACK": str(FAKE_NOTIFY),
               "USTABASI_FAKE_BOOTTIME": str(int(time.time() - 5 * 86400))}
        subprocess.run(["/bin/sh", str(ROOT / "bin" / "deadman.sh"), "30"], capture_output=True, env=env)
        self.assertIn("went quiet", self.sent_lines()[1]["text"])
        self.assertNotIn("was off", self.sent_lines()[1]["text"])

    def test_the_raw_fallback_runs_a_shell_command_when_every_path_fails(self):
        # USTABASI_NOTIFY_FALLBACK is the current name; a value that is not a *.py path is
        # run with sh -c and handed the message on stdin
        self.cli("ls")
        caught = self.tmp / "fallback.txt"
        env = {k: v for k, v in self.env.items() if k != "USTABASI_TELEGRAM_FALLBACK"}
        env.update({"USTABASI_NOTIFY_FALLBACK": f"cat > '{caught}'",
                    "FAKE_NOTIFY_FAIL": "rac,telegram"})
        r = subprocess.run(["/bin/sh", str(ROOT / "bin" / "deadman.sh"), "30"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(caught.exists(), r.stderr)
        self.assertIn("never wrote a heartbeat", caught.read_text())


class HumanSurfaceTest(NotifyBase):
    """Whatever reaches the owner is one line per thing.

    The agents keep writing each other essays and they should: the report, the verdict and
    the notes are how the next worker learns what happened. None of that is a message to a
    person, and this is where the two surfaces are proved to be separate.
    """

    SENTENCE_END = re.compile(r"[.!?…](?=\s)")

    def ticket_row(self, tid: int) -> dict:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone())
        conn.close()
        return row

    def assert_one_sentence_per_line(self, text: str, where: str):
        for line in text.splitlines():
            body = line[2:] if line[:2] == "- " else line
            self.assertIsNone(self.SENTENCE_END.search(body),
                              f"{where}: more than one sentence on a line: {line!r}")
            self.assertLessEqual(len(line), 170, f"{where}: line too long for a phone: {line!r}")

    def run_to_red(self, tid: int, env: dict, ticks: int = 12) -> str:
        for _ in range(ticks):
            self.cli("tick", env=env)
            time.sleep(0.4)
            head = self.cli("show", str(tid)).splitlines()[0]
            if "[blocked" in head or "[failed" in head:
                return head
        self.fail(f"never went red: {self.cli('show', str(tid))}")

    def test_a_block_asks_the_question_and_leaves_the_essay_behind(self):
        """A worker that buries its question in a paragraph still asks it in one line."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "blocked_verbose"}
        self.run_to_red(tid, env)
        row = self.ticket_row(tid)
        esc = row["escalation"]
        self.assertIn("Which Stripe account should the beta use", esc)
        self.assertIn("Should an expired share link answer 404 or 410?", esc)
        # the summary is the agent surface and stays in the report column, not in the block
        self.assertNotIn("staging bucket", esc, f"the summary leaked into the escalation:\n{esc}")
        self.assertNotIn("resume token", esc)
        self.assertNotIn("Wired the upload path", esc)
        # the record keeps each question whole, one line each: the board, the panel and the
        # chat it is handed to read it, and a question cut there is half a question (#276)
        report = json.loads(row["report"])
        self.assertEqual(esc.splitlines(), [f"- {' '.join(q.split())}" for q in report["blocked_on"]])
        # nothing was lost: the next worker and the verifier still read the whole report
        self.assertIn("staging bucket", report["summary"])
        self.assertIn("every deploy script", report["blocked_on"][0])
        # and the message itself is the same short thing, plus how to answer it
        msg = [s for s in self.sent_for(tid) if s["path"] == "telegram"][-1]["text"]
        self.assertTrue(msg.startswith(f"#{tid} "), msg)
        self.assertLess(len(msg), 900)
        self.assertIn("Which Stripe account should the beta use", msg)
        self.assertNotIn("staging bucket", msg)
        # ...and on the phone the background of the question goes with it
        self.assertNotIn("deploy script", msg)
        self.assertNotIn("The RFC prefers", msg)
        self.assertIn(f'ustabasi note {tid} "..."', msg)
        self.assert_one_sentence_per_line(msg.split("\n\nAnswer:")[0].split("\n", 1)[1], "message body")

    def test_running_out_of_rounds_is_one_line_per_finding(self):
        """The verifier writes paragraphs; the owner gets the headline and `show` keeps the rest."""
        self.write_cfg(max_rounds=1)
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "verbose_fail"}
        self.run_to_red(tid, env)
        row = self.ticket_row(tid)
        esc = row["escalation"]
        self.assertTrue(esc.startswith("1 round did not pass"), esc)
        self.assert_one_sentence_per_line(esc, "escalation")
        self.assertIn("feature.txt is covered by a test", esc)
        self.assertNotIn("missing test:", esc, "a test the card did not ask for is advisory, not a block")
        self.assertIn("defect: ustabasi/upload.py:42", esc)
        self.assertNotIn("explains at length", esc, f"the verifier's detail leaked into the block:\n{esc}")
        # the long detail is not lost, it is in the verdict column `show` reads from
        verdict = json.loads(row["verdict"])
        self.assertIn("explains at length", verdict["findings"][0]["detail"])
        msg = [s for s in self.sent_for(tid) if s["path"] == "telegram"][-1]["text"]
        self.assertLess(len(msg), 900)
        self.assertNotIn("explains at length", msg)

    def test_reminders_send_the_owner_facing_ask_instead_of_technical_escalation(self):
        self.write_cfg(max_rounds=1, reminder_first_minutes=5, chat_first_minutes=5, quiet_hours=[])
        tid = self.ticket()
        env = {**self.env, "FAKE_VERIFIER_MODE": "verbose_fail"}
        self.run_to_red(tid, env)
        row = self.ticket_row(tid)
        self.assertTrue(row["ask"] and row["escalation"] and row["ask"] != row["escalation"])
        # Move the initial block notification 10 minutes into the past so reminder 1/N fires.
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE notifications SET ts = ts - 600 WHERE ticket_id = ?", (tid,))
        conn.execute("UPDATE tickets SET finished_at = finished_at - 600 WHERE id = ?", (tid,))
        conn.commit()
        conn.close()
        self.cli("tick", env=self.env)
        reminders = [s["text"] for s in self.sent_for(tid) if s["path"] == "telegram" and "reminder 1/" in s["text"]]
        self.assertEqual(len(reminders), 1, reminders)
        self.assertIn("Shall I accept it like this", reminders[0])
        self.assertNotIn("1 round did not pass, the findings left:", reminders[0])

    def test_red_status_waits_for_external_delivery_and_commits_with_notification(self):
        in_send = self.tmp / "in_send"
        release = self.tmp / "release_send"
        slow_notify = (
            f"import json, pathlib, sys, time\n"
            f"text = sys.stdin.read()\n"
            f"pathlib.Path({str(in_send)!r}).write_text('1')\n"
            f"deadline = time.time() + 10\n"
            f"while not pathlib.Path({str(release)!r}).exists() and time.time() < deadline:\n"
            f"    time.sleep(0.03)\n"
            f"with open({str(self.sent)!r}, 'a') as f:\n"
            f"    f.write(json.dumps({{'path': 'telegram', 'text': text}}) + '\\n')\n"
        )
        self.write_cfg(nudge=False, notify_cmd=[sys.executable, "-c", slow_notify])
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "blocked_verbose"}
        self.cli("tick", env=env)
        deadline = time.time() + 20
        while not list((self.state / "runs").glob(f"{tid}-*/r*-worker-*/exit.code")) and time.time() < deadline:
            time.sleep(0.05)
        tick_proc = subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "tick"],
                                     cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 10
            while not in_send.exists() and time.time() < deadline:
                time.sleep(0.03)
            self.assertTrue(in_send.exists(), "tick never entered external delivery")
            mid = self.cli("show", str(tid)).splitlines()[0]
            self.assertNotIn("[blocked", mid, f"ticket appeared blocked before delivery completed: {mid}")
            self.assertNotIn("NOT TOLD", mid)
        finally:
            release.write_text("1")
            out, err = tick_proc.communicate(timeout=20)
        self.assertEqual(tick_proc.returncode, 0, f"{out}\n{err}")
        head = self.cli("show", str(tid)).splitlines()[0]
        self.assertIn("[blocked", head)
        self.assertEqual(len(self.rows(tid, "blocked")), 1)
        self.assertTrue([s for s in self.sent_for(tid) if s["path"] == "telegram"])


class MessageShapeTest(unittest.TestCase):
    """The message has to be answerable from a phone, without opening anything."""

    def test_block_message_is_complete_and_short(self):
        why = ("Worker needs a decision:\n- Which Stripe account should the beta use?\n"
               "- Should expired links 404 or 410?\n\nEverything else is done.")
        msg = notify.escalation_message(7, "Nursery app x AWS beta", "blocked", why, max_chars=900)
        self.assertLess(len(msg), 900)
        self.assertTrue(msg.startswith("#7 "), msg)
        self.assertIn("Nursery app x AWS beta", msg)
        self.assertIn("BLOCKED", msg)
        self.assertIn("Which Stripe account", msg)
        self.assertIn('ustabasi note 7 "..."', msg)
        self.assertIn("ustabasi show 7", msg)

    def test_a_long_escalation_is_cut_at_a_sentence_boundary(self):
        why = " ".join(f"Sentence number {i} explains a thing." for i in range(200))
        msg = notify.escalation_message(9, "Very long block", "blocked", why, max_chars=900)
        self.assertLess(len(msg), 900)
        self.assertIn("…", msg)
        body = msg.split("\n", 1)[1].split("\n\nAnswer:")[0]
        self.assertTrue(body.endswith(".…"), body[-40:])
        self.assertIn("ustabasi show 9", msg)

    def test_the_phone_gets_four_lines_at_most(self):
        """#57, 30 Sep 2026: six verifier findings went out as 889 characters and the owner
        said he did not open it. The head is one line, the body gets three, and what is
        cut says so rather than ending mid-sentence."""
        why = "3 rounds did not pass, the findings left:\n" + "\n".join(
            f"- finding number {i} is a whole sentence about a thing that went wrong." for i in range(6))
        msg = notify.escalation_message(57, "Inventory", "blocked", why)
        above_the_tail = msg.split("\n\nAnswer:")[0]
        self.assertLessEqual(len(above_the_tail.splitlines()), 4, above_the_tail)
        self.assertIn("(+5 more)", above_the_tail, "what was cut has to say so")
        self.assertIn("ustabasi show 57", msg)

    def test_a_bullet_that_says_nothing_does_not_cost_a_line(self):
        """The verifier's list has produced a bare `4.…` — a numbering fragment that
        survived truncation. It is not worth one of the three lines the owner reads."""
        why = "the findings left:\n- 4.…\n- the document counts 28 screens where its own list has 30."
        body = notify.escalation_message(3, "t", "blocked", why).split("\n\nAnswer:")[0]
        self.assertNotIn("4.…", body)
        self.assertIn("counts 28 screens", body)

    def test_running_out_of_rounds_asks_a_question(self):
        """30 Sep 2026, three times. First the message was the verifier's finding list and
        asked nothing. Then the finding it named was the text of the owner's own note, so the
        queue read as if it were ordering him to merge a branch. Then the one line of
        context stopped mid-clause — `but after the merge…` — and the answer was "so ????".

        What the owner has to decide is whether the work is usable, so the worker's own sentence
        leads, the objection follows whole or not at all, and the choice is on the screen.
        """
        t = {"id": 57, "report": json.dumps({
            "status": "done",
            "summary": "Both defects in the narrowed scope are closed, nothing else was touched."})}
        found = ["[hermes round 3 · 3] the quote freshness check covers the whole document",
                 "defect: docs/screen-inventory.md:272 — " + "§5 builds a very long sentence on this line " * 4]
        msg = notify.escalation_message(
            57, "Inventory", "blocked", supervisor._ceiling_ask(t, {"max_rounds": 3}, found))
        body = msg.split("\n\nAnswer:")[0]
        self.assertIn("Both defects", body, "the owner cannot decide without knowing what came out")
        self.assertIn("Shall I accept it like this", body, "nothing in the message asks anything")
        self.assertNotIn("[hermes", body, "the verifier's criterion label is not for the phone")
        self.assertIn("quote freshness", body, "the objection that fits whole is the one shown")
        self.assertLessEqual(len(body.splitlines()), 4, body)

    def test_the_lead_s_question_is_the_last_line(self):
        ask = supervisor._ceiling_ask({"id": 9, "report": None}, {"max_rounds": 3}, [],
                                      question="keep the old chat screen?")
        self.assertEqual(ask.splitlines()[-1], "keep the old chat screen?")

    def test_an_objection_that_does_not_fit_whole_is_left_out(self):
        """A sentence cut by width stops mid-clause and says less than no line at all."""
        found = ["defect: " + "this sentence is too long to end and will be cut by width " * 4]
        ask = supervisor._ceiling_ask({"id": 9, "report": None}, {"max_rounds": 3}, found)
        self.assertNotIn(":", ask.splitlines()[0], ask)
        self.assertTrue(ask.startswith("3 rounds tried, the verifier still does not pass it."), ask)

    def test_a_reminder_says_which_one_it_is(self):
        msg = notify.escalation_message(4, "t", "failed", "boom", reminder=3, reminder_max=6,
                                        waiting="2s30", max_chars=900)
        self.assertIn("reminder 3/6", msg)
        self.assertIn("2s30 unanswered", msg)
        self.assertTrue(msg.startswith("#4 ✖"), msg)

    def test_quiet_window_maths(self):
        from ustabasi import supervisor
        at = lambda h: time.mktime(time.struct_time(  # noqa: E731
            (2026, 9, 28, h, 30, 0, 0, 271, -1)))
        cfg = {"quiet_hours": [2, 8]}
        self.assertTrue(supervisor.in_quiet_hours(cfg, at(3)))
        self.assertTrue(supervisor.in_quiet_hours(cfg, at(7)))
        self.assertFalse(supervisor.in_quiet_hours(cfg, at(8)))
        self.assertFalse(supervisor.in_quiet_hours(cfg, at(1)))
        self.assertFalse(supervisor.in_quiet_hours({"quiet_hours": []}, at(3)))
        wrap = {"quiet_hours": [22, 6]}          # a window across midnight
        self.assertTrue(supervisor.in_quiet_hours(wrap, at(23)))
        self.assertTrue(supervisor.in_quiet_hours(wrap, at(2)))
        self.assertFalse(supervisor.in_quiet_hours(wrap, at(12)))


if __name__ == "__main__":
    unittest.main()
