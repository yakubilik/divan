"""What a person does to a ticket while a pass is running takes effect once, after the pass.

A pass (`tick`) writes in one transaction, at its end. A command that read the ticket while
that pass was under way read it as it was before the pass, and wrote over what the pass
wrote: a cancel that killed a worker the pass then found dead and started again, a restart
that put a ticket the pass had just started back in the queue beside its running worker, a
delete that left that worker running, an answer that missed the block the pass had just
written. So each of these waits for the pass, as `hold` and `release` do (test_hold.py).

Here the pass is a connection holding the queue's write lock, writing what a pass writes.

Run: python3 -m unittest discover -s tests -p test_busy_pass.py -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
import test_loop
from test_lanes import LaneCase
from test_loop import ROOT

from ustabasi import supervisor  # noqa: E402

#: Long enough for a command that does not wait to have done what it does before the lock.
BEFORE_THE_PASS_ENDS = 2.0


class BusyPassTest(LaneCase):
    _wait_for_transcript = test_loop.SessionTest._wait_for_transcript

    @contextmanager
    def pass_running(self):
        """The queue's write lock held the way a pass holds it, committed when the block ends."""
        conn = sqlite3.connect(self.state / "ustabasi.db", timeout=30)
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        finally:
            conn.close()

    def meanwhile(self, *args) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-m", "ustabasi.cli", *args], cwd=ROOT, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def finished(self, proc: subprocess.Popen) -> tuple[int, str]:
        out, err = proc.communicate(timeout=60)
        return proc.returncode, out + err

    def a_worker(self) -> subprocess.Popen:
        """A process standing in for the run a pass starts: a group of its own, like a run."""
        proc = subprocess.Popen(["sleep", "120"], start_new_session=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc

    def test_a_cancel_stops_the_worker_once_the_pass_is_over_and_it_stays_cancelled(self):
        tid = self.queue("hung one")
        self.cli("tick", env={**self.env, "FAKE_WORKER_MODE": "hang"})
        self._wait_for_transcript(tid)
        pid = self.ticket_row(tid)["pid"]
        with self.pass_running():
            cancel = self.meanwhile("cancel", str(tid))
            time.sleep(BEFORE_THE_PASS_ENDS)
            self.assertTrue(supervisor._pid_alive(pid), "the worker was killed under a running pass")
        code, said = self.finished(cancel)
        self.assertEqual(code, 0, said)
        self.assertFalse(supervisor._pid_alive(pid))
        self.cli("tick")
        row = self.ticket_row(tid)
        self.assertEqual((row["status"], row["pid"]), ("cancelled", None))
        self.assertEqual(len(list((self.state / "runs").glob(f"{tid}-*/r*-worker-*"))), 1,
                         "the cancelled work was started again")

    def test_a_restart_is_refused_for_the_ticket_the_pass_just_started(self):
        tid = self.queue("about to start")
        worker = self.a_worker()
        with self.pass_running() as conn:
            conn.execute("UPDATE tickets SET status='running', pid=? WHERE id=?", (worker.pid, tid))
            restart = self.meanwhile("restart", str(tid))
            time.sleep(BEFORE_THE_PASS_ENDS)
        code, said = self.finished(restart)
        self.assertNotEqual(code, 0, said)
        self.assertIn("is running", said)
        row = self.ticket_row(tid)
        self.assertEqual((row["status"], row["pid"]), ("running", worker.pid))

    def test_a_delete_stops_the_worker_the_pass_just_started(self):
        tid = self.queue("about to start")
        worker = self.a_worker()
        with self.pass_running() as conn:
            conn.execute("UPDATE tickets SET status='running', pid=? WHERE id=?", (worker.pid, tid))
            delete = self.meanwhile("delete", str(tid))
            time.sleep(BEFORE_THE_PASS_ENDS)
        code, said = self.finished(delete)
        self.assertEqual(code, 0, said)
        worker.wait(timeout=10)
        conn = sqlite3.connect(self.state / "ustabasi.db")
        left = conn.execute("SELECT count(*) FROM tickets WHERE id=?", (tid,)).fetchone()[0]
        conn.close()
        self.assertEqual(left, 0)

    def test_an_answer_meets_the_block_the_pass_wrote_and_keeps_its_note(self):
        tid = self.queue("asks")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET status='running' WHERE id=?", (tid,))
        conn.commit()
        conn.close()
        triage = {"ts": time.time(), "from": "triage", "text": "the first option is gone"}
        with self.pass_running() as conn:
            conn.execute("UPDATE tickets SET status='blocked', escalation='Which option?', notes=? WHERE id=?",
                         (json.dumps([triage]), tid))
            answer = self.meanwhile("note", str(tid), "the second one")
            time.sleep(BEFORE_THE_PASS_ENDS)
        code, said = self.finished(answer)
        self.assertEqual(code, 0, said)
        self.assertIn("re-queued for the worker", said)
        row = self.ticket_row(tid)
        self.assertEqual((row["status"], row["escalation"]), ("queued", None))
        self.assertEqual([n["text"] for n in json.loads(row["notes"])],
                         ["the first option is gone", "the second one"])


if __name__ == "__main__":
    import unittest
    unittest.main()
