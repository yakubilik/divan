"""When every Claude account is limited, a ticket carries on on Gemini CLI, and comes back.

The owner, 7 Dec 2026: the queue paused for hours behind spent Claude accounts while a Google
AI subscription sat unused. A ticket now moves the way a Divan chat does (#124): the run on
the other tool starts by reading the transcript of the session the ticket left, so nothing it
did or read is lost, and the way back is the same.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_loop import LoopCase  # noqa: E402

from ustabasi import prompts, supervisor  # noqa: E402

GEMINI = ROOT / "tests" / "fakebin" / "gemini"


def google_home(home: Path, kind: str = "oauth-personal", token: str | None = "1//refresh") -> Path:
    """A Gemini CLI home as Divan leaves one after a Google sign-in."""
    (home / ".gemini").mkdir(parents=True)
    (home / ".gemini" / "settings.json").write_text(json.dumps({"security": {"auth": {"selectedType": kind}}}))
    (home / ".gemini" / "oauth_creds.json").write_text(json.dumps({"refresh_token": token} if token else {}))
    return home


def handed(prompt: str) -> Path:
    """The transcript a run's prompt opens by pointing at."""
    m = re.match(r"\[SUPERVISOR\] The latest work on this ticket ran on .+?transcript at (\S+) \.", prompt, re.S)
    assert m, prompt[:400]
    return Path(m.group(1))


class MoveTest(LoopCase):
    def test_a_ticket_moves_to_gemini_with_the_claude_transcript_and_back_with_gemini_s(self):
        self._cfg(gemini_bin=str(GEMINI), gemini_accounts=[{"name": "g", "dir": str(google_home(self.tmp / "gem"))}])
        tid = self.ticket()
        said = self.tmp / "gemini-prompts.jsonl"
        env = {**self.env, "FAKE_WORKER_MODE": "limit_real", "FAKE_LIMIT_ACCOUNT": "a",
               "FAKE_RESETS_AT": str(int(time.time()) + 3600), "FAKE_GEMINI_PROMPTS": str(said)}
        # round 1: the Claude worker hits the limit; worker, check and verifier then run on
        # Gemini, and its verifier finds the test missing
        for _ in range(8):
            self.tick_and_settle(tid, env=env)
            if list((self.state / "runs").glob(f"{tid}-*/r1-verifier-*/exit.code")):
                break
        runs = [json.loads(line) for line in said.read_text().splitlines()]
        self.assertEqual([r["role"] for r in runs], ["worker", "verifier"])
        self.assertIn("--approval-mode default", " ".join(runs[1]["argv"]), "the verifier must not write")
        texts = " ".join(n["text"] for n in self.notifications(tid, ("limit",)))
        self.assertIn("moved to Gemini (g)", texts)

        # the Gemini worker read the Claude session from a folder inside its workspace
        first = json.loads(sorted((self.state / "runs").glob(f"{tid}-*/r1-worker-*/cmd.json"))[0].read_text())
        claude_sid = first["argv"][first["argv"].index("--session-id") + 1]
        copy = handed(runs[0]["prompt"])
        include = Path(runs[0]["argv"][runs[0]["argv"].index("--include-directories") + 1])
        self.assertTrue(copy.is_relative_to(include), f"{copy} is outside Gemini's workspace {include}")
        claude = next((self.acct / "projects").glob(f"*/{claude_sid}.jsonl"))
        self.assertTrue(claude.read_text().startswith(copy.read_text()))

        # a Claude account is free again: round 2 resumes the Claude session, pointed at Gemini's
        state = sqlite3.connect(self.state / "ustabasi.db")
        state.execute("DELETE FROM meta WHERE key='limit_until:a'")
        state.commit()
        state.close()
        env["FAKE_WORKER_MODE"] = "ok"
        self.tick_and_settle(tid, env=env)
        argv = self.last_run_cmd(tid, "worker")["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], claude_sid)
        back = (self.state / "runs" / f"{tid}-r2-worker.prompt").read_text()
        self.assertIn("ran on Gemini CLI", back.split("\n", 1)[0])
        gemini_sid = runs[0]["argv"][runs[0]["argv"].index("--session-id") + 1]
        gemini = next((self.tmp / "gem").glob(f".gemini/tmp/*/chats/session-*-{gemini_sid[:8]}.jsonl"))
        self.assertEqual(handed(back).read_text(), gemini.read_text())
        self.run_until(tid, ["[done", "[failed", "[blocked"], env=env)
        self.assertIn("[done", self.status(tid))


class PiecesTest(unittest.TestCase):
    def test_only_a_google_sign_in_with_a_token_is_used(self):
        tmp = Path(tempfile.mkdtemp())
        cfg = {"gemini_accounts": [{"name": "key", "dir": str(google_home(tmp / "k", kind="gemini-api-key"))},
                                   {"name": "gone", "dir": str(google_home(tmp / "n", token=None))},
                                   {"name": "plan", "dir": str(google_home(tmp / "p"))}]}
        self.assertEqual([a["name"] for a in supervisor.gemini_accounts(cfg)], ["plan"])

    def test_the_report_is_the_last_json_that_fits_the_schema(self):
        good = {"verdict": "pass", "findings": [], "missing_tests": [], "defects": [], "summary": "ok"}
        bad = {**good, "findings": [{"criterion": "1", "status": "met"}]}      # no detail
        self.assertEqual(supervisor._report_in(f"So:\n```json\n{json.dumps(good)}\n```\n", prompts.VERIFIER_SCHEMA), good)
        self.assertIsNone(supervisor._report_in(f"```json\n{json.dumps(bad)}\n```", prompts.VERIFIER_SCHEMA))
        self.assertIsNone(supervisor._report_in(json.dumps({**good, "verdict": "maybe"}), prompts.VERIFIER_SCHEMA))

    def test_a_spent_plan_is_a_limit_and_a_lost_sign_in_an_auth_failure(self):
        run = Path(tempfile.mkdtemp())
        (run / "cmd.json").write_text(json.dumps({"env": {"USTABASI_ROLE": "worker"}}))
        (run / "stdout.log").write_text(json.dumps({"type": "result", "status": "error", "error": {
            "message": "[API Error: You have exhausted your capacity on this model. (Status: RESOURCE_EXHAUSTED)]"}}))
        result = supervisor._last_result_event(run / "stdout.log")
        self.assertTrue(result["is_error"])
        self.assertTrue(supervisor._limit_hit(run, result))
        (run / "stdout.log").write_text("")
        (run / "stderr.log").write_text("Manual authorization is required but the current session is non-interactive.")
        self.assertTrue(supervisor._auth_lost(run, None))


if __name__ == "__main__":
    unittest.main()
