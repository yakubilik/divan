"""Commits pushed to main outside the queue run the repo's local CI too.

On 22 Dec 2026 navi's last local CI ran on 8057056 (#267); the 19 commits Divan chats pushed
to the same main after it never ran `make ci`, because only a ticket's own landing ever
queued local CI. Now the tick looks at the remote main of every repo with `local_ci` (at
most every `outside_push_check_minutes`), and once it has stayed put for
`outside_push_quiet_minutes` with commits no ticket of the queue landed, hands its newest
commit to the same local CI queue as a ticketless item.

Covers:
- an outside push, once the quiet window has passed, gives one ticketless pending item and
  one local CI run on that commit; a second push inside the window coalesces into it;
- nothing is queued for a commit already tested, running, pending, under a ticket's own open
  CI watch, or behind the last tested one, nor before `outside_push_check_minutes`;
- a repo whose CI GitHub runs: nothing local when GitHub ran the commit (green or a real
  failure), a local run when GitHub refused it for billing or showed no run in time;
- a red ticketless run rings one ticketless `ci` bell naming the range and the commits; a
  green one rings nothing; a run covering a ticket too rings the ticket's bell, which lists
  the outside commits;
- `_start_local_ci` and `_record_local_ci_outcome` take a ticketless item.

The remote is a bare repo on disk (a GitHub URL with a push URL into it for the GitHub
cases), "elsewhere" is a second clone of it standing in for a chat or another Mac, and gh is
tests/fakebin's. No real `make ci` runs and nothing reaches GitHub.

Run: python3 -m unittest discover -s tests -p test_local_ci_push.py -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_ci_watch import run  # noqa: E402
from test_local_ci import BILLING_ANNOTATION, LocalCiCase  # noqa: E402
from test_loop import _git  # noqa: E402
from ustabasi import config, db, supervisor  # noqa: E402

WHY = "pushed outside the queue"


def _out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


class PushCase(LocalCiCase):
    def setUp(self):
        super().setUp()
        home = self.tmp / "divan-home"
        home.mkdir()
        self.env = {**self.env, "DIVAN_HOME": str(home)}
        self.elsewhere = self.tmp / "elsewhere"
        self.bare: Path | None = None

    # -- the remote and the pushes nobody's ticket made

    def plain_remote(self) -> Path:
        """origin is a bare repo on disk: no GitHub, so local CI is the only CI."""
        bare = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        _git(self.repo, "remote", "add", "origin", str(bare))
        _git(self.repo, "push", "-q", "origin", "main")
        self.bare = bare
        return bare

    def github(self) -> Path:
        """origin is a GitHub URL whose pushes (and so the look at main) go to a bare repo."""
        self.bare = self.github_remote()
        return self.bare

    def push_outside(self, name: str, subject: str | None = None, author: str = "Chat Agent") -> str:
        """Commit on another clone of the remote and push it to main: a Divan chat, the owner's
        own session, another Mac. Returns the pushed sha."""
        if not self.elsewhere.exists():
            subprocess.run(["git", "clone", "-q", str(self.bare), str(self.elsewhere)], check=True,
                           capture_output=True)
        else:
            _git(self.elsewhere, "fetch", "-q", "origin")
            _git(self.elsewhere, "reset", "-q", "--hard", "origin/main")
        (self.elsewhere / name).write_text(f"{name}\n")
        _git(self.elsewhere, "add", "-A")
        _git(self.elsewhere, "-c", f"user.name={author}", "-c", "user.email=chat@example.com",
             "commit", "-qm", subject or f"Add {name}")
        _git(self.elsewhere, "push", "-q", "origin", "HEAD:main")
        return _out(self.elsewhere, "rev-parse", "HEAD")

    def rewind_remote(self, sha: str) -> None:
        _git(self.elsewhere, "push", "-q", "-f", "origin", f"{sha}:main")

    # -- the repo's local CI state

    def key(self) -> str:
        return f"local_ci:{self.repo.resolve()}"

    def state_of(self) -> dict:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        row = conn.execute("SELECT value FROM meta WHERE key=?", (self.key(),)).fetchone()
        conn.close()
        return json.loads(row[0]) if row else {}

    def set_state(self, **over) -> None:
        st = {**self.state_of(), **over}
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (self.key(), json.dumps(st)))
        conn.commit()
        conn.close()

    def age_outside(self, minutes: float, *, looked: bool = False) -> None:
        """As if the sha the last look saw had been there `minutes` longer (and, with `looked`,
        as if that look had been `minutes` ago)."""
        st = self.state_of()
        seen = dict(st.get("outside") or {})
        seen["since"] = float(seen["since"]) - minutes * 60
        if looked:
            seen["looked"] = float(seen["looked"]) - minutes * 60
        self.set_state(outside=seen)

    def pushes(self) -> list[dict]:
        return [it for it in self.state_of().get("pending") or [] if not it.get("ticket")]

    def live(self) -> tuple[str, str, str]:
        """What the live checkout is: HEAD, the branch it is on, its status."""
        return (_out(self.repo, "rev-parse", "HEAD"), _out(self.repo, "symbolic-ref", "HEAD"),
                _out(self.repo, "status", "--porcelain"))

    def log_text(self) -> str:
        p = self.state / "supervisor.log"
        return p.read_text() if p.exists() else ""

    def fail_script(self) -> Path:
        script = self.tmp / "fail.sh"
        script.write_text("#!/bin/sh\necho 'FAILED tests/test_auth.py::test_login'\n"
                          "echo '1 failed in 0.4s'\nexit 1\n")
        return script


class OutsidePushQueuedTest(PushCase):
    def test_one_run_on_the_newest_commit_once_main_stays_put(self):
        shas = self.tmp / "tested.txt"
        self._cfg(slots=0, outside_push_check_minutes=0,
                  local_ci={str(self.repo): f"git rev-parse HEAD >> {shas}"})
        self.plain_remote()
        init = self.base_sha()
        live = self.live()

        # the first look only says where counting starts: nothing was ever tested here
        self.cli("tick")
        st = self.state_of()
        self.assertEqual(st["outside"]["base"], init)
        self.assertEqual(st.get("pending"), [])

        # a push, then another inside the quiet window: seen, nothing queued yet
        a1 = self.push_outside("a1.txt")
        self.cli("tick")
        self.assertEqual(self.state_of()["outside"]["sha"], a1)
        self.assertEqual(self.state_of()["pending"], [])
        a2 = self.push_outside("a2.txt")
        self.cli("tick")
        self.assertEqual(self.state_of()["outside"]["sha"], a2)
        self.assertEqual(self.state_of()["pending"], [], "queued inside the quiet window")

        # main stayed on a2 past outside_push_quiet_minutes (10): one ticketless item, on a2
        self.age_outside(11)
        self.cli("tick")                       # slots 0: queued, not started
        pending = self.state_of()["pending"]
        self.assertEqual(len(pending), 1, pending)
        item = pending[0]
        self.assertIsNone(item["ticket"])
        self.assertEqual((item["sha"], item["why"], item["source"]), (a2, WHY, "push"))
        self.assertIn(f"{a2[:10]} {WHY}", self.cli("ls"))
        self.cli("tick")
        self.assertEqual(len(self.state_of()["pending"]), 1, "a later look queued it again")

        self._cfg(slots=1)
        self.cli("tick")
        running = self.state_of()["running"]
        self.assertEqual(running["sha"], a2)
        self.assertEqual(running["tickets"], [])
        self.assertIn("running", self.cli("ls"))
        self.wait_for_local_ci(1)
        self.cli("tick")
        self.cli("tick")

        self.assertEqual(shas.read_text().split(), [a2], "one run, on the newest commit")
        st = self.state_of()
        self.assertEqual(st["last_sha"], a2)
        self.assertEqual((st["pending"], st["running"]), ([], None))
        self.assertEqual(st["last_run"]["conclusion"], "success")
        self.assertIn(f"last tested {a2[:10]}: ok", self.cli("ls"))
        self.assertIn(f"at {a2[:10]} ({WHY}): success", self.log_text())
        self.assertEqual(self.all_ci_notifications(), [], "a green run tells nobody")

        # the live checkout was only read: same HEAD, same branch, clean, no extra worktree
        self.assertEqual(self.live(), live)
        self.assertEqual(self.worktrees(), [self.repo.resolve()])


class NothingQueuedTest(PushCase):
    def test_covered_commits_and_the_look_interval(self):
        self._cfg(slots=0, outside_push_check_minutes=0, outside_push_quiet_minutes=0,
                  local_ci={str(self.repo): {"cmd": "true", "only": True}})
        self.plain_remote()
        self.cli("tick")                       # the baseline

        def settled(sha: str, pending: list | None = None) -> None:
            st = self.state_of()
            self.assertEqual(st["outside"]["done"], sha)
            self.assertEqual(st["pending"], pending or [])

        # the remote sha is the last tested one
        a1 = self.push_outside("a1.txt")
        self.set_state(last_sha=a1)
        self.cli("tick")
        settled(a1)

        # ... the sha a local run is on right now
        a2 = self.push_outside("a2.txt")
        sleeper = subprocess.Popen(["sleep", "120"])
        try:
            (self.tmp / "fake-run").mkdir()
            self.set_state(running={"pid": sleeper.pid, "run_dir": str(self.tmp / "fake-run"),
                                    "sha": a2, "tickets": [], "cmd": "true", "why": "test",
                                    "started": time.time()})
            self.cli("tick")
            settled(a2)
        finally:
            sleeper.kill()
            sleeper.wait()
        self.set_state(running=None, last_sha=a2)

        # ... the sha of a pending item
        a3 = self.push_outside("a3.txt")
        held = [{"ticket": 99, "sha": a3, "why": "test"}]
        self.set_state(pending=held)
        self.cli("tick")
        settled(a3, held)
        self.set_state(pending=[], last_sha=a3)

        # ... the ci_sha of a ticket whose own CI watch is still open
        a4 = self.push_outside("a4.txt")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        now = time.time()
        conn.execute("INSERT INTO tickets (slug, title, card, repo, status, stage, created_at, updated_at, "
                     "ci_sha, ci_since) VALUES ('watched', 'Watched', '{}', ?, 'done', 'verifier', ?, ?, ?, ?)",
                     (str(self.repo), now, now, a4, now))
        conn.commit()
        conn.close()
        self.cli("tick")
        settled(a4)

        # ... an ancestor of the last tested commit: main was rewound. A tested commit is in
        # the object store (its run fetched it), so it is here too.
        self.set_state(last_sha=a4)
        _git(self.repo, "fetch", "-q", "origin")
        self.rewind_remote(a2)
        self.cli("tick")
        settled(a2)
        self.assertIn("went back to", self.log_text())
        self.assertEqual(self.pushes(), [])

        # and no look at all before outside_push_check_minutes since the previous one
        self._cfg(outside_push_check_minutes=10)
        self.rewind_remote(a4)
        a5 = self.push_outside("a5.txt")
        self.cli("tick")
        self.assertEqual(self.state_of()["outside"]["sha"], a2, "looked again within 10 minutes")
        self.assertEqual(self.pushes(), [])

        # the control: once a look is due, the same commit is queued
        self.age_outside(11, looked=True)
        self.cli("tick")
        self.assertEqual([it["sha"] for it in self.pushes()], [a5])
        self.assertEqual(self.pushes()[0]["reason"], "configured local-only")


class GitHubRepoTest(PushCase):
    def test_local_ci_only_when_github_could_not_run_the_commit(self):
        self._cfg(slots=0, outside_push_check_minutes=0, outside_push_quiet_minutes=0,
                  local_ci={str(self.repo): "true"})
        self.github()
        self.cli("tick")                       # the baseline

        # GitHub ran it, green: nothing local
        g1 = self.push_outside("g1.txt")
        self.set_runs({g1: [run("merge-gate", rid=1)]})
        self.cli("tick")
        self.assertEqual(self.state_of()["outside"]["done"], g1)
        self.assertEqual(self.pushes(), [])
        call = [c for c in self.gh_calls() if c[:2] == ["run", "list"]][-1]
        self.assertEqual(call[call.index("--commit") + 1], g1)
        self.assertEqual(call[call.index("--repo") + 1], "owner/sample")

        # GitHub ran it and a real step failed: still GitHub's result, nothing local
        g2 = self.push_outside("g2.txt")
        self.set_runs({g2: [run("merge-gate", conclusion="failure", rid=2)]})
        self.cli("tick")
        self.assertEqual(self.state_of()["outside"]["done"], g2)
        self.assertEqual(self.pushes(), [])

        # GitHub refused to start it for billing: local CI
        g3 = self.push_outside("g3.txt")
        self.set_runs({g3: [{**run("merge-gate", conclusion="failure", rid=3),
                             "annotations": [BILLING_ANNOTATION]}]})
        self.cli("tick")
        self.assertEqual([it["sha"] for it in self.pushes()], [g3])
        self.assertIn("billing/spending limit", self.pushes()[0]["reason"])
        self.set_state(pending=[])

        # no run at all: waited for within ci_watch_minutes (45), then local CI
        g4 = self.push_outside("g4.txt")
        self.set_runs({})
        self.cli("tick")
        self.assertEqual(self.pushes(), [], "queued before GitHub had ci_watch_minutes")
        self.age_outside(46)
        self.cli("tick")
        self.assertEqual([it["sha"] for it in self.pushes()], [g4])
        self.assertIn("no GitHub Actions run seen in 46 min", self.pushes()[0]["reason"])


class OutcomeBellTest(PushCase):
    def test_a_red_ticketless_run_rings_one_bell_with_the_range_and_the_commits(self):
        script = self.fail_script()
        self._cfg(outside_push_check_minutes=0, outside_push_quiet_minutes=0,
                  local_ci={str(self.repo): f"sh {script}"})
        self.plain_remote()
        init = self.base_sha()
        self.cli("tick")
        self.push_outside("b1.txt", "Tighten the login check")
        b2 = self.push_outside("b2.txt", "Rename the session cookie", author="Owner Laptop")

        self.cli("tick")                       # queued and started
        self.wait_for_local_ci(1)
        self.cli("tick")
        self.cli("tick")

        bells = self.all_ci_notifications()
        self.assertEqual(len(bells), 1, bells)
        bell = bells[0]
        self.assertIsNone(bell["ticket_id"])
        self.assertEqual(bell["kind"], "ci")
        text = bell["text"]
        self.assertIn("repo", text)
        self.assertIn(f"{init[:10]}..{b2[:10]}", text)
        self.assertIn("Tighten the login check", text)
        self.assertIn("Chat Agent", text)
        self.assertIn("Rename the session cookie", text)
        self.assertIn("Owner Laptop", text)
        self.assertIn(f"sh {script}", text)
        self.assertIn("stdout.log", text)
        self.assertIn(WHY, text)
        st = self.state_of()
        self.assertEqual(st["last_sha"], b2)
        self.assertEqual(st["last_run"]["conclusion"], "failure")
        self.assertIn(f"last tested {b2[:10]}: RED", self.cli("ls"))

    def test_more_than_ten_outside_commits_are_listed_ten_and_counted(self):
        script = self.fail_script()
        self._cfg(outside_push_check_minutes=0, outside_push_quiet_minutes=0,
                  local_ci={str(self.repo): f"sh {script}"})
        self.plain_remote()
        self.cli("tick")
        for i in range(12):
            self.push_outside(f"c{i}.txt", f"Outside change {i}")
        self.cli("tick")
        self.wait_for_local_ci(1)
        self.cli("tick")
        bells = self.all_ci_notifications()
        self.assertEqual(len(bells), 1, bells)
        text = bells[0]["text"]
        self.assertIn("Outside change 11", text)
        self.assertIn("Outside change 2\n", text + "\n")
        self.assertNotIn("Outside change 1\n", text + "\n")
        self.assertIn("(+2 more)", text)

    def test_a_run_covering_a_ticket_rings_the_ticket_bell_listing_the_outside_commits(self):
        script = self.fail_script()
        self._cfg(slots=1, outside_push_check_minutes=0, outside_push_quiet_minutes=0,
                  local_ci={str(self.repo): f"sh {script}"}, local_ci_only=[str(self.repo)])
        self.plain_remote()
        self.cli("tick")                       # the baseline

        release = self.tmp / "release-worker"
        tid = self.ticket(allowed=["push"], goal=f"add m.txt FAKE_FILE=m.txt FAKE_HOLD={release}",
                          verify_cmd="test -f m.txt")
        try:
            self.cli("tick")
            self.assertEqual(self.ticket_row(tid)["status"], "running")
            # the owner commits on main in their own session and pushes it while the ticket runs
            (self.repo / "outside.txt").write_text("outside\n")
            _git(self.repo, "add", "-A")
            _git(self.repo, "-c", "user.name=Owner Session", "-c", "user.email=o@example.com",
                 "commit", "-qm", "Bump the outside dependency")
            outside = self.base_sha()
            _git(self.repo, "push", "-q", "origin", "main")
            self.cli("tick")                   # queued, held behind the running worker's slot
            self.assertEqual([it["sha"] for it in self.pushes()], [outside])
        finally:
            release.write_text("go\n")
        self.run_until(tid, ["[done"])
        self.wait_for_local_ci(1)
        self.cli("tick")

        res = json.loads(self.ticket_row(tid)["ci_result"])
        self.assertEqual(res[0]["conclusion"], "failure")
        self.assertEqual(res[0]["tested_sha"], self.ticket_row(tid)["ci_sha"])
        bells = self.all_ci_notifications()
        self.assertEqual(len(bells), 1, bells)
        self.assertEqual(bells[0]["ticket_id"], tid)
        text = bells[0]["text"]
        self.assertIn(f"#{tid}", text)
        self.assertIn("CI is red", text)
        self.assertIn("Pushed outside the queue:", text)
        self.assertIn(f"{outside[:7]} Owner Session Bump the outside dependency", text)
        # the ticket's own commits are not listed as outside ones
        listed = text.split("Pushed outside the queue:", 1)[1].split("\n\n", 1)[0]
        self.assertEqual([ln for ln in listed.splitlines() if ln.strip()],
                         [f"{_out(self.repo, 'rev-parse', '--short=7', outside)} Owner Session "
                          "Bump the outside dependency"])


class TicketlessItemTest(PushCase):
    """`_start_local_ci` and `_record_local_ci_outcome` called directly, in this process."""

    def test_start_and_outcome_take_a_ticketless_item(self):
        self._cfg(owner_language="en", local_ci={str(self.repo): "true"})
        self.plain_remote()
        init = self.base_sha()
        a1 = self.push_outside("a1.txt")
        a2 = self.push_outside("a2.txt")
        with mock.patch.object(config, "STATE_DIR", self.state), \
                mock.patch.object(config, "CONFIG_FILE", self.cfg):
            cfg = config.load()
            lci = supervisor.local_ci_for(cfg, str(self.repo))
            repo = lci["repo"]
            conn = db.connect()
            try:
                st = supervisor._local_ci_state(conn, repo)
                st["pending"] = [{"ticket": None, "sha": a1, "why": WHY, "source": "push", "from": init}]
                supervisor._save_local_ci_state(conn, repo, st)
                self.assertTrue(supervisor._start_local_ci(conn, cfg, lci, st))
                conn.commit()
                running = supervisor._local_ci_state(conn, repo)["running"]
                self.assertEqual((running["sha"], running["tickets"]), (a1, []))
                self.assertEqual(running["range"], f"{init[:10]}..{a1[:10]}")
                self.wait_for_local_ci(1)
                supervisor._reap_local_ci(conn, cfg)
                conn.commit()
                st = supervisor._local_ci_state(conn, repo)
                self.assertEqual(st["last_sha"], a1)
                self.assertIsNone(st["running"])

                # straight to the outcome: a red ticketless run, one ticketless bell
                supervisor._record_local_ci_outcome(conn, repo, st, {
                    "tickets": [], "pushes": [{"ticket": None, "sha": a2, "why": WHY, "source": "push"}],
                    "cmd": "true", "why": WHY, "sha": a2, "from_sha": a1, "range": f"{a1[:10]}..{a2[:10]}",
                }, "failure", self.tmp / "stdout.log")
                conn.commit()
                st = supervisor._local_ci_state(conn, repo)
                self.assertEqual(st["last_sha"], a2)
                bells = [dict(r) for r in conn.execute("SELECT * FROM notifications WHERE kind='ci'")]
                self.assertEqual([b["ticket_id"] for b in bells], [None])
                self.assertIn(f"{a1[:10]}..{a2[:10]}", bells[0]["text"])
                self.assertIn("Add a2.txt", bells[0]["text"])
                self.assertNotIn("Add a1.txt", bells[0]["text"])
            finally:
                conn.close()

    def test_a_ticket_handed_over_after_a_newer_push_runs_on_the_newer_commit(self):
        self._cfg(owner_language="en", local_ci={str(self.repo): "true"})
        self.plain_remote()
        older = self.push_outside("landed.txt")
        newer = self.push_outside("on-top.txt")
        with mock.patch.object(config, "STATE_DIR", self.state), \
                mock.patch.object(config, "CONFIG_FILE", self.cfg):
            cfg = config.load()
            lci = supervisor.local_ci_for(cfg, str(self.repo))
            conn = db.connect()
            try:
                _git(self.repo, "fetch", "-q", "origin")
                st = supervisor._local_ci_state(conn, lci["repo"])
                st["pending"] = [{"ticket": None, "sha": newer, "why": WHY, "source": "push"},
                                 {"ticket": 77, "sha": older, "why": "no GitHub Actions run seen in 46 min"}]
                self.assertTrue(supervisor._start_local_ci(conn, cfg, lci, st))
                conn.commit()
                running = supervisor._local_ci_state(conn, lci["repo"])["running"]
                self.assertEqual((running["sha"], running["tickets"]), (newer, [77]))
                self.assertEqual(running["why"], "no GitHub Actions run seen in 46 min")
                self.wait_for_local_ci(1)
                supervisor._reap_local_ci(conn, cfg)
                conn.commit()
                self.assertEqual(supervisor._local_ci_state(conn, lci["repo"])["last_sha"], newer)
            finally:
                conn.close()


class DocsTest(unittest.TestCase):
    def test_the_new_keys_have_defaults_and_are_documented(self):
        self.assertEqual(config.DEFAULTS["outside_push_check_minutes"], 10)
        self.assertEqual(config.DEFAULTS["outside_push_quiet_minutes"], 10)
        readme = (ROOT / "README.md").read_text()
        guide = (ROOT.parent / "docs" / "ustabasi.md").read_text()
        for text in (readme, guide):
            self.assertIn("`outside_push_check_minutes`", text)
            self.assertIn("`outside_push_quiet_minutes`", text)
            self.assertIn("outside the queue", text)


if __name__ == "__main__":
    unittest.main()
