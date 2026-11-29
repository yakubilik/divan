"""A question only a device in the owner's hand answers gets one evening reminder, not six hourly.

Night watch A28b, 18 Oct 2026: #340 blocked at 17:05 asking him to unlock the iPad and leave
it open for a few minutes, then sent reminders 1/6 to 5/6 every hour until 21:40. Asking that
again does not bring him any closer to the iPad.

The schedule cases drive `_check_reminders` and `_check_last_call` in a child process with
`db.now` replaced by a clock the case moves itself, five minutes a step, over a fixed day —
the config and state dir are read at import, so the child gets its own. The triage cases
run the whole loop with the fake `claude` (FAKE_TRIAGE_MODE=device / device_mixed).

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

DRIVER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
spec = json.loads(sys.argv[2])
from ustabasi import config, db, supervisor
clock = [spec["start"]]
db.now = lambda: clock[0]
cfg = config.load()
with db.tx() as conn:
    tid = db.add_ticket(conn, title="iPad check", repo="/tmp", card={})
    supervisor._escalate(conn, db.get(conn, tid), "could you unlock the iPad and leave it open for a few minutes?",
                         needs_device=spec["device"])
while clock[0] < spec["end"]:
    before, clock[0] = clock[0], clock[0] + 300
    with db.tx() as conn:
        if spec.get("note_at") and before < spec["note_at"] <= clock[0]:
            db.add_note(conn, tid, "unlocked it, try now", "user")
        supervisor._check_reminders(conn, cfg)
        supervisor._check_last_call(conn, cfg)
with db.tx() as conn:
    rows = conn.execute("SELECT kind, ts, text FROM notifications WHERE ticket_id=? ORDER BY ts, id",
                        (tid,)).fetchall()
    needs = db.get(conn, tid)["needs_device"]
with open(sys.argv[3], "w") as f:
    json.dump({"needs_device": needs, "sent": [dict(r) for r in rows]}, f)
"""


def at(day: int, hour: int, minute: int = 0) -> float:
    """A local wall-clock time on 18 (or 19, 20) Oct 2026, the night of #340."""
    return time.mktime((2026, 10, day, hour, minute, 0, 0, 0, -1))


def hm(ts: float) -> str:
    return time.strftime("%d %H:%M", time.localtime(ts))


class DeviceScheduleTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ustabasi-device-"))
        self.cfg = self.tmp / "config.json"
        self.write_cfg()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_cfg(self, **over):
        # the shipped reminder defaults on purpose (30 min, hourly, six, quiet 02-08): what
        # is under test is the schedule the owner actually gets
        self.cfg.write_text(json.dumps({"notify_cmd": [], "divan_push_cmd": [], **over}))

    def simulate(self, *, device: bool, start: float, end: float, note_at: float | None = None,
                 state: str = "state") -> dict:
        out = self.tmp / f"{state}.json"
        env = {**os.environ, "USTABASI_STATE_DIR": str(self.tmp / state),
               "USTABASI_CONFIG": str(self.cfg), "PYTHONPATH": str(ROOT)}
        spec = {"device": device, "start": start, "end": end, "note_at": note_at}
        r = subprocess.run([sys.executable, "-c", DRIVER, str(ROOT), json.dumps(spec), str(out)],
                           env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(out.read_text())

    @staticmethod
    def kinds(res: dict) -> list[tuple[str, str]]:
        return [(n["kind"], hm(n["ts"])) for n in res["sent"]]

    def test_a_device_question_gets_one_push_and_one_evening_reminder(self):
        """#340 again: blocked at 17:05, watched until the next afternoon."""
        res = self.simulate(device=True, start=at(18, 17, 5), end=at(19, 17, 0))
        self.assertEqual(res["needs_device"], 1)
        self.assertEqual(self.kinds(res), [("blocked", "18 17:05"), ("reminder", "18 20:00")],
                         "a device question is pushed once and reminded once, at the evening hour")
        self.assertIn("reminder 1/1", res["sent"][1]["text"])

    def test_the_evening_hour_is_configurable(self):
        self.write_cfg(device_reminder_hour=21)
        res = self.simulate(device=True, start=at(18, 17, 5), end=at(19, 17, 0))
        self.assertEqual(self.kinds(res), [("blocked", "18 17:05"), ("reminder", "18 21:00")])

    def test_a_block_after_the_evening_hour_is_reminded_the_next_evening(self):
        res = self.simulate(device=True, start=at(18, 21, 30), end=at(20, 12, 0))
        self.assertEqual(self.kinds(res), [("blocked", "18 21:30"), ("reminder", "19 20:00")])

    def test_a_block_inside_the_evening_hour_waits_the_usual_first_gap(self):
        res = self.simulate(device=True, start=at(18, 20, 5), end=at(19, 17, 0))
        self.assertEqual(self.kinds(res), [("blocked", "18 20:05"), ("reminder", "18 20:35")])

    def test_the_quiet_hours_still_hold_the_reminder_back(self):
        # an hour set inside the quiet window waits for the window to end
        self.write_cfg(device_reminder_hour=3)
        res = self.simulate(device=True, start=at(18, 17, 5), end=at(19, 17, 0))
        self.assertEqual(self.kinds(res), [("blocked", "18 17:05"), ("reminder", "19 08:00")])

    def test_a_normal_question_keeps_the_hourly_schedule(self):
        """Unchanged: 30 minutes, then hourly, six in all, then the last call."""
        res = self.simulate(device=False, start=at(18, 17, 5), end=at(19, 17, 0))
        self.assertEqual(res["needs_device"], 0)
        self.assertEqual(self.kinds(res), [
            ("blocked", "18 17:05"),
            ("reminder", "18 17:35"), ("reminder", "18 18:35"), ("reminder", "18 19:35"),
            ("reminder", "18 20:35"), ("reminder", "18 21:35"), ("reminder", "18 22:35"),
            ("last_call", "18 23:35"),
        ])
        self.assertIn("reminder 6/6", res["sent"][6]["text"])

    def test_a_note_ends_a_device_question_before_its_reminder(self):
        res = self.simulate(device=True, start=at(18, 17, 5), end=at(19, 17, 0), note_at=at(18, 19, 0))
        self.assertEqual(self.kinds(res), [("blocked", "18 17:05")], "an answered ticket was reminded")

    def test_a_note_ends_a_normal_question_as_before(self):
        res = self.simulate(device=False, start=at(18, 17, 5), end=at(19, 17, 0), note_at=at(18, 18, 50))
        self.assertEqual(self.kinds(res), [("blocked", "18 17:05"),
                                           ("reminder", "18 17:35"), ("reminder", "18 18:35")])


class DeviceTriageTest(LoopCase):
    """Triage is what marks a question as needing a device; the ticket row carries it."""

    def blocked_env(self, mode: str) -> dict:
        return {**self.env, "FAKE_WORKER_MODE": "blocked", "FAKE_TRIAGE_MODE": mode,
                "FAKE_BLOCKED_ON": json.dumps(["can you unlock the iPad and leave it open for a few minutes?",
                                               "should the banner say Beta or Preview?"])}

    def test_triage_marking_every_open_question_a_device_one_marks_the_ticket(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[blocked", "[failed", "[done"], env=self.blocked_env("device"))
        self.assertIn("[blocked", head, self.cli("show", str(tid)))
        self.assertEqual(self.ticket_row(tid)["needs_device"], 1)
        self.assertEqual(len(self.notifications(tid, ("blocked",))), 1)

    def test_a_question_he_can_answer_in_a_line_keeps_the_ticket_hourly(self):
        tid = self.ticket()
        head = self.run_until(tid, ["[blocked", "[failed", "[done"], env=self.blocked_env("device_mixed"))
        self.assertIn("[blocked", head, self.cli("show", str(tid)))
        self.assertEqual(self.ticket_row(tid)["needs_device"], 0)

    def second_block(self, questions: list[str], second: list[str] | None = None) -> dict:
        """Block, triage marks it, the owner answers, the worker blocks again in the same round."""
        env = {**self.env, "FAKE_WORKER_MODE": "blocked_always", "FAKE_TRIAGE_MODE": "device",
               "FAKE_BLOCKED_ON": json.dumps(questions)}
        tid = self.ticket()
        self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        self.assertEqual(self.ticket_row(tid)["needs_device"], 1)
        self.cli("note", str(tid), "done, it is open now")
        if second is not None:
            env["FAKE_BLOCKED_ON"] = json.dumps(second)
        head = self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        show = self.cli("show", str(tid), "--events", "100")
        self.assertIn("[blocked", head, show)
        self.assertIn("r1]", head, "still the same round")
        self.assertIn("already ran in round 1; escalating", show)
        return self.ticket_row(tid)

    def test_the_second_block_of_a_device_question_keeps_the_device_schedule(self):
        """Night watch A49 (20 Oct 2026): #384's repeated "try it on your phone" was escalated
        from the already-triaged path without the flag and got six hourly reminders."""
        row = self.second_block(["can you open the app on your phone and try the login?"])
        self.assertEqual(row["needs_device"], 1)

    def test_a_different_question_on_the_second_block_is_not_a_device_one(self):
        row = self.second_block(["can you open the app on your phone and try the login?"],
                                ["should the banner say Beta or Preview?"])
        self.assertEqual(row["needs_device"], 0)

    def test_the_second_block_after_a_line_question_stays_hourly(self):
        env = {**self.env, "FAKE_WORKER_MODE": "blocked_always", "FAKE_TRIAGE_MODE": "partial",
               "FAKE_BLOCKED_ON": json.dumps(["should the banner say Beta or Preview?"])}
        tid = self.ticket()
        self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        self.cli("note", str(tid), "Beta")
        self.run_until(tid, ["[blocked", "[failed", "[done"], env=env)
        self.assertIn("already ran in round 1; escalating", self.cli("show", str(tid), "--events", "100"))
        self.assertEqual(self.ticket_row(tid)["needs_device"], 0)

    def test_device_again_matches_the_previous_verdict(self):
        from ustabasi import supervisor
        q = "can you unlock the iPad?"
        verdict = {"resolved": [], "decided": [], "asked": [q],
                   "remaining": [{"q": 1, "question": "could you unlock the iPad?", "needs_device": True}]}
        row = lambda v: {"triage": json.dumps(v) if v is not None else None}  # noqa: E731
        self.assertTrue(supervisor._device_again(row(verdict), [q]))
        self.assertFalse(supervisor._device_again(row(verdict), ["which colour?"]))
        self.assertFalse(supervisor._device_again(row(verdict), [q, "which colour?"]))
        self.assertFalse(supervisor._device_again(row(None), [q]), "no previous verdict")
        self.assertFalse(supervisor._device_again(row({"kind": "ceiling", "decision": "ask"}), [q]))
        mixed = {**verdict, "remaining": verdict["remaining"] + [{"question": "x?", "needs_device": False}]}
        self.assertFalse(supervisor._device_again(row(mixed), [q]))
        old = {k: v for k, v in verdict.items() if k != "asked"}   # a verdict from before `asked`
        self.assertTrue(supervisor._device_again(row(old), [q]))

    def test_the_triage_schema_and_prompt_carry_the_field(self):
        from ustabasi import prompts
        item = prompts.triage_schema("tr")["properties"]["remaining"]["items"]
        self.assertIn("needs_device", item["required"])
        self.assertEqual(item["properties"]["needs_device"]["type"], "boolean")
        text = prompts.triage_prompt({"round": 1, "title": "t", "repo": "/r", "branch": "b",
                                      "base_branch": "main", "worktree": "/w"},
                                     {"goal": "g", "done_criteria": ["d"], "verify_cmd": "true"},
                                     [], ["can you unlock the iPad?"], "s")
        self.assertIn("`needs_device`", text)
        for word in ("unlock", "iPad", "the Mac", "physically"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
