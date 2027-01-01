"""End-to-end tests of the supervisor loop against the fake `claude` in tests/fakebin.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKE = ROOT / "tests" / "fakebin" / "claude"
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import reap, supervisor  # noqa: E402


def stop_leftovers(path: Path) -> list[str]:
    """Stop every process that runs inside `path` or names it, and return the ones still
    alive afterwards (pid and command line): empty when nothing outlived the stop."""
    if not reap.stop(reap.matching(reap.snapshot(), [path]), grace=2):
        return []
    return [f"{p.pid} {p.command[:120]}" for p in reap.matching(reap.snapshot(), [path])]


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


class LoopCase(unittest.TestCase):
    """A throwaway repo, state dir and config, with the fake `claude` wired in."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-test-"))
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "README.md").write_text("hello\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "init")
        self.state = self.tmp / "state"
        # the account triage runs on, with the agent it loads by name (see triage_agent_file)
        self.acct = self.tmp / "acct-a"
        self.install_hermes(self.acct)
        self.cfg = self.tmp / "config.json"
        self.cfg.write_text(json.dumps({
            # both notify paths off: these tests must never reach a phone
            "claude_bin": str(FAKE), "notify_cmd": [], "divan_push_cmd": [], "stale_minutes": 0, "max_crashes": 1,
            # every pass sweeps simulators: a test must never list, let alone delete, a real one
            "xcrun_bin": str(FAKE.parent / "xcrun"),
            # These cases drive the machine one pass at a time and read the state between
            # two of them — which account it fell over to, what a pause parked. A finished
            # run that wakes its own pass takes that control away and the reading is of a
            # state two moves later. The nudge is not what they are about; test_nudge.py
            # is where it is the subject, and there it is on.
            "nudge": False,
            "divan_db": "",         # never the live Divan database; test_limits sets its own
            "claude_accounts": [{"name": "a", "dir": str(self.acct)}],
            "max_runtime_minutes": {"worker": 60, "check": 60, "verifier": 60},
        }))
        self.env = {**os.environ, "USTABASI_STATE_DIR": str(self.state), "USTABASI_CONFIG": str(self.cfg),
                    "PYTHONPATH": str(ROOT),
                    # the network probe is faked: no test may depend on this Mac being online
                    "USTABASI_FAKE_NET": "up",
                    # and so is free space: on 14 Oct 2026 the Mac sat at 5 GB free, right on
                    # min_free_gb, the disk gate held every test ticket in `queued` and 90 cases
                    # failed on #251 for a reason none of them was about (test_disk_gate sets its own)
                    "USTABASI_FAKE_FREE_GB": "100",
                    # and so is machine load: this suite runs on the Mac the queue loads, and the
                    # load gate would hold every second test ticket behind the first on a real
                    # reading (test_load_gate sets its own)
                    "USTABASI_FAKE_LOAD": "0"}
        # USTABASI_ROLE too: a worker running this suite on its own ticket hands its role down,
        # and the CLI then refuses the edits test_hands_on makes as the owner
        for k in ("FAKE_WORKER_MODE", "FAKE_TRIAGE_MODE", "FAKE_VERIFIER_MODE",
                  "FAKE_BLOCKED_ON", "FAKE_SECRET", "USTABASI_ROLE", "USTABASI_ACCOUNT"):
            self.env.pop(k, None)

    @staticmethod
    def install_hermes(account_dir: Path) -> None:
        agents = account_dir / "agents"
        agents.mkdir(parents=True, exist_ok=True)
        (agents / "hermes.md").write_text("---\nname: hermes\n---\nYou are Hermes.\n")

    def tearDown(self):
        # A case that ends while a run is still going (a hung worker, a held delivery) used
        # to leave its `python -m ustabasi.wrap` and fake worker behind: one was found alive
        # five days later (#270). Everything that names this case's folder or runs inside it
        # is stopped first, and the case fails if any of it is still there afterwards.
        leftovers = stop_leftovers(self.tmp)
        # every case builds a repo, a state dir and worktrees under /var/folders; without
        # this they pile up there until the disk is full
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertEqual(leftovers, [], "processes of this case outlived it")

    def last_run_cmd(self, tid: int, stage: str) -> dict:
        """cmd.json of the newest run of that stage: argv and env, exactly as spawned."""
        base = self.state / "runs"
        runs = sorted(base.glob(f"{tid}-*/r*-{stage}-*/cmd.json"))
        self.assertTrue(runs, f"no {stage} run for #{tid}")
        return json.loads(runs[-1].read_text())

    def ticket_row(self, tid: int) -> dict:
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone())
        conn.close()
        return row

    def escalation_lines(self, tid: int) -> list[str]:
        """What went to the owner, off the column itself rather than out of `show`'s layout."""
        return [l for l in (self.ticket_row(tid)["escalation"] or "").splitlines() if l.strip()]

    def notifications(self, tid: int, kinds: tuple[str, ...] | None = None) -> list[dict]:
        """Every attempt to reach the owner about this ticket, as written down by notify.send."""
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM notifications WHERE ticket_id=? ORDER BY id", (tid,))]
        conn.close()
        return [r for r in rows if kinds is None or r["kind"] in kinds]

    def limit_account(self, name: str, seconds: float = 3600) -> None:
        """Mark a Claude account limited, the way handle_finished does when one runs out."""
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)",
                     (f"limit_until:{name}", str(time.time() + seconds)))
        conn.commit()
        conn.close()

    def pause_queue(self, seconds: float = 3600) -> None:
        """Pause the whole queue, the way handle_finished does once every account is limited."""
        import sqlite3
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)",
                     ("paused_until", str(time.time() + seconds)))
        conn.commit()
        conn.close()

    def wait_for_run_to_end(self, tid: int, stage: str, timeout: float = 20) -> None:
        """Block until that stage's newest run has written its exit code, without ticking."""
        deadline = time.time() + timeout
        pattern = f"{tid}-*/r*-{stage}-*/exit.code"
        while time.time() < deadline:
            if list((self.state / "runs").glob(pattern)):
                return
            time.sleep(0.2)
        self.fail(f"the {stage} run for #{tid} never finished")

    def commit_on_base(self, tid: int, path: str, text: str, msg: str, env=None) -> str:
        """Commit on the base branch behind a ticket's back, once its worktree exists — the
        human who pushed to main while the ticket was running. Returns the new base sha."""
        for _ in range(30):
            self.cli("tick", env=env)
            time.sleep(0.4)
            if "worktree /" in self.cli("show", str(tid)):
                break
        (self.repo / path).write_text(text)
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", msg)
        return self.base_sha()

    def dirty_a_file_the_branch_touches(self, text: str = "edited by a human meanwhile\n") -> None:
        """A checkout someone is busy in, in the one way git itself refuses a merge for: the
        fake worker rewrites feature.txt, so main gets a feature.txt of its own and then an
        uncommitted edit to it. Call it before the ticket's worktree exists."""
        (self.repo / "feature.txt").write_text("feature v0\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "feature v0")
        (self.repo / "feature.txt").write_text(text)

    def base_sha(self) -> str:
        return subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()

    def notes_events_escalation(self, tid: int) -> str:
        """Everything a person or the next agent ever reads off this ticket, as one blob."""
        show = self.cli("show", str(tid), "--events", "100")
        return show + self.cli("ls", "--all")

    def cli(self, *args, env=None, check=True):
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", *args], cwd=ROOT, env=env or self.env,
                           capture_output=True, text=True)
        if check and r.returncode != 0:
            self.fail(f"cli {args} failed: {r.stdout}\n{r.stderr}")
        return r.stdout

    def ticket(self, **card):
        spec = {"title": "Fake feature", "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": "add feature.txt", "done_criteria": ["feature.txt exists", "has a test"],
                         "verify_cmd": "test -f feature.txt", **card}}
        p = self.tmp / "t.json"
        p.write_text(json.dumps(spec))
        out = self.cli("add", "--json", str(p))
        return int(out.split("#")[1].split()[0])

    def status(self, tid):
        out = self.cli("show", str(tid))
        return out.splitlines()[0]

    def _cfg(self, **over):
        """Override config keys for one case, on top of the throwaway config from setUp."""
        cfg = json.loads(self.cfg.read_text())
        cfg.update(over)
        self.cfg.write_text(json.dumps(cfg))
        return cfg

    def finished_runs(self, tid: int) -> int:
        """How many stage runs of this ticket have written an exit code so far."""
        return len(list((self.state / "runs").glob(f"{tid}-*/*/exit.code")))

    def tick_and_settle(self, tid, env=None, timeout: float = 30) -> str:
        """One pass, then wait for whatever that pass started. Returns the status line.

        A tick starts a stage and returns; the stage itself runs in its own process. Sleeping
        a fixed fraction of a second and hoping it has finished makes the number of ticks a
        case needs depend on how busy the Mac is, which is how these tests came to fail about
        once in two runs (29 Sep 2026: `'[done' not found in '#1 Fake feature [queued]'` —
        the queue was right, the test was early). The wait is on the run's own exit code
        rather than on the ticket's status, because with `nudge` off the status stays
        `running` until the *next* pass reaps it: waiting for it to change would wait for
        the thing this call is supposed to make safe to do.
        """
        before = self.finished_runs(tid)
        self.cli("tick", env=env)
        head = self.status(tid)
        if "running" not in head:
            return head
        deadline = time.time() + timeout
        while time.time() < deadline and self.finished_runs(tid) <= before:
            time.sleep(0.05)
        return self.status(tid)

    def run_until(self, tid, wanted, ticks=30, env=None):
        head = self.status(tid)
        for _ in range(ticks):
            head = self.tick_and_settle(tid, env=env)
            if any(w in head for w in wanted):
                return head
        self.fail(f"never reached {wanted}; last: {head}\n{self.cli('show', str(tid))}")


