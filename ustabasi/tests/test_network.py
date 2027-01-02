"""A network outage is not a ticket crash, and what it swallowed goes out when it ends.

Night watch A7, 10 Oct 2026: runs that died with ENOTFOUND while the Wi-Fi was down were
counted as the ticket crashing, the way a signed-out account was before 95cf83d, and the
messages written in the meantime were stored ok=0 and never went anywhere.

The probe is faked with USTABASI_FAKE_NET=up|down and counted with USTABASI_FAKE_NET_LOG;
the notify paths are tests/fakebin/notify. Nothing here touches the network.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import ROOT, LoopCase

from ustabasi import net, notify

FAKE_NOTIFY = ROOT / "tests" / "fakebin" / "notify"


class NetCase(LoopCase):
    def setUp(self):
        super().setUp()
        self.probes = self.tmp / "probes.log"

    def net(self, state: str, **extra) -> dict:
        return {**self.env, "USTABASI_FAKE_NET": state, "USTABASI_FAKE_NET_LOG": str(self.probes), **extra}

    def probe_count(self) -> int:
        return len(self.probes.read_text().splitlines()) if self.probes.exists() else 0

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        return conn

    def meta(self, key: str):
        conn = self.db()
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        conn.close()
        return row["value"] if row else None

    def runs(self, tid: int, stage: str = "worker") -> list:
        return sorted((self.state / "runs").glob(f"{tid}-*/r*-{stage}-*"))


class OutageIsNotACrashTest(NetCase):
    def test_offline_death_does_not_count_and_starts_nothing_until_the_probe_succeeds(self):
        tid = self.ticket()
        offline = {"FAKE_WORKER_MODE": "offline"}
        for n in (1, 2):
            # the network is up when the run starts and gone by the time it dies
            self.cli("tick", env=self.net("up", **offline))
            self.wait_for_run_to_end(tid, "worker")
            time.sleep(0.2)
            self.cli("tick", env=self.net("down", **offline))
            row = self.ticket_row(tid)
            self.assertEqual((row["status"], row["stage"]), ("queued", "worker"))
            self.assertEqual(row["crashes"], 0, "an outage was counted as a crash")
            self.assertFalse(row["escalation"])
            self.assertTrue(self.meta("net_down_since"))
            self.assertEqual(len(self.runs(tid)), n)

            # still down: every tick probes once and starts nothing
            for _ in range(2):
                self.cli("tick", env=self.net("down", **offline))
            self.assertEqual(len(self.runs(tid)), n, "a run was started with the network down")
            self.assertIn("WAITING FOR NETWORK", self.cli("ls", env=self.net("down")))

        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("lost the network mid-run", show)
        self.assertNotIn(" crash ", show)

        # back: the gate opens, the same ticket runs and finishes
        self.run_until(tid, ["[done", "[failed", "[blocked"], env=self.net("up"))
        self.assertIn("[done", self.status(tid))
        self.assertIsNone(self.meta("net_down_since"))
        self.assertNotIn("WAITING FOR NETWORK", self.cli("ls", env=self.net("up")))

    def test_the_same_output_with_the_network_up_is_still_a_crash(self):
        tid = self.ticket()
        env = self.net("up", FAKE_WORKER_MODE="offline")
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        row = self.ticket_row(tid)
        self.assertEqual(row["crashes"], 1)
        self.assertIsNone(self.meta("net_down_since"))
        self.assertIn("crash", self.cli("show", str(tid), "--events", "100"))

    def test_a_plain_crash_never_probes(self):
        tid = self.ticket()
        env = self.net("down", FAKE_WORKER_MODE="crash")
        self.cli("tick", env=env)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        self.assertEqual(self.ticket_row(tid)["crashes"], 1)
        self.assertEqual(self.probe_count(), 0, "a crash with no connection error probed the network")


class GeminiOutageTest(unittest.TestCase):
    def test_agy_dying_offline_reads_as_the_network(self):
        """14 Dec 2026, #182: agy's outage words were three crashes and a failed ticket."""
        from ustabasi import supervisor
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            (run / "stderr.log").write_text('request failed: dial tcp: lookup '
                                            'daily-cloudcode-pa.googleapis.com: no such host\n')
            result = {"is_error": True,
                      "result": "There was a network issue connecting to the server, please try again."}
            self.assertTrue(supervisor._net_lost(run, result))
            (run / "stderr.log").write_text("")
            self.assertTrue(supervisor._net_lost(run, result))


