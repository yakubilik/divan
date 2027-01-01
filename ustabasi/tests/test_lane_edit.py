"""Lane and dependency set through the CLI, never from the queue DB (night watch A51).

Three nights running (21-23 Oct 2026) the Shop content chat cleared the content-batch lane
on new tickets with `db.update(c, i, lane=None)` from Python, and set `depends_on=` the same
way, with no event: `ustabasi edit` could not change either. So `edit --lane` / `--after`
do it on a ticket in any state and leave a `lane` / `depends` event, and `add` takes
`"lane": null` / `"lane": "none"` as an explicit "no lane" that wins over `default_lane`.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import ROOT, LoopCase


class LaneEditTest(LoopCase):
    def run_cli(self, *args, check=True):
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", *args],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        if check and r.returncode != 0:
            self.fail(f"cli {args} failed: {r.stdout}\n{r.stderr}")
        return r

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        return conn

    def set_row(self, tid: int, **fields) -> None:
        conn = self.db()
        conn.execute(f"UPDATE tickets SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?",
                     (*fields.values(), tid))
        conn.commit()
        conn.close()

    def events(self, tid: int, kind: str) -> list[str]:
        conn = self.db()
        try:
            return [r["msg"] for r in conn.execute(
                "SELECT msg FROM events WHERE ticket_id=? AND kind=? ORDER BY id", (tid, kind))]
        finally:
            conn.close()

    # ── --lane ─────────────────────────────────────────────────────────────

    def test_lane_is_set_and_cleared_with_an_event_naming_both_values(self):
        tid = self.ticket()
        card = self.ticket_row(tid)["card"]
        self.run_cli("edit", str(tid), "--lane", "content-batch")
        self.assertEqual(self.ticket_row(tid)["lane"], "content-batch")
        self.run_cli("edit", str(tid), "--lane", "none")
        self.assertIsNone(self.ticket_row(tid)["lane"])
        self.assertEqual(self.events(tid, "lane"), ["none -> content-batch", "content-batch -> none"])
        # scheduling only: the brief is untouched and no "edited" event is written
        self.assertEqual(self.ticket_row(tid)["card"], card)
        self.assertEqual(self.events(tid, "edited"), [])

    def test_lane_changes_on_queued_blocked_and_running_tickets(self):
        for status in ("queued", "blocked", "running"):
            tid = self.ticket()
            self.set_row(tid, status=status, lane="old")
            self.run_cli("edit", str(tid), "--lane", "new")
            self.assertEqual(self.ticket_row(tid)["lane"], "new", status)
            self.assertEqual(self.ticket_row(tid)["status"], status)
            self.assertEqual(self.events(tid, "lane"), ["old -> new"], status)
            self.run_cli("edit", str(tid), "--lane", "NONE")
            self.assertIsNone(self.ticket_row(tid)["lane"], status)

    def test_a_running_ticket_still_refuses_a_card_change_beside_a_lane(self):
        tid = self.ticket()
        self.set_row(tid, status="running")
        r = self.run_cli("edit", str(tid), "--lane", "x", "--goal", "other", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(self.ticket_row(tid)["lane"])

    def test_clearing_the_lane_is_not_undone_by_the_repo_default(self):
        self._cfg(default_lane={str(self.repo): "content-batch"})
        tid = self.ticket()
        self.assertEqual(self.ticket_row(tid)["lane"], "content-batch")
        out = self.run_cli("edit", str(tid), "--lane", "none", "--goal", "write it better").stdout
        self.assertIsNone(self.ticket_row(tid)["lane"])
        self.assertNotIn("default lane", out)

    def test_a_blank_lane_is_refused(self):
        tid = self.ticket()
        r = self.run_cli("edit", str(tid), "--lane", "  ", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.events(tid, "lane"), [])

    # ── --after ────────────────────────────────────────────────────────────

    def test_after_sets_and_clears_the_dependency_with_an_event(self):
        first, tid = self.ticket(), self.ticket()
        self.run_cli("edit", str(tid), "--after", str(first))
        self.assertEqual(self.ticket_row(tid)["depends_on"], first)
        self.run_cli("edit", str(tid), "--after", "none")
        self.assertIsNone(self.ticket_row(tid)["depends_on"])
        self.assertEqual(self.events(tid, "depends"), [f"none -> #{first}", f"#{first} -> none"])

    def test_after_works_on_blocked_and_running_tickets(self):
        first = self.ticket()
        for status in ("blocked", "running"):
            tid = self.ticket()
            self.set_row(tid, status=status)
            self.run_cli("edit", str(tid), "--after", str(first))
            self.assertEqual(self.ticket_row(tid)["depends_on"], first, status)

    def test_after_refuses_a_missing_ticket_itself_and_a_cycle(self):
        a, b, c = self.ticket(), self.ticket(), self.ticket()
        self.run_cli("edit", str(b), "--after", str(a))
        self.run_cli("edit", str(c), "--after", str(b))      # a <- b <- c
        cases = {
            (a, 9999): "no such ticket",
            (a, a): "itself",
            (a, b): "wait for each other",                 # b waits for a
            (a, c): "wait for each other",                 # c -> b -> a
            (a, "x"): "ticket number",
        }
        for (tid, after), said in cases.items():
            r = self.run_cli("edit", str(tid), "--after", str(after), check=False)
            self.assertNotEqual(r.returncode, 0, (tid, after))
            self.assertIn(said, r.stdout + r.stderr, (tid, after))
        self.assertIsNone(self.ticket_row(a)["depends_on"])
        self.assertEqual(self.events(a, "depends"), [])

    # ── add with an explicit "no lane" ─────────────────────────────────────

    def add(self, spec_extra: dict, *flags: str) -> int:
        spec = {"title": "Content piece", "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": "write it", "done_criteria": ["it exists"], "verify_cmd": "true"},
                **spec_extra}
        p = self.tmp / "t.json"
        p.write_text(json.dumps(spec))
        out = self.run_cli("add", "--json", str(p), *flags).stdout
        self.assertNotIn("default lane", out)
        return int(out.split("#")[1].split()[0])

    def test_add_by_flags_without_a_lane_gets_the_repo_default(self):
        self._cfg(default_lane={str(self.repo): "content-batch"})
        out = self.run_cli("add", "--repo", str(self.repo), "--title", "by flags", "--goal", "g",
                           "--done", "d").stdout
        self.assertIn("default lane", out)
        self.assertEqual(self.ticket_row(int(out.split("#")[1].split()[0]))["lane"], "content-batch")

    def test_add_with_lane_null_or_none_wins_over_the_default(self):
        self._cfg(default_lane={str(self.repo): "content-batch"})
        for extra, flags in (({"lane": None}, ()), ({"lane": "none"}, ()), ({}, ("--lane", "none"))):
            tid = self.add(extra, *flags)
            self.assertIsNone(self.ticket_row(tid)["lane"], (extra, flags))


if __name__ == "__main__":
    unittest.main()
