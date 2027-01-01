"""The Divan daemon delivery: rebuild the panel and restart the daemon when no chat is mid-turn.

Night watch A38 (15 Oct 2026): #273 merged into divan main at 16:16 and the daemon kept
running the 14 Oct code until the owner asked for a restart at 20:26. A merge touching daemon/
or web/ now marks the "Divan daemon" delivery pending, and bin/deliver-divan-daemon.py
builds the panel and runs `launchctl kickstart -k` once no chat has a turn in progress.

Nothing here restarts the real daemon: the script gets a fake chat DB, the fake
tests/fakebin/launchctl and tests/fakebin/npm, and a local HTTP server standing in for the
daemon's /health and /build.json. The supervisor side reuses the delivery harness.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_delivery import FAKE_DELIVER, DeliveryCase  # noqa: E402
from test_loop import _git  # noqa: E402
from ustabasi import config, supervisor  # noqa: E402

SCRIPT = ROOT / "bin" / "deliver-divan-daemon.py"
FAKEBIN = ROOT / "tests" / "fakebin"
#: A delivery run gets an allowlisted environment (wrap.run_env); these name the throwaway
#: Divan the real script restarts, so they are let through on purpose.
PASS_ENV = ",".join(["FAKE_*", "DIVAN_REPO", "DIVAN_DB", "DIVAN_URL", "DIVAN_LABEL",
                     "DIVAN_LAUNCHCTL", "DIVAN_NPM", "DIVAN_PYTHON", "DIVAN_UP_TIMEOUT"])

#: The daemon's interpreter: writes down what it is asked, has pip, and imports the daemon
#: unless FAKE_PY_BROKEN is set, or FAKE_PY_NEEDS_INSTALL is and nothing was installed yet.
FAKE_DAEMON_PYTHON = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_PY_LOG"
case "$1 $2 $3" in
  "-m pip --version") exit 0 ;;
  "-m pip install") touch "$FAKE_PY_LOG.installed"; exit 0 ;;
esac
if [ "$1" = "-c" ]; then
  [ -n "${FAKE_PY_BROKEN:-}" ] && { echo "SyntaxError: invalid syntax" >&2; exit 1; }
  if [ -n "${FAKE_PY_NEEDS_INSTALL:-}" ] && [ ! -f "$FAKE_PY_LOG.installed" ]; then
    echo "ModuleNotFoundError: No module named 'newdep'" >&2; exit 1
  fi
fi
exit 0
"""


def fake_daemon_python(tmp: Path) -> dict:
    """A venv of the daemon's in `tmp`, and the environment that points the script at it."""
    python = tmp / "daemon-venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(FAKE_DAEMON_PYTHON)
    python.chmod(0o755)
    return {"DIVAN_PYTHON": str(python), "FAKE_PY_LOG": str(tmp / "daemon-python.log")}

CHAT_SCHEMA = """
CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT DEFAULT 'idle');
CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL,
                     type TEXT NOT NULL, payload TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL, at REAL NOT NULL);
"""