class ProbeOncePerTickTest(NetCase):
    def test_two_runs_dying_offline_in_one_tick_cost_one_probe(self):
        self._cfg(slots=2)
        a, b = self.ticket(), self.ticket()
        offline = {"FAKE_WORKER_MODE": "offline"}
        self.cli("tick", env=self.net("up", **offline))
        self.wait_for_run_to_end(a, "worker")
        self.wait_for_run_to_end(b, "worker")
        self.assertEqual(self.probe_count(), 0, "nothing was wrong yet, nothing to probe")
        # one tick reaps both offline deaths and then consults the gate: one probe in all
        self.cli("tick", env=self.net("down", **offline))
        self.assertEqual(self.probe_count(), 1)
        for tid in (a, b):
            self.assertEqual(self.ticket_row(tid)["crashes"], 0)
        self.cli("tick", env=self.net("down", **offline))
        self.assertEqual(self.probe_count(), 2)

    def test_the_real_probe_is_a_connect_not_a_request(self):
        """No fake: the probe against a closed local port fails fast and spends nothing."""
        saved = os.environ.pop("USTABASI_FAKE_NET", None)
        try:
            self.assertFalse(net._probe("127.0.0.1", 9, 1.0))
        finally:
            if saved is not None:
                os.environ["USTABASI_FAKE_NET"] = saved


