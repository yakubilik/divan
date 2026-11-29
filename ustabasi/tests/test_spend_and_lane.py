"""A repo's default lane, and what each ticket has cost (night watch A46/A44, 20 Oct 2026).

The shop-content content tickets belong in lane content-batch, but #396-#400 and
#406-#410 were filed with none and ran five at a time: config `default_lane` makes it the
repo's default instead of a habit. And cost per content batch is reported from each ticket's
spend: the sum over its sessions of each one's latest `total_cost_usd`, which for a resumed
session is cumulative and so must be counted once, not once per run. Nothing ever stops,
pauses or blocks a ticket for cost (The owner, 20 Oct 2026).

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import ROOT, LoopCase

from ustabasi import db, supervisor  # noqa: E402


class DefaultLaneTest(LoopCase):
    def setUp(self):
        super().setUp()
        self._cfg(default_lane={str(self.repo): "content-batch"})

    def add(self, *, lane: str | None = None, cli_lane: str | None = None) -> tuple[int, str]:
        spec = {"title": "Content piece", "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": "write it", "done_criteria": ["it exists"], "verify_cmd": "true"}}
        if lane:
            spec["lane"] = lane
        p = self.tmp / "t.json"
        p.write_text(json.dumps(spec))
        out = self.cli("add", "--json", str(p), *(["--lane", cli_lane] if cli_lane else []))
        return int(out.split("#")[1].split()[0]), out

    def test_add_without_a_lane_gets_the_repo_default_and_says_so(self):
        tid, out = self.add()
        self.assertEqual(self.ticket_row(tid)["lane"], "content-batch")
        said = [l for l in out.splitlines() if "default lane" in l]
        self.assertEqual(len(said), 1, out)
        self.assertIn("content-batch", said[0])
        self.assertIn("lane content-batch", self.cli("show", str(tid)))

    def test_an_explicit_lane_on_the_card_wins(self):
        tid, out = self.add(lane="urgent")
        self.assertEqual(self.ticket_row(tid)["lane"], "urgent")
        self.assertNotIn("default lane", out)

    def test_an_explicit_lane_flag_wins(self):
        tid, out = self.add(cli_lane="urgent")
        self.assertEqual(self.ticket_row(tid)["lane"], "urgent")
        self.assertNotIn("default lane", out)

    def test_a_repo_without_a_default_gets_no_lane(self):
        self._cfg(default_lane={})
        tid, out = self.add()
        self.assertIsNone(self.ticket_row(tid)["lane"])
        self.assertNotIn("default lane", out)

    def test_the_default_matches_the_repo_path_like_default_verify_cmd(self):
        """Written with a trailing slash and a `..` hop it is still the same checkout."""
        self._cfg(default_lane={f"{self.repo}/../{self.repo.name}/": "content-batch"})
        tid, _ = self.add()
        self.assertEqual(self.ticket_row(tid)["lane"], "content-batch")

    def test_edit_gives_a_laneless_ticket_the_default_and_says_so(self):
        self._cfg(default_lane={})
        tid, _ = self.add()                         # filed before the default existed
        self.assertIsNone(self.ticket_row(tid)["lane"])
        self._cfg(default_lane={str(self.repo): "content-batch"})
        out = self.cli("edit", str(tid), "--goal", "write it better")
        self.assertEqual(self.ticket_row(tid)["lane"], "content-batch")
        said = [l for l in out.splitlines() if "default lane" in l]
        self.assertEqual(len(said), 1, out)

    def test_edit_keeps_a_lane_the_ticket_already_has(self):
        tid, _ = self.add(lane="urgent")
        out = self.cli("edit", str(tid), "--goal", "write it better")
        self.assertEqual(self.ticket_row(tid)["lane"], "urgent")
        self.assertNotIn("default lane", out)

    def test_the_shipped_config_puts_no_repo_in_a_lane(self):
        """24 Oct 2026: content tickets may run in parallel (night watch A51)."""
        from ustabasi import cli, config
        self.assertEqual(config.DEFAULTS["default_lane"], {})
        repo = Path("/repos/content")
        self.assertIsNone(cli.default_lane(dict(config.DEFAULTS), str(repo)))


def _run(base: Path, name: str, session: str | None, cost: float | None) -> Path:
    """A finished run directory whose stdout ends in the result event claude writes."""
    d = base / name
    d.mkdir(parents=True)
    ev = {"type": "result", "subtype": "success", "is_error": False, "result": "{}"}
    if session:
        ev["session_id"] = session
    if cost is not None:
        ev["total_cost_usd"] = cost
    (d / "stdout.log").write_text(json.dumps({"type": "system"}) + "\n" + json.dumps(ev) + "\n")
    return d


class SpendSumTest(unittest.TestCase):
    """Straight against the supervisor's recording, in this process's throwaway state."""

    def setUp(self):
        import tempfile
        self.base = Path(tempfile.mkdtemp(prefix="ustabasi-spend-"))
        with db.tx() as conn:
            self.tid = db.add_ticket(conn, title="Spend", repo=str(self.base), card={"goal": "g"})

    def tearDown(self):
        import shutil
        shutil.rmtree(self.base, ignore_errors=True)

    def finish(self, run_dir: Path) -> None:
        with db.tx() as conn:
            t = db.get(conn, self.tid)
            supervisor._record_spend(conn, t, run_dir,
                                     supervisor._last_result_event(run_dir / "stdout.log"))

    def total(self) -> tuple[float, int]:
        with db.tx() as conn:
            return db.spend_total(db.get(conn, self.tid))

    def test_a_resumed_session_is_counted_once_at_its_latest_figure(self):
        self.finish(_run(self.base, "r1-worker-1", "S1", 1.25))
        self.finish(_run(self.base, "r1-verifier-1", "V1", 0.40))
        # round 2 resumes S1: its 3.00 already holds round 1's 1.25
        self.finish(_run(self.base, "r2-worker-1", "S1", 3.00))
        self.finish(_run(self.base, "r2-verifier-1", "V2", 0.35))
        dollars, sessions = self.total()
        self.assertAlmostEqual(dollars, 3.00 + 0.40 + 0.35)
        self.assertEqual(sessions, 3)

    def test_a_run_without_a_cost_or_a_result_leaves_the_sum_alone(self):
        self.finish(_run(self.base, "r1-worker-1", "S1", 1.0))
        self.finish(_run(self.base, "r1-worker-2", "S1", None))   # killed before its result
        empty = self.base / "r1-worker-3"
        empty.mkdir()
        self.finish(empty)
        self.assertEqual(self.total(), (1.0, 1))

    def test_a_result_without_a_session_id_is_a_session_of_its_own(self):
        self.finish(_run(self.base, "r1-check-1", None, 0.5))
        self.finish(_run(self.base, "r2-check-1", None, 0.5))
        self.assertEqual(self.total(), (1.0, 2))


class SpendShownTest(LoopCase):
    def test_show_prints_the_sum_and_the_resumed_worker_session_counts_once(self):
        env = {**self.env, "FAKE_COST_USD": "0.5"}
        tid = self.ticket()
        self.assertIn("spend: none recorded yet", self.cli("show", str(tid)))
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[done", head)
        self.assertIn("r2]", head, "the worker must have run twice in its session")
        row = self.ticket_row(tid)
        spend = json.loads(row["spend"])
        # the worker's round-2 run resumed round 1's session: one entry, at its last figure
        self.assertEqual(spend[row["session_id"]], 0.5)
        total = sum(spend.values())
        show = self.cli("show", str(tid))
        m = re.search(r"^spend: \$(\d+\.\d\d) over (\d+) sessions?$", show, re.M)
        self.assertTrue(m, show)
        self.assertEqual(m.group(1), f"{total:.2f}")
        self.assertEqual(int(m.group(2)), len(spend))

    def test_nothing_stops_a_ticket_for_cost(self):
        """A huge spend changes nothing: the ticket runs to done as it would for free."""
        env = {**self.env, "FAKE_COST_USD": "100000"}
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"], env=env)
        self.assertIn("[done", head)


if __name__ == "__main__":
    unittest.main()
