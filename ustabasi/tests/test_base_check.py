"""The check runs again on the branch once the base has been merged into it.

`_merge` brings the base into the branch in the worktree before merging the branch into the
base. Until 8 Oct 2026 (night watch A8) the combined tree went into the base without the
ticket's verify_cmd ever running on it. What these cases pin down: a base that moved on means
one more ordinary check before the merge; a red one leaves the base alone and sends the work
back to the worker, not to the owner; a branch already up to date costs nothing extra.

Same harness as test_loop (the fake `claude` in tests/fakebin), one tick at a time.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

#: Green on the ticket's own branch, red once main has shipped BREAKS — a change that merges
#: without a conflict and still breaks the ticket.
BREAKABLE_CHECK = "test -f feature.txt && { ! test -f BREAKS || { echo broken-by-main >&2; exit 3; }; }"


class BaseCheckTest(LoopCase):
    def check_runs(self, tid: int, rnd: int) -> list[Path]:
        return sorted((self.state / "runs").glob(f"{tid}-*/r{rnd}-check-*"))

    def events(self, tid: int) -> str:
        return self.cli("show", str(tid), "--events", "300")

    def test_a_base_that_moved_on_is_checked_again_before_the_merge(self):
        tid = self.ticket()
        self.commit_on_base(tid, "OTHER.md", "someone else shipped this\n", "unrelated work on main")
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.events(tid)
        self.assertIn("[done", head, show)
        rnd = self.ticket_row(tid)["round"]

        # the round's own check, then the one on the combined tree after the verifier passed
        runs = self.check_runs(tid, rnd)
        self.assertEqual(len(runs), 2, show)
        self.assertIn("verify_cmd passed with main merged in", show)
        self.assertLess(show.index("merge held"), show.index("with main merged in"))
        self.assertLess(show.index("with main merged in"), show.index("merged into main ("))
        self.assertEqual(self.ticket_row(tid)["base_check_round"], 0)
        self.assertEqual(self.notifications(tid, ("blocked", "failed")), [])
        self.assertEqual(len([n for n in self.notifications(tid) if n["kind"] == "done"]), 1)
        self.assertTrue((self.repo / "OTHER.md").exists())
        self.assertTrue((self.repo / "feature.txt").exists())

        # the same stage as any check: same command, directory and environment...
        first, second = (json.loads((r / "cmd.json").read_text()) for r in runs)
        self.assertEqual(first["argv"], second["argv"])
        self.assertEqual(first["argv"][-1], "test -f feature.txt")
        self.assertEqual(first["cwd"], second["cwd"])
        self.assertEqual(sorted(first["env"]), sorted(second["env"]))
        # ...and, being the `check` stage, the same `max_runtime_minutes.check` ceiling
        self.assertEqual(len(re.findall(rf"start +check round {rnd} ", show)), 2, show)

    def test_a_check_broken_by_the_base_goes_back_to_the_worker(self):
        tid = self.ticket(verify_cmd=BREAKABLE_CHECK)
        human = self.commit_on_base(tid, "BREAKS", "merges cleanly, breaks the ticket\n",
                                    "main ships something the ticket does not survive")
        rnd = None
        for _ in range(30):
            self.tick_and_settle(tid)
            if "broke the check" in self.events(tid):
                rnd = self.ticket_row(tid)["round"]
                break
        show = self.events(tid)
        self.assertIsNotNone(rnd, show)
        row = self.ticket_row(tid)

        # the base is exactly where the human left it
        self.assertEqual(human, self.base_sha())
        self.assertNotIn("merged into main (", show)
        # one more round for the worker, with the failing output as the note
        self.assertEqual(row["stage"], "worker")
        self.assertIn(row["status"], ("queued", "running"))   # the same pass may start it
        self.assertEqual(row["base_check_round"], 0)
        self.assertEqual(len(self.check_runs(tid, rnd - 1)), 2, show)
        note = json.loads(row["notes"])[-1]
        self.assertEqual(note["from"], "supervisor")
        self.assertIn("broken-by-main", note["text"])
        self.assertIn("exit 3", note["text"])
        self.assertIn(BREAKABLE_CHECK, note["text"])
        # and not to the owner
        self.assertIsNone(row["escalation"])
        self.assertIsNone(row["ask"])
        self.assertEqual(self.notifications(tid), [])

        # the next round's worker is the one that reads it
        if row["status"] == "queued":
            self.tick_and_settle(tid)
        prompt = (self.state / "runs" / f"{tid}-r{rnd}-worker.prompt").read_text()
        self.assertIn("broken-by-main", prompt)
        # #411: a test this ticket did not write is not rewritten to fit main
        self.assertIn("If a failing test was not written or changed by this ticket, do not change what it expects", prompt)
        self.assertIn("Fix the code if that is inside this card", prompt)
        self.assertIn("main's change broke an existing test", prompt)
        self.assertIn("naming the test and the commit", prompt)
        self.assertIn("suggest a follow-up ticket", prompt)
        self.assertIn("20 Oct 2026", prompt)

    def test_a_branch_already_up_to_date_runs_no_extra_check(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[done", "[blocked", "[failed"])
        show = self.events(tid)
        self.assertIn("[done", head, show)
        self.assertEqual(len(self.check_runs(tid, self.ticket_row(tid)["round"])), 1, show)
        self.assertNotIn("merge held", show)
        self.assertNotIn("with main merged in", show)
        self.assertIn("merged into main (", show)


if __name__ == "__main__":
    unittest.main()
