"""The CI run of a pushed merge is looked at, and a red one reaches the owner once.

Night watch A10 (10 Oct 2026): a ticket allowed to push merged, pushed and said done, and
nothing ever looked at the CI run of that push. Now the supervisor watches it — one
`gh run list --commit <sha>` per tick, never a wait inside one — for up to
`ci_watch_minutes`, writes one `ci` event per workflow, and sends one plain-Turkish message
when any of them failed or was cancelled. The ticket stays done either way.

The remote is a bare repo on disk wearing a GitHub URL: `remote.origin.url` is what the
watch reads to find owner/name, `remote.origin.pushurl` is where the push really goes. gh
is the fake in tests/fakebin.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase, _git  # noqa: E402

FAKE_GH = ROOT / "tests" / "fakebin" / "gh"


def run(wf: str, status: str = "completed", conclusion: str | None = "success", rid: int = 1) -> dict:
    return {"databaseId": rid, "workflowName": wf, "name": wf, "status": status,
            "conclusion": conclusion if status == "completed" else "", "url": f"https://github.com/x/{rid}"}


class CiCase(LoopCase):
    def setUp(self):
        super().setUp()
        self.runs = self.tmp / "gh-runs.json"
        self.gh_log = self.tmp / "gh-calls.jsonl"
        self.env = {**self.env, "FAKE_GH_RUNS": str(self.runs), "FAKE_GH_LOG": str(self.gh_log)}
        self._cfg(gh_bin=str(FAKE_GH))

    def github_remote(self, url: str = "https://github.com/owner/sample.git") -> Path:
        bare = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        _git(self.repo, "remote", "add", "origin", url)
        _git(self.repo, "config", "remote.origin.pushurl", str(bare))
        _git(self.repo, "push", "-q", "origin", "main")
        return bare

    def set_runs(self, runs: list[dict]) -> None:
        self.runs.write_text(json.dumps(runs))

    def gh_calls(self) -> list[list[str]]:
        if not self.gh_log.exists():
            return []
        return [json.loads(l) for l in self.gh_log.read_text().splitlines() if l.strip()]

    def ci_events(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        rows = [r[0] for r in conn.execute(
            "SELECT msg FROM events WHERE ticket_id=? AND kind='ci' ORDER BY id", (tid,))]
        conn.close()
        return rows

    def done_and_pushed(self, **card) -> int:
        tid = self.ticket(allowed=["push"], **card)
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=self.env)
        self.assertIn("[done", head, self.cli("show", str(tid), "--events", "200"))
        self.assertIn("pushed", self.cli("show", str(tid), "--events", "200"))
        return tid


class CiWatchTest(CiCase):
    def test_green_ci_is_recorded_per_workflow_and_tells_nobody(self):
        bare = self.github_remote()
        self.set_runs([])                         # CI has not even registered the push yet
        tid = self.done_and_pushed()
        sha = self.ticket_row(tid)["ci_sha"]
        self.assertEqual(sha, subprocess.run(["git", "-C", str(bare), "rev-parse", "main"],
                                             capture_output=True, text=True).stdout.strip())

        # running: a tick asks once and moves on, nothing is recorded yet
        self.set_runs([run("tests", "in_progress", rid=1), run("lint", rid=2)])
        self.cli("tick")
        self.assertIsNone(self.ticket_row(tid)["ci_result"])
        self.assertEqual([e for e in self.ci_events(tid) if not e.startswith("watching")], [])
        self.assertIn("watching since", self.cli("show", str(tid)))
        call = self.gh_calls()[-1]
        self.assertEqual(call[:2], ["run", "list"])
        self.assertEqual(call[call.index("--commit") + 1], sha)
        self.assertEqual(call[call.index("--repo") + 1], "owner/sample")

        # completed and green: one event per workflow, no message, the ticket stays done
        self.set_runs([run("tests", rid=1), run("lint", rid=2)])
        self.cli("tick")
        self.assertEqual(sorted(e for e in self.ci_events(tid) if not e.startswith("watching")),
                         ["lint: success", "tests: success"])
        self.assertEqual(self.notifications(tid, ("ci",)), [])
        self.assertEqual(self.ticket_row(tid)["status"], "done")
        show = self.cli("show", str(tid))
        self.assertIn("CI ", show)
        self.assertIn("ok — tests success, lint success", show)

        # the watch is over: later ticks do not ask gh again
        n = len(self.gh_calls())
        self.cli("tick")
        self.assertEqual(len(self.gh_calls()), n)

    def test_red_ci_tells_the_owner_once_naming_ticket_and_workflow(self):
        self.github_remote()
        self.set_runs([run("tests", "queued", rid=1)])
        tid = self.done_and_pushed()
        self.set_runs([run("tests", conclusion="failure", rid=1), run("lint", rid=2),
                       run("deploy", conclusion="cancelled", rid=3)])
        for _ in range(3):
            self.cli("tick")
        msgs = self.notifications(tid, ("ci",))
        self.assertEqual(len(msgs), 1, msgs)
        text = msgs[0]["text"]
        self.assertIn(f"#{tid}", text)
        self.assertIn("Fake feature", text)
        self.assertIn("tests (failed)", text)
        self.assertIn("deploy (cancelled)", text)
        self.assertNotIn("lint", text)
        self.assertIn("CI is red", text)
        self.assertEqual(self.ticket_row(tid)["status"], "done", "a red CI does not reopen the ticket")
        self.assertIn("tests: failure", self.ci_events(tid))
        self.assertIn("deploy: cancelled", self.ci_events(tid))
        self.assertIn("RED", self.cli("show", str(tid)))

    def test_a_rerun_counts_not_the_first_attempt(self):
        self.github_remote()
        tid = self.done_and_pushed()
        self.set_runs([run("tests", conclusion="failure", rid=1), run("tests", rid=5)])
        self.cli("tick")
        self.assertIn("tests: success", self.ci_events(tid))
        self.assertEqual(self.notifications(tid, ("ci",)), [])

    def test_the_watch_gives_up_after_ci_watch_minutes(self):
        self.github_remote()
        tid = self.done_and_pushed()
        self.set_runs([run("tests", "in_progress", rid=1), run("lint", conclusion="failure", rid=2)])
        self.cli("tick")
        self.assertIsNone(self.ticket_row(tid)["ci_result"], "45 minutes have not passed yet")
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("UPDATE tickets SET ci_since=ci_since-46*60 WHERE id=?", (tid,))
        conn.commit()
        conn.close()
        self.cli("tick")
        evs = self.ci_events(tid)
        self.assertTrue(any(e.startswith("tests: still in_progress after 46 min") for e in evs), evs)
        self.assertIn("lint: failure", evs)
        self.assertEqual(len(self.notifications(tid, ("ci",))), 1, "the red one that did finish is told")
        self.assertIsNotNone(self.ticket_row(tid)["ci_result"])

    def test_ci_watch_minutes_is_read_from_config(self):
        self._cfg(ci_watch_minutes=0)
        self.github_remote()
        self.set_runs([run("tests", "in_progress", rid=1)])
        tid = self.done_and_pushed()
        self.cli("tick")
        self.assertTrue(any("still in_progress" in e for e in self.ci_events(tid)), self.ci_events(tid))
        self.assertEqual(self.notifications(tid, ("ci",)), [])


class CiSkipTest(CiCase):
    def assert_skipped(self, tid: int) -> None:
        self.cli("tick")
        row = self.ticket_row(tid)
        self.assertEqual(row["status"], "done")
        self.assertIsNone(row["ci_since"])
        self.assertEqual(self.ci_events(tid), [])
        self.assertEqual(self.notifications(tid, ("ci",)), [])
        self.assertEqual(self.gh_calls(), [])
        self.assertNotIn("CI ", self.cli("show", str(tid)))

    def test_a_ticket_without_push_is_not_watched(self):
        self.github_remote()
        self.set_runs([run("tests", conclusion="failure")])
        tid = self.ticket()                       # default_allowed is merge only
        self.run_until(tid, ["[done"])
        self.assert_skipped(tid)

    def test_a_repo_without_a_remote_is_not_watched(self):
        tid = self.ticket(allowed=["push"])
        self.run_until(tid, ["[done"])
        self.assertIn("push failed", self.cli("show", str(tid), "--events", "200"))
        self.assert_skipped(tid)

    def test_a_remote_that_is_not_github_is_not_watched(self):
        self.github_remote(url="https://gitlab.com/owner/sample.git")
        tid = self.done_and_pushed()
        self.assert_skipped(tid)

    def test_a_repo_in_ci_watch_skip_is_not_watched(self):
        self._cfg(ci_watch_skip=[str(self.repo)])
        self.github_remote()
        tid = self.done_and_pushed()
        self.assert_skipped(tid)

    def test_no_gh_on_this_mac_is_not_watched(self):
        self._cfg(gh_bin=str(self.tmp / "no-such-gh"))
        self.github_remote()
        tid = self.done_and_pushed()
        self.assert_skipped(tid)


if __name__ == "__main__":
    unittest.main()