class FakeDaemon:
    """/health and /build.json, the latter read off the panel on disk as the daemon does."""

    def __init__(self, panel: Path):
        self.panel = panel
        self.up = True
        self.served_sha: str | None = None       # set to serve another commit's stamp
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                if not fake.up:
                    self.send_response(503); self.end_headers(); return
                if self.path == "/health":
                    body = {"ok": True, "version": "0.2.0"}
                elif self.path == "/build.json":
                    try:
                        body = json.loads((fake.panel / "build.json").read_text())
                    except OSError:
                        self.send_response(404); self.end_headers(); return
                    if fake.served_sha:
                        body["sha"] = fake.served_sha
                else:
                    self.send_response(404); self.end_headers(); return
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ScriptCase(unittest.TestCase):
    """A divan-shaped repo, its chat DB, and every outside thing the script calls faked."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-daemon-"))
        self.repo = self.tmp / "divan"
        for f, text in (("web/package.json", "{}\n"), ("web/package-lock.json", "{}\n"),
                        ("web/src/app.tsx", "v1\n"), ("daemon/divan/server.py", "v1\n")):
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / f).write_text(text)
        (self.repo / ".gitignore").write_text("daemon/divan/webui/\n")
        _git(self.repo, "init", "-q", "-b", "main")
        self.commit("init")
        self.db = self.tmp / "db.sqlite"
        conn = sqlite3.connect(self.db)
        conn.executescript(CHAT_SCHEMA)
        conn.execute("INSERT INTO meta VALUES ('started_at', ?, ?)", (str(time.time() - 3600), time.time()))
        conn.commit()
        conn.close()
        self.panel = self.repo / "daemon" / "divan" / "webui"
        self.daemon = FakeDaemon(self.panel)
        self.launchctl_log = self.tmp / "launchctl.jsonl"
        self.npm_log = self.tmp / "npm.jsonl"
        self.env = {**os.environ, "DIVAN_REPO": str(self.repo), "DIVAN_DB": str(self.db),
                    "DIVAN_URL": self.daemon.url, "DIVAN_LABEL": "com.example.divan-test",
                    "DIVAN_LAUNCHCTL": str(FAKEBIN / "launchctl"), "DIVAN_NPM": str(FAKEBIN / "npm"),
                    "DIVAN_UP_TIMEOUT": "4",
                    "USTABASI_PASS_ENV": PASS_ENV,
                    "FAKE_LAUNCHCTL_LOG": str(self.launchctl_log), "FAKE_LAUNCHCTL_DB": str(self.db),
                    "FAKE_NPM_LOG": str(self.npm_log), "FAKE_NPM_DB": str(self.db),
                    **fake_daemon_python(self.tmp)}
        for k in ("USTABASI_DELIVERY_FORCE", "FAKE_LAUNCHCTL_EXIT", "FAKE_LAUNCHCTL_NO_START",
                  "FAKE_NPM_FAIL", "FAKE_NPM_SQL", "FAKE_PY_BROKEN", "FAKE_PY_NEEDS_INSTALL"):
            self.env.pop(k, None)

    def tearDown(self):
        self.daemon.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- the repo and the chat DB

    def commit(self, msg: str) -> str:
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", msg)
        return self.head()

    def head(self) -> str:
        return subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()

    def sql(self, q: str, *args) -> list:
        conn = sqlite3.connect(self.db)
        rows = conn.execute(q, args).fetchall()
        conn.commit()
        conn.close()
        return rows

    def chat(self, cid: str, status: str = "idle", events: list[tuple[str, str, float]] = ()) -> None:
        """A chat and its turn boundaries: (type, text, seconds relative to the daemon's start)."""
        self.sql("INSERT INTO chats VALUES (?, ?, ?)", cid, f"Chat {cid}", status)
        start = self.started_at()
        for type_, text, rel in events:
            self.sql("INSERT INTO events (chat_id, type, payload, ts) VALUES (?, ?, ?, ?)",
                     cid, type_, json.dumps({"text": text}), start + rel)

    def started_at(self) -> float:
        return float(self.sql("SELECT value FROM meta WHERE key='started_at'")[0][0])

    def built(self, sha: str) -> None:
        """A panel already on disk, stamped with `sha`."""
        self.panel.mkdir(parents=True, exist_ok=True)
        (self.panel / "index.html").write_text("<html>old</html>\n")
        (self.panel / "build.json").write_text(json.dumps({"sha": sha, "built_at": 1}))

    # ---- running it

    def run_script(self, **env) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=str(self.repo), capture_output=True,
                              text=True, env={**self.env, **env}, timeout=60)

    def launchctl_calls(self) -> list[list[str]]:
        if not self.launchctl_log.exists():
            return []
        return [json.loads(l) for l in self.launchctl_log.read_text().splitlines()]

    def npm_calls(self) -> list[list[str]]:
        if not self.npm_log.exists():
            return []
        return [json.loads(l)["args"] for l in self.npm_log.read_text().splitlines()]

    def python_calls(self) -> list[str]:
        log = Path(self.env["FAKE_PY_LOG"])
        return log.read_text().splitlines() if log.exists() else []


