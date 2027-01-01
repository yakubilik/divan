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

        # Make settle_merge hold a pass open for ~1.5s while it lands ticket `landing`, without
        # holding the SQLite write lock across that external command.
        self._cfg(slots=4, settle_merge={str(self.repo): "sleep 1.5 && git commit --amend --no-edit -q"})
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

        # Start the slow tick in the background, and fire cancel (x2), restart (x2), delete, and note
        # while the tick is actively running.
        tick_proc = subprocess.Popen([sys.executable, "-m", "ustabasi.cli", "tick"],
                                     cwd=ROOT, env=hang_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(0.3)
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
            out, err = p.communicate(timeout=15)
            if p.returncode != 0 and "no such ticket" not in (out + err):
                self.fail(f"concurrent command {p.args} failed ({p.returncode}): {out}\n{err}")
        tick_proc.communicate(timeout=30)
        self.assertEqual(tick_proc.returncode, 0)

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