class RunDirTest(unittest.TestCase):
    """Two runs of the same stage must never share a directory.

    stdout.log is opened for append, so a shared directory means the second run reads the
    first one's output as its own — and the first thing the supervisor looks for in that
    output is a `rate_limit_event`. A retry after a run that died in under a second then
    paused the whole queue on a limit nobody had hit.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-rundir-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_same_second_runs_get_their_own_directories(self):
        dirs = [supervisor.new_run_dir(self.tmp / "1-slug", 1, "worker") for _ in range(3)]
        self.assertEqual(len(set(dirs)), 3, dirs)
        for i, d in enumerate(dirs):
            (d / "stdout.log").write_text(f"run {i}\n")
        self.assertEqual([(d / "stdout.log").read_text() for d in dirs],
                         ["run 0\n", "run 1\n", "run 2\n"])

    def test_the_name_still_says_round_and_stage(self):
        d = supervisor.new_run_dir(self.tmp / "1-slug", 2, "verifier")
        self.assertTrue(d.name.startswith("r2-verifier-"), d.name)


class LoopTest(LoopCase):
    def test_two_rounds_then_done(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[done", head, show)
        self.assertIn("r2]", head, "verifier should have bounced round 1 (no test) and passed round 2")
        self.assertIn("has a test: untested", show)
        # the worktree went with the merge (test_autoclean); the branch is what is left of it
        branch = self.ticket_row(tid)["branch"]
        self.assertTrue((self.repo / "test_feature.txt").exists())
        log = subprocess.run(["git", "-C", str(self.repo), "log", "--oneline", f"main..{branch}"],
                             capture_output=True, text=True)
        self.assertEqual(log.returncode, 0, log.stderr)
        self.assertEqual(log.stdout.strip(), "", "after the auto-merge main should contain every ticket commit")
        # default_allowed = ["merge"]: verifier pass -> supervisor merged into main in the repo itself
        self.assertIn("merged into main", show)
        main_log = subprocess.run(["git", "-C", str(self.repo), "log", "--oneline", "-1"], capture_output=True, text=True).stdout
        self.assertIn(f"Merge ustabasi #{tid}", main_log)
        self.assertTrue((self.repo / "feature.txt").exists())

    def test_merge_refused_when_repo_dirty(self):
        """Work that never reached main is not done: once the wait for the checkout is
        spent, it goes red and says what is left."""
        self._cfg(merge_retry_minutes=0)
        self.dirty_a_file_the_branch_touches()
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[blocked", head, show)
        self.assertIn("merge skipped", show)
        self.assertIn("uncommitted changes", show)
        self.assertIn("feature.txt", show)           # git named the file in the way
        self.assertIn("WORK IS DONE", show)          # the note the resuming worker reads
        self.assertEqual((self.repo / "feature.txt").read_text(), "edited by a human meanwhile\n")

    def test_a_file_left_outside_commits_holds_the_merge_and_stays(self):
        """A new file the worker never added passes a check that runs in the worktree: the
        merge is refused naming it, nothing reaches main, and the worktree keeps it."""
        self._cfg(merge_retry_minutes=0)
        tid = self.ticket(goal="add feature.txt FAKE_FILE=feature.txt FAKE_LOOSE=helper.py",
                          verify_cmd="test -f feature.txt && test -f helper.py")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[blocked", head, show)
        self.assertIn("worker left work outside commits: helper.py", show)
        self.assertNotIn("Merge ustabasi", subprocess.run(
            ["git", "-C", str(self.repo), "log", "--oneline"], capture_output=True, text=True).stdout)
        wt = Path(self.ticket_row(tid)["worktree"])
        self.assertTrue((wt / "helper.py").exists(), show)

    def test_a_busy_checkout_is_waited_out_not_escalated(self):
        """#105, 2 Oct 2026: a chat was mid-commit in the main checkout, the merge was
        skipped and the ticket sat red for 18 minutes over a state that cleared in four."""
        self.dirty_a_file_the_branch_touches("a chat is editing this right now\n")
        tid = self.ticket()
        head = self.run_until(tid, ["merge r", "[done", "[blocked", "[failed"])
        self.assertIn("[queued", head)
        self.assertEqual(self.notifications(tid, ("blocked",)), [])

        subprocess.run(["git", "-C", str(self.repo), "checkout", "feature.txt"], check=True)
        self.cli("tick")
        show = self.cli("show", str(tid))
        self.assertIn("[done", self.status(tid), show)
        self.assertIn("merged into main", show)
        self.assertNotIn("WORK IS DONE", show)

    def _move_main(self, path: str, text: str, msg: str):
        """Commit on main behind the ticket's back, once its worktree exists."""
        self.commit_on_base(1, path, text, msg)

    def test_a_branch_merely_behind_main_still_lands(self):
        """main moving on is the normal case, not a conflict: the base is merged into the
        branch in the worktree first, and the ticket lands without anyone being woken."""
        tid = self.ticket()
        self._move_main("OTHER.md", "someone else shipped this\n", "unrelated work on main")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[done", head, show)
        self.assertIn("merged into main", show)
        self.assertTrue((self.repo / "feature.txt").exists())
        self.assertTrue((self.repo / "OTHER.md").exists())

    def test_a_real_conflict_blocks_the_ticket_and_leaves_main_alone(self):
        """The conflict is discovered in the worktree, named, and handed to the owner — not
        attempted blindly against main and then forgotten under a green tick.

        The default fake worker never merges anything, so the merge-only round the supervisor
        starts first (test_automerge.py) comes back with the conflict still there: this is what
        a conflict nobody could resolve looks like from the owner's end."""
        tid = self.ticket()
        before = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                capture_output=True, text=True).stdout.strip()
        self._move_main("feature.txt", "a human wrote a different feature\n", "conflicting work on main")
        after = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                               capture_output=True, text=True).stdout.strip()
        self.assertNotEqual(before, after)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[blocked", head, show)
        self.assertIn("merge blocked", show)
        self.assertIn("feature.txt", show)                    # the conflict is named
        self.assertIn("WORK IS DONE", show)
        self.assertEqual(after, subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                               capture_output=True, text=True).stdout.strip(),
                         "main must be exactly where the human left it")
        self.assertEqual("a human wrote a different feature\n", (self.repo / "feature.txt").read_text())

    def test_no_merge_when_card_says_no_merge(self):
        tid = self.ticket(allowed=["no-merge"])  # the one way a card takes merge away (test_allowed.py)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.cli("show", str(tid))
        self.assertIn("[done", head, show)
        self.assertNotIn("merged into", show)
        self.assertFalse((self.repo / "feature.txt").exists())

    def test_hang_is_killed_then_failed(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        self.cli("tick", env=env)
        self.assertIn("[running", self.status(tid))
        time.sleep(1.2)
        self.cli("tick", env=env)          # stale -> killed -> requeued (crash 1)
        show = self.cli("show", str(tid))
        self.assertIn("stuck", show)
        self.cli("tick", env=env)          # restarted
        time.sleep(1.2)
        self.cli("tick", env=env)          # stale again -> crashes 2 > max 1 -> failed
        self.assertIn("[failed", self.status(tid))
        # Nothing this ticket started is still up. Asked of the pids the supervisor itself
        # recorded rather than of `pgrep fakebin/claude`, which also matches the runs of
        # any other checkout or any other test process on this machine.
        started = [int(m) for m in re.findall(r"pid (\d+)", self.cli("show", str(tid)))]
        self.assertTrue(started, "no run was ever started")
        for _ in range(50):                       # a killed leader takes a moment to be reaped
            left = [pid for pid in started if supervisor._group_alive(pid)]
            if not left:
                break
            time.sleep(0.1)
        self.assertEqual(left, [], f"orphan process groups: {left}")

    def test_limit_pauses_queue(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit"}
        self.cli("tick", env=env)
        time.sleep(0.6)
        self.cli("tick", env=env)
        ls = self.cli("ls")
        self.assertIn("PAUSED", ls)
        self.assertIn("[queued", self.status(tid))
        self.cli("resume")
        self.assertNotIn("PAUSED", self.cli("ls"))

    def test_one_pause_of_every_account_is_told_once(self):
        """Each refused ticket and each hourly retry used to send its own "all accounts
        limited": 11 of 25 notices in two days, none of them news."""
        cfg = json.loads(self.cfg.read_text())
        cfg["limit_wait_minutes"] = 0          # as on the main Mac: never wait, pause
        self.cfg.write_text(json.dumps(cfg))
        first = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit"}
        self.cli("tick", env=env)
        time.sleep(0.6)
        self.cli("tick", env=env)
        self.assertIn("PAUSED", self.cli("ls"))
        self.cli("resume")
        second = self.ticket()
        for _ in range(2):
            self.cli("tick", env=env)
            time.sleep(0.6)
        self.cli("tick", env=env)
        told = self.notifications(first, ("limit",)) + self.notifications(second, ("limit",))
        self.assertEqual(len(told), 1, told)

    def test_real_rate_limit_event_pauses_until_reset(self):
        tid = self.ticket()
        reset = int(time.time()) + 40 * 60
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_RESETS_AT": str(reset)}
        self.cli("tick", env=env)
        time.sleep(0.6)
        self.cli("tick", env=env)
        ls = self.cli("ls")
        self.assertIn("PAUSED", ls)
        self.assertIn(time.strftime("%H:%M", time.localtime(reset + 120)), ls)
        self.assertIn("[queued", self.status(tid))
        self.assertNotIn("crash", self.cli("show", str(tid)))
        self.cli("resume")

    def test_a_report_that_talks_about_rate_limits_is_not_a_rate_limit(self):
        """A worker whose own report says "429" / "session limit resets" finished fine. Reading
        its words as a limit paused the queue 31 times on 2026-09-28 and burnt the account
        rotation for nothing."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit_wordy"}
        head = self.run_until(tid, ["[done", "[failed", "[blocked"], env=env)
        self.assertIn("[done", head)
        self.assertNotIn("PAUSED", self.cli("ls", "--all"))
        show = self.cli("show", str(tid))
        self.assertNotIn("limited until", show)
        self.assertNotIn("switching to", show)

    def test_limit_on_first_account_falls_over_to_second(self):
        cfg = json.loads(self.cfg.read_text())
        cfg["claude_accounts"] = [{"name": "a", "dir": str(self.tmp / "acct-a")}, {"name": "b", "dir": str(self.tmp / "acct-b")}]
        self.cfg.write_text(json.dumps(cfg))
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
               "FAKE_RESETS_AT": str(int(time.time()) + 3600)}
        # limit → second account → check → verifier → second round: eight stage boundaries,
        # and one tick moves exactly one of them because `settle` waits for the stage it
        # started rather than for a fixed fraction of a second.
        self.run_until(tid, ["[done", "[failed", "[blocked"], env=env)
        show = self.cli("show", str(tid))
        self.assertIn("[done", self.status(tid))
        self.assertIn("switching to b", show)
        self.assertIn("account b", show)
        # the conversation travels with the ticket, so the second account is not a stranger
        # and does not have to be told what is already committed
        self.assertIn("resuming session", show)
        self.assertNotIn("cut off by a usage limit", show)
        prompt = (self.state / "runs" / f"{tid}-r1-worker.prompt").read_text()
        self.assertIn("SAME SESSION, CONTINUED", prompt)
        ls = self.cli("ls", "--all")
        self.assertNotIn("PAUSED", ls)
        self.assertIn("a limited until", ls)
        self.assertIn("b ok", ls)

    def test_note_requeues_blocked_and_reaches_worker(self):
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "crash"}
        self.run_until(tid, ["[failed"], env=env)
        self.assertIn("[failed", self.status(tid))
        self.cli("note", str(tid), "try again, deps were missing")
        self.assertIn("[queued", self.status(tid))
        head = self.run_until(tid, ["[done", "[failed", "[blocked"])
        self.assertIn("[done", head)
        prompt = list((self.state / "runs").glob(f"{tid}-r*-worker.prompt"))
        self.assertTrue(any("deps were missing" in p.read_text() for p in prompt))


class SessionTest(LoopCase):
    """What an interrupted run costs. Before sessions were kept, a worker killed at the
    runtime ceiling came back knowing nothing and redid the work it had already done —
    ticket #5 spent about ten of its twenty-one hours that way (2026-09-28)."""

    def _wait_for_transcript(self, tid: int, timeout: float = 20) -> None:
        """Until the running session has written its transcript. A run is only resumed when
        its transcript exists (_session_args), and under scripts/test.sh's six parallel
        modules the fake claude could still be starting when a fixed 0.6s sleep ran out:
        the test killed it first and the replacement rightly got a new session."""
        sid = self.ticket_row(tid)["session_id"]
        deadline = time.time() + timeout
        while time.time() < deadline and not list(self.tmp.glob(f"acct-*/projects/*/{sid}.jsonl")):
            time.sleep(0.1)

    def _wait_for_resume(self, tid: int, env: dict, timeout: float = 20) -> list[str]:
        """argv of the newest worker run once it resumes a session, or of the newest run at
        the deadline. Re-ticks every few seconds: a pass may land before the old run is gone."""
        deadline, retick = time.time() + timeout, time.time() + 3
        argv: list[str] = []
        while time.time() < deadline:
            time.sleep(0.3)
            argv = self.last_run_cmd(tid, "worker")["argv"]
            if "--resume" in argv:
                break
            if time.time() > retick:
                self.cli("tick", env=env)
                retick = time.time() + 3
        return argv

    def test_a_killed_worker_comes_back_into_the_same_session(self):
        self._cfg(stale_minutes=0, max_crashes=3)
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        self.cli("tick", env=env)                      # starts, then sits there silent
        time.sleep(0.6)
        first = self.last_run_cmd(tid, "worker")["argv"]
        sid = self.ticket_row(tid)["session_id"]
        self.assertTrue(sid, "the first run has to record which session it is in")
        self.assertIn("--session-id", first)
        self.assertEqual(first[first.index("--session-id") + 1], sid)
        self._wait_for_transcript(tid)
        # silent and idle -> killed, and the replacement starts in the same pass. Waited
        # for rather than slept on: with six modules running at once (scripts/test.sh) the
        # replacement can take longer than a fixed 0.6s to be spawned (#345's check)
        self.cli("tick", env=env)
        second = self._wait_for_resume(tid, env)
        self.assertIn("--resume", second, f"a restarted worker must resume its session: {second}")
        self.assertEqual(second[second.index("--resume") + 1], sid)
        self.assertEqual(self.ticket_row(tid)["session_id"], sid, "the session id must not change")
        prompt = (self.state / "runs" / f"{tid}-r1-worker.prompt").read_text()
        self.assertIn("SAME SESSION, CONTINUED", prompt)
        self.assertIn("do NOT start over", prompt)

    def test_a_run_lost_to_a_mac_restart_resumes_without_counting_as_a_crash(self):
        self._cfg(stale_minutes=60, max_crashes=1)
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "hang"}
        self.cli("tick", env=env)
        time.sleep(0.6)
        self._wait_for_transcript(tid)
        row = self.ticket_row(tid)
        os.killpg(row["pid"], signal.SIGKILL)                 # what a reboot does to it
        time.sleep(0.3)
        rebooted = {**env, "USTABASI_BOOT_TIME": str(time.time())}
        self.cli("tick", env=rebooted)
        argv = self._wait_for_resume(tid, rebooted)
        after = self.ticket_row(tid)
        self.assertEqual(after["crashes"], 0)
        self.assertIn("--resume", argv)
        self.assertIn("the Mac restarted while worker ran", self.cli("show", str(tid), "--events", "50"))

    def test_a_silent_but_working_run_is_left_alone(self):
        """Silence is not a hang. A worker waiting on a 40-minute test suite prints nothing
        for 40 minutes; killing it there is what threw away #5's green run."""
        self._cfg(stale_minutes=0, idle_cpu_percent=1.0)
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "busy", "FAKE_BUSY_SECONDS": "25"}
        self.cli("tick", env=env)
        time.sleep(1.5)
        for _ in range(3):
            self.cli("tick", env=env)
            time.sleep(0.5)
        show = self.cli("show", str(tid))
        self.assertIn("[running", self.status(tid), show)
        self.assertNotIn("stuck", show)
        self.assertEqual(self.ticket_row(tid)["crashes"], 0)

    def test_the_ceiling_asks_for_a_wrap_up_instead_of_killing(self):
        """At the ceiling the run is asked to stop and report. Killing it outright loses
        everything it had not committed, which is the whole reason this exists."""
        self._cfg(stale_minutes=60, max_runtime_minutes={"worker": 0, "check": 60, "verifier": 60})
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "wrap_on_ask"}
        self.cli("tick", env=env)
        time.sleep(0.8)
        self.cli("tick", env=env)                      # over the ceiling -> asked to wrap up
        show = self.cli("show", str(tid))
        self.assertIn("asked to wrap up", show, show)
        self.assertNotIn("stuck", show)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        show = self.cli("show", str(tid))
        self.assertIn("stopped when asked", show, "the report it wrote under grace has to be kept")
        wt = self.ticket_row(tid)["worktree"]
        log = subprocess.run(["git", "-C", wt, "log", "--oneline", "main..HEAD"],
                             capture_output=True, text=True).stdout
        self.assertIn("stopped when asked", log, "and so does the commit it made")

    def test_say_reaches_the_session_that_is_working(self):
        """`ustabasi say` lands inside the run, not in a note the next run may or may not read."""
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "echo_said"}
        self.cli("tick", env=env)
        time.sleep(1.0)
        out = self.cli("say", str(tid), "stop chasing the avatar row")
        self.assertIn("delivered", out, out)
        self.wait_for_run_to_end(tid, "worker")
        self.cli("tick", env=env)
        show = self.cli("show", str(tid))
        self.assertIn("stop chasing the avatar row", show)

    def test_say_falls_back_to_a_note_when_nothing_is_listening(self):
        tid = self.ticket()
        out = self.cli("say", str(tid), "read the ADR first")
        self.assertIn("recorded as a note", out, out)
        self.assertIn("read the ADR first", self.cli("show", str(tid)))

    def test_a_limit_that_lifts_soon_is_waited_out_not_switched(self):
        """Half an hour of waiting costs nothing; moving accounts costs a session move."""
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.tmp / "acct-a")},
                                   {"name": "b", "dir": str(self.tmp / "acct-b")}])
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
               "FAKE_RESETS_AT": str(int(time.time()) + 8 * 60)}
        self.cli("tick", env=env)
        time.sleep(0.8)
        self.cli("tick", env=env)
        show = self.cli("show", str(tid))
        self.assertIn("waiting it out", show, show)
        self.assertNotIn("switching to", show)
        # the ticket waits for its account, and only it: b runs the rest (test_limits.OneAccountTest)
        self.assertIsNotNone(self.ticket_row(tid)["wake_at"])
        self.assertNotIn("PAUSED", self.cli("ls"))
        self.assertIn("[queued", self.status(tid))

    def test_a_session_that_moves_account_replaces_the_handoff_note(self):
        """When the conversation itself can travel, the next run does not need to be told
        what was already done — it remembers."""
        self._cfg(claude_accounts=[{"name": "a", "dir": str(self.tmp / "acct-a")},
                                   {"name": "b", "dir": str(self.tmp / "acct-b")}])
        self.install_hermes(self.tmp / "acct-b")
        tid = self.ticket()
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
               "FAKE_RESETS_AT": str(int(time.time()) + 3600)}
        self.cli("tick", env=env)
        time.sleep(0.8)
        self.cli("tick", env=env)
        show = self.cli("show", str(tid))
        self.assertIn("switching to b", show, show)
        self.assertNotIn("cut off by a usage limit", show,
                         "the session travelled, so the stranger's note is not needed")
        row = self.ticket_row(tid)
        moved = Path(self.tmp / "acct-b") / "projects"
        self.assertTrue(list(moved.glob(f"*/{row['session_id']}.jsonl")),
                        "the transcript has to be copied into the account that takes over")