class RestartTest(ScriptCase):
    def test_idle_builds_the_panel_like_the_daemon_and_kickstarts(self):
        head = self.head()
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # the daemon's own recipe (divan/updater.py build_panel): ci, build to a sibling, swap
        calls = self.npm_calls()
        self.assertEqual(calls[0], ["ci", "--no-audit", "--no-fund"])
        self.assertEqual(calls[1][:4], ["run", "build", "--", "--outDir"])
        self.assertTrue(calls[1][4].startswith(str(self.panel.parent / "webui.build-")), calls[1])
        self.assertEqual(calls[1][5], "--emptyOutDir")
        self.assertEqual(json.loads((self.panel / "build.json").read_text())["sha"], head)
        self.assertEqual([p.name for p in self.panel.parent.iterdir() if p.name.startswith("webui.")], [],
                         "no build or backup folder is left beside the panel")
        self.assertEqual(self.launchctl_calls(),
                         [["kickstart", "-k", f"gui/{os.getuid()}/com.example.divan-test"]])
        self.assertIn(f"RESTARTED com.example.divan-test: up at {head[:7]}", r.stdout)

    def test_a_daemon_only_merge_restarts_without_rebuilding_the_panel(self):
        self.built(self.head())
        (self.repo / "daemon" / "divan" / "server.py").write_text("v2\n")
        head = self.commit("daemon change")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.npm_calls(), [])
        self.assertIn("the panel is current", r.stdout)
        self.assertIn(f"up at {head[:7]}", r.stdout)
        self.assertEqual(len(self.launchctl_calls()), 1)

    def test_a_web_merge_rebuilds_a_stamped_panel(self):
        self.built(self.head())
        (self.repo / "web" / "src" / "app.tsx").write_text("v2\n")
        head = self.commit("web change")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("web/ moved since", r.stdout)
        self.assertEqual(json.loads((self.panel / "build.json").read_text())["sha"], head)


