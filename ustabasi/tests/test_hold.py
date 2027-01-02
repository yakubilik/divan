"""A ticket put aside: `hold` stops it for as long as anybody likes, `release` lets it go on.

24 Dec 2026: tickets that had to wait for somebody's word were parked by writing a wake-up
time years away into the database, because the queue had no way to say "not until I say so".

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
import test_loop
from test_lanes import LaneCase

from ustabasi import supervisor  # noqa: E402


class HoldTest(LaneCase):
    _wait_for_transcript = test_loop.SessionTest._wait_for_transcript

    def test_a_running_ticket_stops_frees_its_lane_and_goes_on_in_its_own_session(self):
        a = self.queue("mobile one", lane="mobile")
        b = self.queue("mobile two", lane="mobile")
        self.cli("tick", env={**self.env, "FAKE_WORKER_MODE": "hang"})
        row = self.ticket_row(a)
        self._wait_for_transcript(a)
        self.cli("hold", str(a))
        self.assertFalse(supervisor._pid_alive(row["pid"]), "holding a running ticket stops it")
        self.tick_until(b, ("done",))               # the one behind it in the lane is not kept waiting
        held = self.ticket_row(a)
        self.assertEqual((held["status"], held["worktree"]), ("held", row["worktree"]))
        self.assertIn("held", self.cli("ls"))
        self.cli("release", str(a))
        self.cli("tick")
        argv = self.last_run_cmd(a, "worker")["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], row["session_id"])
        self.tick_until(a, ("done",))
        self.cli("hold", str(a), check=False)
        self.assertEqual(self.ticket_row(a)["status"], "done", "a finished ticket is not held")

    def test_a_held_question_comes_back_as_a_question_unless_it_was_answered(self):
        a = self.queue("mobile one")
        self.tick_until(a, ("failed",), env={**self.env, "FAKE_WORKER_MODE": "crash"})
        self.cli("hold", str(a))
        self.cli("release", str(a))
        self.assertEqual(self.ticket_row(a)["status"], "failed")
        self.cli("hold", str(a))
        self.cli("note", str(a), "try again")
        self.assertEqual(self.ticket_row(a)["status"], "held", "an answer does not start a held ticket")
        self.cli("release", str(a))
        self.assertEqual(self.ticket_row(a)["status"], "queued")


class ConcurrentTickCommandsTest(LaneCase):
    """`cancel`, `restart`, `delete` and an answer (`note`) issued while a supervisor pass runs
    wait cleanly on the transaction boundary and take effect once without losing pass notes."""

    def _events(self, tid: int, kind: str) -> list[str]:
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        try:
            return [r[0] for r in conn.execute(
                "SELECT msg FROM events WHERE ticket_id=? AND kind=? ORDER BY id", (tid, kind))]
        finally:
            conn.close()

    def test_cancel_restart_delete_and_answer_while_a_tick_runs_take_effect_once(self):
        import json
        import sqlite3
        import subprocess
        import sys
        import time
        from test_loop import ROOT

        # Make settle_merge hold a pass open while it lands ticket `landing`, without holding
        # the SQLite write lock across that external command.
        settle_flag = self.tmp / "in_settle_first"
        self._cfg(
            slots=4,
            settle_merge={str(self.repo): f"touch {settle_flag} && sleep 1.2 && git commit --amend --no-edit -q"},
        )
        hang_env = {**self.env, "FAKE_WORKER_MODE": "hang"}

        to_cancel = self.queue("cancel me")
        to_delete = self.queue("delete me")
        to_restart = self.queue("restart me")
        to_answer = self.queue("answer me")
        landing = self.queue("slow landing")

        # Put `to_cancel` and `to_delete` into `running`, `to_restart` into `cancelled`,
        # and `to_answer` into `blocked` carrying a supervisor note.
        self.cli("tick", env=hang_env)
        cancel_pid = self.ticket_row(to_cancel)["pid"]
        delete_pid = self.ticket_row(to_delete)["pid"]
        self.assertTrue(supervisor._pid_alive(cancel_pid) and supervisor._pid_alive(delete_pid))
        self.cli("cancel", str(to_restart))
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute(
            "UPDATE tickets SET status='blocked', pid=NULL, escalation='Which region?', "
            "notes=? WHERE id=?",
            (json.dumps([{"ts": time.time(), "from": "triage", "text": "Checked local config first."}]), to_answer),
        )
        # Advance main by one commit and give `landing` a verified branch ready to land in `_retry_merges`
        # so the next `tick` spends ~1.5s inside `_settle_merge`.
        (self.repo / "main-moved.txt").write_text("moved\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "main-moved.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@x", "-c", "user.name=t",
                        "commit", "-qm", "move main"], check=True)
        wt_land = self.tmp / "wt-land"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "-b",
                        f"ustabasi/{landing}-land", str(wt_land), "HEAD~1"], check=True)
        (wt_land / "landed.txt").write_text("ok\n")
        subprocess.run(["git", "-C", str(wt_land), "add", "landed.txt"], check=True)
        subprocess.run(["git", "-C", str(wt_land), "-c", "user.email=t@x", "-c", "user.name=t",
                        "commit", "-qm", "feat: landed"], check=True)
        land_card = {"goal": "land", "done_criteria": ["landed"], "allowed": ["merge"]}
        conn.execute(
            "UPDATE tickets SET status='queued', stage='merge', branch=?, worktree=?, card=?, "
            "verdict=? WHERE id=?",
            (f"ustabasi/{landing}-land", str(wt_land), json.dumps(land_card),
             json.dumps({"verdict": "pass", "summary": "ok", "findings": []}), landing),
        )
        conn.commit()
        conn.close()

        # Start the slow tick in the background, wait until it enters settle_merge, and fire
        # cancel (x2), restart (x2), delete, and note while the tick is actively running.
        tick_proc = subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "tick"],
                                     cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        cmds = []
        try:
            deadline = time.time() + 30
            while not settle_flag.exists() and tick_proc.poll() is None and time.time() < deadline:
                time.sleep(0.03)
            self.assertTrue(settle_flag.exists(), "tick never entered settle_merge")
            self.assertIsNone(tick_proc.poll(), "tick finished before concurrent commands were issued")

            cmds = [
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "cancel", str(to_cancel)],
                                 cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "cancel", str(to_cancel)],
                                 cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "restart", str(to_restart)],
                                 cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "restart", str(to_restart)],
                                 cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "delete", str(to_delete)],
                                 cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "note", str(to_answer), "Use eu-central-1"],
                                 cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
            ]
            for p in cmds:
                out, err = p.communicate(timeout=90)
                if p.returncode != 0 and "no such ticket" not in (out + err):
                    self.fail(f"concurrent command {p.args} failed ({p.returncode}): {out}\n{err}")
            t_out, t_err = tick_proc.communicate(timeout=120)
            self.assertEqual(tick_proc.returncode, 0, f"tick failed: {t_out}\n{t_err}")
        finally:
            for p in (*cmds, tick_proc):
                if p.poll() is None:
                    p.kill()
                    p.communicate()

        # 1. cancel stopped the worker, took effect once, and was neither counted as a crash nor restarted.
        self.assertFalse(supervisor._pid_alive(cancel_pid))
        self.assertEqual(self.ticket_row(to_cancel)["status"], "cancelled")
        self.assertEqual(len(self._events(to_cancel, "cancelled")), 1)
        self.assertEqual(self._events(to_cancel, "crash"), [])

        # 2. restart took effect once (`restarted` recorded once, now queued or already started once by the pass).
        self.assertEqual(len(self._events(to_restart, "restarted")), 1)
        self.assertIn(self.ticket_row(to_restart)["status"], ("queued", "running"))
        if self.ticket_row(to_restart)["status"] == "running":
            self.cli("cancel", str(to_restart))

        # 3. delete stopped its worker and removed the ticket and all its events cleanly.
        self.assertFalse(supervisor._pid_alive(delete_pid))
        conn = sqlite3.connect(self.state / "ustabasi.db")
        self.assertIsNone(conn.execute("SELECT 1 FROM tickets WHERE id=?", (to_delete,)).fetchone())
        self.assertEqual(conn.execute("SELECT count(*) FROM events WHERE ticket_id=?", (to_delete,)).fetchone()[0], 0)
        conn.close()

        # 4. answer (`note`) preserved the existing triage note, added the answer once, and requeued once.
        ans_row = self.ticket_row(to_answer)
        notes = json.loads(ans_row["notes"])
        self.assertEqual([n["text"] for n in notes], ["Checked local config first.", "Use eu-central-1"])
        self.assertIn(ans_row["status"], ("queued", "running"))
        if ans_row["status"] == "running":
            self.cli("cancel", str(to_answer))

    def test_cancel_and_delete_during_landing_and_answer_during_reminder_delivery(self):
        import json
        import sqlite3
        import subprocess
        import sys
        import time
        from test_loop import ROOT

        # 1. Cancel and delete issued on tickets actively landing while `settle_merge` holds the
        # merge open (and exits 1, exercising the failure path too): neither overwrites `cancelled`
        # nor crashes or leaves orphan rows on `delete`.
        land_flag = self.tmp / "in_settle"
        self._cfg(
            slots=0,
            quiet_hours=[],
            reminder_every_minutes=5,
            settle_merge={str(self.repo): f"touch {land_flag} && sleep 0.9 && exit 1"},
        )
        base_sha = subprocess.check_output(["git", "-C", str(self.repo), "rev-parse", "HEAD"], text=True).strip()
        (self.repo / "shared.txt").write_text("from-main\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "shared.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@x", "-c", "user.name=t",
                        "commit", "-qm", "main conflict"], check=True)

        land_cancel = self.queue("cancel during merge")
        land_delete = self.queue("delete during merge")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        for tid, label in ((land_cancel, "cancel"), (land_delete, "delete")):
            wt = self.tmp / f"wt-{tid}"
            branch = f"ustabasi/{tid}-merge"
            subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "-b",
                            branch, str(wt), base_sha], check=True)
            (wt / "shared.txt").write_text(f"from-{label}\n")
            subprocess.run(["git", "-C", str(wt), "add", "shared.txt"], check=True)
            subprocess.run(["git", "-C", str(wt), "-c", "user.email=t@x", "-c", "user.name=t",
                            "commit", "-qm", f"feat: {label}"], check=True)
            conn.execute(
                "UPDATE tickets SET status='queued', stage='merge', branch=?, worktree=?, card=?, "
                "verdict=? WHERE id=?",
                (branch, str(wt), json.dumps({"goal": "land", "done_criteria": ["ok"], "allowed": ["merge"]}),
                 json.dumps({"verdict": "pass", "summary": "ok", "findings": []}), tid),
            )
        conn.commit()
        conn.close()

        tick_proc = subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "tick"],
                                     cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        c_proc = d_proc = None
        try:
            deadline = time.time() + 30
            while not land_flag.exists() and tick_proc.poll() is None and time.time() < deadline:
                time.sleep(0.03)
            self.assertTrue(land_flag.exists(), "tick never entered settle_merge")

            c_proc = subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "cancel", str(land_cancel)],
                                      cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            d_proc = subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "delete", "--force", str(land_delete)],
                                      cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for p in (c_proc, d_proc):
                out, err = p.communicate(timeout=90)
                self.assertEqual(p.returncode, 0, f"{p.args} failed: {out}\n{err}")
            t_out, t_err = tick_proc.communicate(timeout=120)
            self.assertEqual(tick_proc.returncode, 0, f"tick crashed: {t_out}\n{t_err}")
        finally:
            for p in (c_proc, d_proc, tick_proc):
                if p is not None and p.poll() is None:
                    p.kill()
                    p.communicate()

        self.assertEqual(self.ticket_row(land_cancel)["status"], "cancelled")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        self.assertIsNone(conn.execute("SELECT 1 FROM tickets WHERE id=?", (land_delete,)).fetchone())
        self.assertEqual(conn.execute("SELECT count(*) FROM events WHERE ticket_id=?", (land_delete,)).fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT count(*) FROM notifications WHERE ticket_id=?",
                                      (land_delete,)).fetchone()[0], 0)
        conn.close()

        # 2. While the first blocked ticket's reminder is being delivered externally (`notify.send`
        # releases the DB lock), answering, cancelling, or deleting subsequent blocked tickets
        # prevents stale reminder deliveries, events, and orphan notification rows.
        notify_flag = self.tmp / "in_notify"
        notify_script = (
            f"import pathlib, sys, time; s = sys.stdin.read(); "
            f"first = 'first-blocked' in s; "
            f"(pathlib.Path({str(notify_flag)!r}).write_text('1'), time.sleep(0.9)) if first else None"
        )
        self._cfg(
            slots=0,
            quiet_hours=[],
            reminder_every_minutes=5,
            notify_cmd=[sys.executable, "-c", notify_script],
        )
        rem_first = self.queue("first-blocked")
        rem_answer = self.queue("second-blocked")
        rem_cancel = self.queue("third-blocked")
        rem_delete = self.queue("fourth-blocked")
        old_ts = time.time() - 3600
        conn = sqlite3.connect(self.state / "ustabasi.db")
        for tid in (rem_first, rem_answer, rem_cancel, rem_delete):
            conn.execute(
                "UPDATE tickets SET status='blocked', finished_at=?, escalation='Which bucket?' WHERE id=?",
                (old_ts, tid),
            )
        conn.commit()
        conn.close()

        tick_proc = subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "tick"],
                                     cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        procs = []
        try:
            deadline = time.time() + 30
            while not notify_flag.exists() and tick_proc.poll() is None and time.time() < deadline:
                time.sleep(0.03)
            self.assertTrue(notify_flag.exists(), "tick never entered reminder delivery")

            procs = [
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "note", str(rem_answer), "Use staging-bucket"],
                                 cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "cancel", str(rem_cancel)],
                                 cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "delete", "--force", str(rem_delete)],
                                 cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
            ]
            for p in procs:
                out, err = p.communicate(timeout=90)
                self.assertEqual(p.returncode, 0, f"{p.args} failed: {out}\n{err}")
            t_out, t_err = tick_proc.communicate(timeout=120)
            self.assertEqual(tick_proc.returncode, 0, f"tick failed: {t_out}\n{t_err}")
        finally:
            for p in (*procs, tick_proc):
                if p.poll() is None:
                    p.kill()
                    p.communicate()

        self.assertEqual(len(self._events(rem_first, "reminder")), 1)
        self.assertEqual(self.ticket_row(rem_answer)["status"], "queued")
        self.assertEqual(self._events(rem_answer, "reminder"), [])
        self.assertEqual(self.ticket_row(rem_cancel)["status"], "cancelled")
        self.assertEqual(self._events(rem_cancel, "reminder"), [])
        conn = sqlite3.connect(self.state / "ustabasi.db")
        for tid in (rem_answer, rem_cancel, rem_delete):
            self.assertEqual(
                conn.execute("SELECT count(*) FROM notifications WHERE ticket_id=? AND kind='reminder'",
                             (tid,)).fetchone()[0],
                0,
                f"stale reminder sent for ticket #{tid}",
            )
        self.assertIsNone(conn.execute("SELECT 1 FROM tickets WHERE id=?", (rem_delete,)).fetchone())
        self.assertEqual(conn.execute("SELECT count(*) FROM events WHERE ticket_id=?", (rem_delete,)).fetchone()[0], 0)
        conn.close()