class ResendAfterOutageTest(NetCase):
    def setUp(self):
        super().setUp()
        self.sent = self.tmp / "sent.jsonl"
        self._cfg(notify_cmd=[sys.executable, str(FAKE_NOTIFY), "telegram"],
                  divan_push_cmd=[sys.executable, str(FAKE_NOTIFY), "rac"])
        self.cli("ls")                       # creates the database

    def send(self, text: str, env: dict, kind: str = "blocked") -> None:
        code = (f"from ustabasi import notify\n"
                f"notify.send({text!r}, ticket_id=None, kind={kind!r})\n")
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, check=True, capture_output=True)

    def telegram(self) -> list[str]:
        if not self.sent.exists():
            return []
        return [json.loads(l)["text"] for l in self.sent.read_text().splitlines()
                if json.loads(l)["path"] == "telegram"]

    def rows(self) -> list[dict]:
        conn = self.db()
        out = [dict(r) for r in conn.execute("SELECT * FROM notifications ORDER BY id")]
        conn.close()
        return out

    def backdate(self, seconds: float) -> None:
        """Move the outage and everything written in it into the past, so the original time
        printed on a resend is one that can be told apart from now."""
        conn = self.db()
        conn.execute("UPDATE notifications SET ts=ts-?", (seconds,))
        conn.execute("UPDATE meta SET value=CAST(value AS REAL)-? WHERE key='net_down_since'", (seconds,))
        conn.commit()
        conn.close()

    def test_failed_messages_go_out_once_oldest_first_with_their_time(self):
        notify_env = {"FAKE_NOTIFY_FILE": str(self.sent)}
        # written before any outage and never delivered: history, not this outage's business
        self.send("old news", self.net("up", FAKE_NOTIFY_FAIL="rac,telegram", **notify_env))
        self.assertIsNone(self.meta("net_down_since"), "a refused send with the network up is no outage")
        self.backdate(3 * 3600)

        failing = self.net("down", FAKE_NOTIFY_FAIL="rac,telegram", **notify_env)
        self.send("first", failing)
        self.assertTrue(self.meta("net_down_since"), "a send that failed offline did not open an outage")
        self.send("second", failing)
        self.backdate(2 * 3600)
        first_ts = self.rows()[1]["ts"]
        self.sent.unlink()

        # still down: nothing is tried again
        self.cli("tick", env=self.net("down", **notify_env))
        self.assertEqual(self.telegram(), [])

        # back: both go out on this tick, oldest first, saying when they were written
        self.cli("tick", env=self.net("up", **notify_env))
        sent = self.telegram()
        self.assertEqual(len(sent), 2, sent)
        self.assertTrue(sent[0].endswith("first") and sent[1].endswith("second"), sent)
        self.assertIn(notify.when(first_ts), sent[0])
        self.assertIn("delayed", sent[0])
        rows = self.rows()
        self.assertEqual([r["ok"] for r in rows], [0, 1, 1], "old news was resent, or a resend not recorded")
        self.assertIsNone(rows[0]["retried_at"])
        self.assertTrue(rows[1]["retried_at"] and rows[2]["retried_at"])
        self.assertIsNone(self.meta("net_down_since"))

        # and only once: later ticks send nothing more
        self.cli("tick", env=self.net("up", **notify_env))
        self.assertEqual(len(self.telegram()), 2)

    def test_a_resend_that_fails_too_is_not_tried_a_third_time(self):
        notify_env = {"FAKE_NOTIFY_FILE": str(self.sent)}
        self.send("lost", self.net("down", FAKE_NOTIFY_FAIL="rac,telegram", **notify_env))
        self.cli("tick", env=self.net("up", FAKE_NOTIFY_FAIL="rac,telegram", **notify_env))
        row = self.rows()[0]
        self.assertEqual(row["ok"], 0)
        self.assertTrue(row["retried_at"])
        tries = len(self.telegram())
        self.assertEqual(tries, 2, "the original try and exactly one resend")

        # a later outage closing does not pick it up again
        self.send("another", self.net("down", FAKE_NOTIFY_FAIL="rac,telegram", **notify_env))
        self.cli("tick", env=self.net("up", **notify_env))
        texts = self.telegram()[tries:]
        self.assertEqual(len(texts), 2, texts)              # "another" itself, then its resend
        self.assertTrue(all("lost" not in t for t in texts), texts)

    def test_no_configured_path_returns_false_triggers_deadman_fallback_and_keeps_resend_unmarked(self):
        self._cfg(notify_cmd=[], divan_push_cmd=[])
        code = (
            "from ustabasi import db, notify\n"
            "with db.tx() as conn:\n"
            "    ok = notify.send('unconfigured alert', conn=conn, ticket_id=None, kind='blocked')\n"
            "assert ok is False, f'expected False when no path delivered, got {ok}'\n"
        )
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.net("down"), check=True)
        self.assertIsNone(self.meta("net_down_since"), "unconfigured delivery must not open a network outage")
        self.assertEqual(self.rows()[0]["ok"], 0)

        # If an outage opened by a run later closes while still no path is configured, resend keeps ok=0.
        conn = self.db()
        now = time.time()
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('net_down_since', ?)", (str(now - 120),))
        conn.execute("UPDATE notifications SET ts=? WHERE id=?", (now - 60, self.rows()[0]["id"]))
        conn.commit()
        conn.close()
        self.cli("tick", env=self.net("up"))
        self.assertEqual(self.rows()[0]["ok"], 0, "resend marked an undelivered notification as ok=1")

        # deadman.sh runs USTABASI_NOTIFY_FALLBACK when python3 -m ustabasi.notify fails to deliver.
        hb = self.state / "supervisor.heartbeat"
        old = time.time() - 3600
        hb.write_text(str(int(old)))
        os.utime(hb, (old, old))
        fallback_mark = self.tmp / "deadman-fallback-ran"
        deadman_env = {
            **self.net("up"),
            "USTABASI_NOTIFY_FALLBACK": f"touch {str(fallback_mark)!r}",
        }
        subprocess.run(["/bin/sh", str(ROOT / "bin" / "deadman.sh"), "1"], cwd=ROOT, env=deadman_env,
                       check=True, capture_output=True, text=True)
        self.assertTrue(fallback_mark.exists(), "deadman.sh suppressed USTABASI_NOTIFY_FALLBACK without delivering")


if __name__ == "__main__":
    unittest.main()