class BusyTest(ScriptCase):
    def assert_busy(self, r, *names):
        self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
        line = [l for l in r.stdout.splitlines() if l.startswith(supervisor.DELIVERY_BUSY)]
        self.assertEqual(len(line), 1, r.stdout)
        for n in names:
            self.assertIn(n, line[0])
        self.assertEqual(self.launchctl_calls(), [], "restarted while a chat was mid-turn")

    def test_a_running_chat_holds_the_restart_and_the_build(self):
        self.chat("a", status="running")
        self.chat("b", status="awaiting_approval")
        r = self.run_script()
        self.assert_busy(r, "2 chat(s)", "Chat a", "running", "Chat b", "awaiting_approval")
        self.assertEqual(self.npm_calls(), [], "nothing is built while it cannot restart anyway")

    def test_a_message_not_picked_up_yet_holds_it(self):
        self.chat("a", events=[("turn.done", "", 10), ("message.user", "hello?", 20)])
        self.assert_busy(self.run_script(), "Chat a", "not answered yet")

    def test_a_message_holds_it_only_while_its_delivery_is_waiting_or_running(self):
        self.sql("CREATE TABLE deliveries (seq INTEGER PRIMARY KEY, chat_id TEXT NOT NULL,"
                 " client_id TEXT, state TEXT NOT NULL, turn_id TEXT, attempts INTEGER, ack TEXT)")
        for cid, state in (("given-up", "cancelled"), ("parked", "held"), ("queued", "pending")):
            self.chat(cid, events=[("turn.done", "", 10), ("message.user", "hello?", 20)])
            seq = self.sql("SELECT MAX(seq) FROM events WHERE chat_id=?", cid)[0][0]
            self.sql("INSERT INTO deliveries (seq, chat_id, state) VALUES (?, ?, ?)", seq, cid, state)
        r = self.run_script()
        self.assert_busy(r, "Chat queued")
        self.assertNotIn("Chat given-up", r.stdout)
        self.assertNotIn("Chat parked", r.stdout)
        self.sql("UPDATE deliveries SET state='done'")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.launchctl_calls()), 1)

    def test_finished_stale_and_blank_turns_hold_nothing(self):
        self.chat("done", events=[("message.user", "hi", 10), ("turn.done", "", 20)])
        self.chat("errored", events=[("message.user", "hi", 10), ("turn.error", "", 20)])
        # unanswered, but from before this daemon started: that turn died with the old process
        self.chat("stale", events=[("message.user", "Aloo", -600)])
        self.chat("blank", events=[("turn.done", "", 5), ("message.user", "  ", 10)])
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.launchctl_calls()), 1)

    def test_a_turn_that_starts_during_the_build_holds_the_restart(self):
        self.env["FAKE_NPM_SQL"] = "INSERT INTO chats VALUES ('late', 'Late chat', 'running');"
        r = self.run_script()
        self.assert_busy(r, "Late chat")
        self.assertEqual(len(self.npm_calls()), 2, "the panel was built before the turn started")

    def test_force_restarts_regardless(self):
        self.chat("a", status="running")
        r = self.run_script(USTABASI_DELIVERY_FORCE="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.launchctl_calls()), 1)

    def test_no_chat_db_is_a_failure_not_a_blind_restart(self):
        r = self.run_script(DIVAN_DB=str(self.tmp / "missing.sqlite"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot tell whether a chat is mid-turn", r.stdout)
        self.assertEqual(self.launchctl_calls(), [])


class CheckTest(ScriptCase):
    def assert_failed(self, r, text):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAILED: " + text, r.stdout)
        self.assertNotIn("RESTARTED", r.stdout)

    def test_a_failed_kickstart_fails(self):
        r = self.run_script(FAKE_LAUNCHCTL_EXIT="5")
        self.assert_failed(r, "launchctl kickstart exited 5: Could not kickstart service")

    def test_a_daemon_that_does_not_come_back_fails(self):
        self.daemon.up = False
        r = self.run_script()
        self.assert_failed(r, "the daemon did not answer")

    def test_the_old_process_still_answering_fails(self):
        r = self.run_script(FAKE_LAUNCHCTL_NO_START="1")
        self.assert_failed(r, "the daemon answers but did not restart")

    def test_serving_another_commits_panel_fails(self):
        old = self.head()
        (self.repo / "web" / "src" / "app.tsx").write_text("v2\n")
        self.commit("web change")
        self.daemon.served_sha = old
        r = self.run_script()
        self.assert_failed(r, f"the daemon serves the panel of {old[:7]}")

    def test_a_failed_panel_build_fails_before_any_restart(self):
        r = self.run_script(FAKE_NPM_FAIL="run")
        self.assert_failed(r, "npm run exited 2")
        self.assertEqual(self.launchctl_calls(), [])
        self.assertEqual([p.name for p in self.panel.parent.iterdir() if p.name.startswith("webui")], [],
                         "a failed build leaves no half-built folder and no panel")


class EnvironmentTest(ScriptCase):
    """The new code must start under the daemon's own interpreter before it is restarted onto."""

    def test_a_changed_pyproject_is_installed_before_the_restart(self):
        self.assertEqual(self.run_script().returncode, 0)            # what this venv last had
        (self.repo / "daemon" / "pyproject.toml").write_text('[project]\ndependencies = ["newdep"]\n')
        head = self.commit("a new dependency")
        self.env["FAKE_PY_NEEDS_INSTALL"] = "1"
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"-m pip install --quiet -e {self.repo}/daemon", self.python_calls())
        self.assertIn(f"RESTARTED com.example.divan-test: up at {head[:7]}", r.stdout)
        self.assertEqual(len(self.launchctl_calls()), 2)

    def test_code_that_does_not_import_is_not_restarted_onto(self):
        self.env["FAKE_PY_BROKEN"] = "1"
        r = self.run_script()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"FAILED: the daemon at {self.head()[:7]} does not import", r.stdout)
        self.assertIn("SyntaxError", r.stdout)
        self.assertEqual(self.launchctl_calls(), [], "restarted onto code that does not start")


# ---------------------------------------------------------------- the supervisor side

class TwoDeliveriesCase(DeliveryCase):
    """The repo has two deliveries, like Divan: the app (app/) and the daemon (daemon/, web/)."""

    def setUp(self):
        super().setUp()
        self.daemon_calls = self.tmp / "daemon-calls.jsonl"
        self.declare()
        for k in ("FAKE_DELIVERY_EXIT", "FAKE_DELIVERY_PRINT"):
            self.env.pop(k, None)

    def declare(self, daemon_cmd: list[str] | None = None, retry_minutes: float = 60) -> None:
        self._cfg(slots=3, stale_minutes=60, deliveries=[
            {"name": "App", "repo": str(self.repo), "branch": "main", "paths": ["app/"],
             "cmd": [sys.executable, str(FAKE_DELIVER), str(self.calls)]},
            {"name": "Daemon", "repo": str(self.repo), "branch": "main", "paths": ["daemon/", "web/"],
             "cmd": daemon_cmd or [sys.executable, str(FAKE_DELIVER), str(self.daemon_calls)],
             "retry_minutes": retry_minutes, "builds": False, "done_text": "restarted"}])

    def daemon_state(self) -> dict:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        row = conn.execute("SELECT value FROM meta WHERE key='delivery:Daemon'").fetchone()
        conn.close()
        return json.loads(row[0]) if row and row[0] else {}

    def set_daemon_state(self, **fields) -> None:
        st = {**self.daemon_state(), **fields}
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE meta SET value=? WHERE key='delivery:Daemon'", (json.dumps(st),))
        conn.commit()
        conn.close()

    def due(self) -> None:
        """Make the busy delivery's retry due now, as if retry_minutes had passed."""
        self.set_daemon_state(busy={**self.daemon_state()["busy"], "retry_at": 0})

    def daemon_runs(self) -> list[dict]:
        if not self.daemon_calls.exists():
            return []
        return [json.loads(l) for l in self.daemon_calls.read_text().splitlines() if l.strip()]

    def settle_daemon(self, timeout: float = 60) -> None:
        """Tick until no daemon delivery is running (a busy one stays pending)."""
        deadline = time.time() + timeout
        time.sleep(0.2)
        while time.time() < deadline:
            self.cli("tick")
            if not self.daemon_state().get("running"):
                return
            time.sleep(0.3)
        self.fail(f"the daemon delivery never settled: {self.daemon_state()}")


class PendingTest(TwoDeliveriesCase):
    def test_a_daemon_or_web_merge_marks_only_the_daemon_delivery(self):
        tid = self.app_ticket("daemon/server.py", title="Daemon change")
        self.until_done(tid)
        self.settle_daemon()
        self.assertEqual(self.delivery_calls(), [], "a daemon-only merge must not build the app")
        self.assertEqual([c["tickets"] for c in self.daemon_runs()], [str(tid)])
        self.assertTrue(any("waiting for the next Daemon delivery" in e for e in self.delivery_events(tid)))
        sent = self.batch_notifications("delivered")
        self.assertEqual(len(sent), 1, sent)
        self.assertIn("📦 Daemon restarted", sent[0]["text"])
        conn = sqlite3.connect(self.state / "ustabasi.db")
        pushed = "\n".join(r[0] for r in conn.execute("SELECT text FROM notifications WHERE ticket_id=?", (tid,)))
        conn.close()
        self.assertIn("📦 Daemon delivery queued", pushed)
        self.assertNotIn("App delivery", pushed)

        web = self.app_ticket("web/src/x.tsx", title="Panel change")
        self.until_done(web)
        self.settle_daemon()
        self.assertEqual([c["tickets"] for c in self.daemon_runs()], [str(tid), str(web)])
        self.assertEqual(self.delivery_calls(), [])

    def test_both_are_found_and_the_first_is_the_one_the_prompts_name(self):
        cfg = json.loads(self.cfg.read_text())
        ds = supervisor.deliveries_for(cfg, str(self.repo), "main")
        self.assertEqual([d["name"] for d in ds], ["App", "Daemon"])
        self.assertEqual(supervisor.delivery_for(cfg, str(self.repo), "main")["name"], "App")


class BusyRetryTest(TwoDeliveriesCase):
    def busy(self):
        self.env["FAKE_DELIVERY_EXIT"] = "75"
        self.env["FAKE_DELIVERY_PRINT"] = "DELIVERY-BUSY: 1 chat(s) mid-turn: 'Chat a' (running)"

    def test_busy_is_retried_then_asks_once_after_two_hours_then_delivers(self):
        self.busy()
        tid = self.app_ticket("daemon/server.py", title="Daemon change")
        self.until_done(tid)
        self.settle_daemon()
        st = self.daemon_state()
        self.assertEqual(len(self.daemon_runs()), 1)
        self.assertIsNotNone(st["busy"], st)
        self.assertEqual(st["carried"], [tid], "the ticket stays with the delivery")
        self.assertIn("'Chat a' (running)", st["busy"]["why"])
        self.assertEqual(self.batch_notifications("delivered"), [])
        self.assertEqual(self.batch_notifications("delivery_failed"), [])
        self.assertEqual(self.batch_notifications("delivery_busy"), [], "no push before two hours")
        self.assertTrue(any("Daemon delivery waits: 1 chat(s) mid-turn" in e for e in self.delivery_events(tid)))

        # not again before retry_minutes, then again on a later tick once it is due
        for _ in range(3):
            self.settle_daemon()
        self.assertEqual(len(self.daemon_runs()), 1, "tried again before retry_minutes")
        self.due()
        self.settle_daemon()
        self.due()
        self.settle_daemon()
        self.assertEqual(len(self.daemon_runs()), 3, "a busy delivery was not tried again")
        self.assertEqual(self.daemon_state()["busy"]["tries"], 3)
        self.assertTrue(all(c["tickets"] == str(tid) for c in self.daemon_runs()))
        self.assertEqual(self.batch_notifications("delivery_busy"), [])

        # two hours of it: one push, and only one
        busy = {**self.daemon_state()["busy"], "since": time.time() - supervisor.BUSY_ASK_SECONDS - 5}
        self.set_daemon_state(busy=busy)
        for _ in range(3):
            self.due()
            self.settle_daemon()
        self.assertEqual(len(self.daemon_runs()), 6)
        asked = self.batch_notifications("delivery_busy")
        self.assertEqual(len(asked), 1, asked)
        self.assertIn("Daemon delivery has been waiting 2 h", asked[0]["text"])
        self.assertIn("'Chat a' (running)", asked[0]["text"])
        self.assertIn('ustabasi deliver "Daemon" --force', asked[0]["text"])
        self.assertIn(f"#{tid} Daemon change", asked[0]["text"])

        # the chat finishes: the next try delivers, and the busy state is gone
        self.env.pop("FAKE_DELIVERY_EXIT")
        self.env.pop("FAKE_DELIVERY_PRINT")
        self.due()
        self.settle_daemon()
        st = self.daemon_state()
        self.assertIsNone(st["busy"])
        self.assertEqual(st["carried"], [])
        self.assertTrue(st["last"]["ok"])
        self.assertEqual(len(self.batch_notifications("delivered")), 1)
        self.assertEqual(len(self.batch_notifications("delivery_busy")), 1)

    def test_deliver_shows_it_waiting(self):
        self.busy()
        tid = self.app_ticket("daemon/server.py")
        self.until_done(tid)
        self.settle_daemon()
        out = self.cli("deliver")
        self.assertIn("busy for", out)
        self.assertIn("'Chat a' (running)", out)
        self.assertIn(f"pending: #{tid}", out)

    def test_force_runs_past_busy_now(self):
        self.busy()
        tid = self.app_ticket("daemon/server.py")
        self.until_done(tid)
        self.settle_daemon()
        self.env.pop("FAKE_DELIVERY_EXIT")
        self.env.pop("FAKE_DELIVERY_PRINT")
        self.assertIn("(forced)", self.cli("deliver", "Daemon", "--force"))
        self.settle_daemon()
        self.assertEqual(len(self.daemon_runs()), 2)
        self.assertTrue(self.daemon_state()["last"]["ok"])
        cmd = json.loads(sorted((self.state / "runs").glob("delivery-daemon/*/cmd.json"))[-1].read_text())
        self.assertEqual(cmd["env"]["USTABASI_DELIVERY_FORCE"], "1")


class RealScriptTest(TwoDeliveriesCase):
    """The supervisor running bin/deliver-divan-daemon.py itself, against the fakes."""

    def setUp(self):
        super().setUp()
        self.declare(daemon_cmd=[sys.executable, str(SCRIPT)])
        self.chat_db = self.tmp / "chat.sqlite"
        conn = sqlite3.connect(self.chat_db)
        conn.executescript(CHAT_SCHEMA)
        conn.execute("INSERT INTO meta VALUES ('started_at', ?, ?)", (str(time.time() - 3600), time.time()))
        conn.commit()
        conn.close()
        self.fake = FakeDaemon(self.repo / "daemon" / "divan" / "webui")
        self.launchctl_log = self.tmp / "launchctl.jsonl"
        self.env.update({"DIVAN_REPO": str(self.repo), "DIVAN_DB": str(self.chat_db), "DIVAN_URL": self.fake.url,
                         "DIVAN_LABEL": "com.example.divan-test", "DIVAN_UP_TIMEOUT": "4",
                         "USTABASI_PASS_ENV": PASS_ENV,
                         "DIVAN_LAUNCHCTL": str(FAKEBIN / "launchctl"), "DIVAN_NPM": str(FAKEBIN / "npm"),
                         "FAKE_LAUNCHCTL_LOG": str(self.launchctl_log), "FAKE_LAUNCHCTL_DB": str(self.chat_db),
                         "FAKE_NPM_LOG": str(self.tmp / "npm.jsonl"), "FAKE_NPM_DB": str(self.chat_db),
                         **fake_daemon_python(self.tmp)})
        (self.repo / ".gitignore").write_text("daemon/divan/webui/\n")
        (self.repo / "web").mkdir()
        (self.repo / "web" / "package.json").write_text("{}\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "ignore the panel")

    def tearDown(self):
        self.fake.close()
        super().tearDown()

    def test_a_merge_restarts_through_the_script(self):
        tid = self.app_ticket("daemon/server.py", title="Daemon change")
        self.until_done(tid)
        self.settle_daemon()
        st = self.daemon_state()
        self.assertTrue(st["last"]["ok"], st)
        self.assertEqual(len(self.launchctl_log.read_text().splitlines()), 1)
        self.assertEqual(len(self.batch_notifications("delivered")), 1)

    def test_a_failed_restart_is_a_failed_delivery_with_a_push(self):
        self.env["FAKE_LAUNCHCTL_EXIT"] = "5"
        tid = self.app_ticket("daemon/server.py", title="Daemon change")
        self.until_done(tid)
        self.settle_daemon()
        failed = self.batch_notifications("delivery_failed")
        self.assertEqual(len(failed), 1, failed)
        self.assertIn("Daemon build failed (exit 1)", failed[0]["text"])
        self.assertIn(f"#{tid} Daemon change", failed[0]["text"])
        log = Path(self.daemon_state()["last"]["log"])
        self.assertIn("FAILED: launchctl kickstart exited 5", log.read_text())
        self.assertEqual(self.batch_notifications("delivered"), [])

    def test_a_failed_check_is_a_failed_delivery_with_a_push(self):
        self.env["FAKE_LAUNCHCTL_NO_START"] = "1"
        tid = self.app_ticket("web/src/x.tsx", title="Panel change")
        self.until_done(tid)
        self.settle_daemon()
        failed = self.batch_notifications("delivery_failed")
        self.assertEqual(len(failed), 1, failed)
        self.assertIn("FAILED: the daemon answers but did not restart",
                      Path(self.daemon_state()["last"]["log"]).read_text())

    def test_a_chat_mid_turn_keeps_it_pending_without_a_restart(self):
        conn = sqlite3.connect(self.chat_db)
        conn.execute("INSERT INTO chats VALUES ('a', 'Chat a', 'running')")
        conn.commit()
        conn.close()
        tid = self.app_ticket("daemon/server.py")
        self.until_done(tid)
        self.settle_daemon()
        st = self.daemon_state()
        self.assertIsNotNone(st["busy"], st)
        self.assertIn("'Chat a' (running)", st["busy"]["why"])
        self.assertFalse(self.launchctl_log.exists(), "restarted mid-turn")
        self.assertEqual(self.batch_notifications("delivery_failed"), [])


class ConfigTest(unittest.TestCase):
    def test_the_divan_daemon_delivery_is_declared_in_the_example(self):
        """No delivery is on by default (a delivery is a machine's own); config.example.json
        declares Divan's two the way an owner's config.json would."""
        self.assertEqual(config.DEFAULTS["deliveries"], [])
        divan = str(ROOT.parent)
        example = json.loads((ROOT / "config.example.json").read_text().replace("/path/to/divan", divan))
        cfg = {**config.DEFAULTS, **example}
        ds = {d["name"]: d for d in supervisor.deliveries_for(cfg, divan, "main")}
        self.assertEqual(sorted(ds), ["Divan app", "Divan daemon"])
        d = ds["Divan daemon"]
        self.assertEqual(d["paths"], ["daemon/", "web/"])
        self.assertIs(d["builds"], False)
        script = Path(d["cmd"][-1])
        self.assertEqual(script, SCRIPT)
        text = script.read_text()
        self.assertIn('"kickstart", "-k"', text)
        self.assertEqual(subprocess.run([sys.executable, "-m", "py_compile", str(script)]).returncode, 0)
        # the label is the one the daemon installs itself under, read from its own source
        main = (ROOT.parent / "daemon" / "divan" / "__main__.py").read_text()
        label = re.search(r'(?m)^PLIST_LABEL\s*=\s*"([^"]+)"', main).group(1)
        out = subprocess.run([sys.executable, "-c", "import runpy,sys; g=runpy.run_path(sys.argv[1]); print(g['LABEL'])",
                              str(script)], capture_output=True, text=True,
                             env={k: v for k, v in os.environ.items() if k != "DIVAN_LABEL"})
        self.assertEqual(out.stdout.strip(), label, out.stderr)
        # the app delivery is still the one the prompts name
        self.assertEqual(supervisor.delivery_for(cfg, divan, "main")["name"], "Divan app")

    def test_the_readme_describes_it(self):
        readme = (ROOT / "README.md").read_text()
        for text in ("Divan daemon", "deliver-divan-daemon.py", "DELIVERY-BUSY", "launchctl kickstart",
                     "--force"):
            self.assertIn(text, readme)


if __name__ == "__main__":
    unittest.main()