class ProcessGroupTest(unittest.TestCase):
    """A stage run has to take its child down with it.

    The supervisor kills a stuck run by signalling its process group. A claude forked a
    microsecond after that signal was delivered never receives it, and used to survive
    the leader by ten minutes with nothing left to kill it — a leak the loop tests only
    noticed when the leftovers happened to overlap with the next run.
    """

    def test_the_wrapper_takes_its_child_down_with_it(self):
        tmp = Path(tempfile.mkdtemp(prefix="ustabasi-wrap-"))
        marker = tmp / "child.up"
        (tmp / "cmd.json").write_text(json.dumps({
            "argv": [sys.executable, "-c",
                     f"import pathlib, time; pathlib.Path({str(marker)!r}).write_text('up'); time.sleep(300)"],
            "cwd": str(tmp), "env": {}, "stdin_file": None}))
        proc = subprocess.Popen([sys.executable, "-m", "ustabasi.wrap", str(tmp)], cwd=ROOT,
                                env={**os.environ, "PYTHONPATH": str(ROOT)}, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(200):
                if marker.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "the child never started")
            # Only the leader, as if the child had been forked just after the group kill.
            os.kill(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
            for _ in range(100):
                if not supervisor._group_alive(proc.pid):
                    break
                time.sleep(0.1)
            self.assertFalse(supervisor._group_alive(proc.pid),
                             "the child outlived the run it belonged to")
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
