"""A ticket can name a Gemini model for its worker or verifier, and can be a comparison run.

The owner, 8 Dec 2026: in 737 runs no ticket had run on Gemini, which the queue used only as a
fallback and on agy's own default model. To compare Gemini 4 Neon with Opus on real tickets the
same ticket runs on both engines side by side and only the better branch is merged, by hand.
So a model id decides the engine of a role (`add --model gemini-4-neon-xhigh`), a fallback run
gets the models the config names (`gemini_models`), a card can say it is not to be merged
(`add --no-merge`), and `show` says which engine and model every run used.

Every agy here is tests/fakebin/gemini: no test starts a real agy session.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_gemini import GEMINI, google_home  # noqa: E402
from test_loop import LoopCase  # noqa: E402

from ustabasi import cli, supervisor  # noqa: E402

ENDED = ["[done", "[blocked", "[failed"]


class GeminiModelCase(LoopCase):
    """The throwaway queue with one free Claude account (a) and one Gemini account (g)."""

    def setUp(self):
        super().setUp()
        self._cfg(gemini_bin=str(GEMINI), auth_second_try_seconds=0,
                  gemini_accounts=[{"name": "g", "dir": str(google_home(self.tmp / "gem"))}])
        self.said = self.tmp / "gemini-prompts.jsonl"
        self.env["FAKE_GEMINI_PROMPTS"] = str(self.said)

    def gemini_runs(self) -> list[dict]:
        return [json.loads(line) for line in self.said.read_text().splitlines()] if self.said.exists() else []

    def add(self, *flags: str, check: bool = True) -> subprocess.CompletedProcess:
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "add", "--repo", str(self.repo),
                            "--title", "Fake feature", "--goal", "add feature.txt", "--base", "main",
                            "--done", "feature.txt exists", "--done", "has a test",
                            "--verify", "test -f feature.txt", *flags],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        if check:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def filed(self, *flags: str) -> int:
        return int(self.add(*flags).stdout.split("#")[1].split()[0])

    def runs_of(self, tid: int, stage: str) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted((self.state / "runs").glob(f"{tid}-*/r*-{stage}-*/cmd.json"))]

    def meta(self, key: str):
        conn = sqlite3.connect(self.state / "ustabasi.db")
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        conn.close()
        return row[0] if row else None


class OwnModelTest(GeminiModelCase):
    def test_a_gemini_worker_model_runs_the_worker_through_agy_and_the_verifier_on_claude(self):
        out = self.add("--model", "gemini-4-neon-xhigh").stdout
        self.assertIn("worker gemini-4-neon-xhigh on Gemini", out)
        tid = int(out.split("#")[1].split()[0])
        self.assertIn("[done", self.run_until(tid, ENDED))

        # every worker run went through agy on the Gemini account, with the ticket's model,
        # although the Claude account was free the whole time
        workers = self.runs_of(tid, "worker")
        self.assertTrue(workers)
        for w in workers:
            self.assertEqual(w["argv"][0], str(GEMINI))
            self.assertEqual(w["argv"][w["argv"].index("--model") + 1], "gemini-4-neon-xhigh")
            self.assertEqual((w["env"]["USTABASI_ACCOUNT"], w["env"]["USTABASI_PROVIDER"]), ("g", "gemini"))
        self.assertEqual({r["role"] for r in self.gemini_runs()}, {"worker"})
        self.assertTrue(all(r["argv"][r["argv"].index("--model") + 1] == "gemini-4-neon-xhigh"
                            for r in self.gemini_runs()))
        # and every verifier on Claude, with the config's verifier model, on the Claude account
        verifiers = self.runs_of(tid, "verifier")
        self.assertTrue(verifiers)
        for v in verifiers:
            self.assertEqual(v["argv"][0], str(Path(json.loads(self.cfg.read_text())["claude_bin"])))
            self.assertEqual(v["argv"][v["argv"].index("--model") + 1], "claude-sonnet-5-5")
            self.assertEqual(v["env"]["USTABASI_ACCOUNT"], "a")
            self.assertNotIn("USTABASI_PROVIDER", v["env"])

        # `show` names the engine and model of every run
        show = self.cli("show", str(tid))
        self.assertIn("models: worker gemini-4-neon-xhigh (Gemini) · triage claude-opus-5-5 (Claude) · "
                      "verifier claude-sonnet-5-5 (Claude)", show)
        runs = show.split("\nRuns:\n", 1)[1].split("\n\n", 1)[0].splitlines()
        self.assertEqual(len([r for r in runs if " worker " in r]), len(workers))
        for line in runs:
            if " worker " in line:
                self.assertIn("Gemini gemini-4-neon-xhigh  (g)", line)
            elif " verifier " in line:
                self.assertIn("Claude claude-sonnet-5-5  (a)", line)
            else:
                self.assertIn("check    shell, no model", line)
        # the queue's own start line carries the engine (the board reads it there)
        conn = sqlite3.connect(self.state / "ustabasi.db")
        starts = [m for (m,) in conn.execute("SELECT msg FROM events WHERE ticket_id=? AND kind='start'", (tid,))]
        conn.close()
        self.assertTrue(any(m.endswith("model gemini-4-neon-xhigh account g engine gemini") for m in starts), starts)
        self.assertTrue(any(m.endswith("model claude-sonnet-5-5 account a engine claude") for m in starts), starts)

    def test_a_gemini_verifier_model_leaves_the_worker_on_claude(self):
        tid = self.filed("--verifier-model", "gemini-4-neon-high")
        self.assertIn("[done", self.run_until(tid, ENDED))
        self.assertTrue(all(w["argv"][0] != str(GEMINI) for w in self.runs_of(tid, "worker")))
        self.assertEqual({r["role"] for r in self.gemini_runs()}, {"verifier"})
        for r in self.gemini_runs():
            self.assertEqual(r["argv"][r["argv"].index("--model") + 1], "gemini-4-neon-high")
            self.assertNotIn("--dangerously-skip-permissions", r["argv"], "the verifier must not write")

    def test_a_gemini_role_waits_for_a_gemini_account_alone_and_the_queue_runs_on(self):
        gem = self.filed("--model", "gemini-4-neon-xhigh")
        plain = self.ticket()
        self.limit_account("g")
        self.cli("tick")
        self.assertIn("[queued", self.status(gem))
        self.assertIn("[running", self.status(plain), "the Claude ticket behind it starts")
        self.assertIsNone(self.meta("paused_until"), "a Gemini account's limit pauses no Claude ticket")
        self.assertIn(f"#{gem} worker waits for a Gemini account", (self.state / "supervisor.log").read_text())
        self.assertEqual(self.gemini_runs(), [])
        self.assertEqual(self.runs_of(gem, "worker"), [], "never run on Claude meanwhile")
        # the Gemini account is free again: the next pass starts it there
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.execute("DELETE FROM meta WHERE key='limit_until:g'")
        conn.commit()
        conn.close()
        self.tick_and_settle(gem)
        self.assertEqual([r["role"] for r in self.gemini_runs()], ["worker"])

    def test_a_gemini_role_whose_account_hits_its_quota_waits_without_pausing_the_queue(self):
        tid = self.filed("--model", "gemini-4-neon-xhigh")
        env = {**self.env, "FAKE_GEMINI_MODE": "quota"}
        self.tick_and_settle(tid, env=env)
        self.cli("tick", env=env)                     # reaps the refused run
        self.assertIn("[queued", self.status(tid))
        self.assertIsNone(self.meta("paused_until"))
        self.assertIsNotNone(self.meta("limit_until:g"))
        show = self.cli("show", str(tid), "--events", "50")
        self.assertIn("runs on gemini-4-neon-xhigh, so it waits for a Gemini account", show)
        self.assertTrue(all(w["argv"][0] == str(GEMINI) for w in self.runs_of(tid, "worker")))

    def test_a_gemini_verifier_with_no_check_waits_for_its_account_instead_of_failing(self):
        tid = self.ticket(verify_cmd=None, models={"verifier": "gemini-4-neon-high"})
        self.tick_and_settle(tid)                     # the worker, on Claude
        self.limit_account("g")
        for _ in range(3):
            self.cli("tick")
        row = self.ticket_row(tid)
        self.assertEqual((row["status"], row["stage"]), ("queued", "verifier"), self.cli("show", str(tid)))
        self.assertEqual(self.runs_of(tid, "verifier"), [])
        self.assertIsNone(self.meta("paused_until"))

    def test_triage_stays_on_claude(self):
        card = {"models": {"worker": "gemini-4-neon-xhigh", "triage": "gemini-4-neon-high"}}
        self.assertTrue(supervisor.gemini_role({}, card, "worker"))
        self.assertFalse(supervisor.gemini_role({}, card, "triage"))


class FallbackModelTest(GeminiModelCase):
    def test_a_fallback_run_gets_the_configured_gemini_models(self):
        self._cfg(gemini_models={"worker": "gemini-4-neon-xhigh", "verifier": "gemini-4-neon-high"})
        tid = self.ticket()
        self.limit_account("a")                       # every Claude account is limited
        for _ in range(8):
            self.tick_and_settle(tid)
            if {r["role"] for r in self.gemini_runs()} >= {"worker", "verifier"}:
                break
        models = {r["role"]: r["argv"][r["argv"].index("--model") + 1] for r in self.gemini_runs()}
        self.assertEqual(models, {"worker": "gemini-4-neon-xhigh", "verifier": "gemini-4-neon-high"})
        show = self.cli("show", str(tid))
        self.assertIn("on Gemini while every Claude account is limited: worker gemini-4-neon-xhigh · "
                      "verifier gemini-4-neon-high", show)
        self.assertIn("Gemini gemini-4-neon-xhigh  (g)", show)

    def test_with_no_gemini_models_configured_agy_keeps_its_default(self):
        tid = self.ticket()
        self.limit_account("a")
        self.tick_and_settle(tid)
        run, = self.gemini_runs()
        self.assertNotIn("--model", run["argv"])
        self.assertIn("Gemini agy default  (g)", self.cli("show", str(tid)))


class ComparisonRunTest(GeminiModelCase):
    def setUp(self):
        super().setUp()
        # a remote the base would be pushed to, were the ticket merged with push allowed
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin", str(self.remote)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "push", "-q", "origin", "main"], check=True,
                       capture_output=True)

    def refs(self) -> str:
        return subprocess.run(["git", "ls-remote", str(self.remote)], capture_output=True, text=True).stdout

    def test_no_merge_ends_done_with_the_branch_kept_unmerged_and_unpushed(self):
        before_main, before_remote = self.base_sha(), self.refs()
        out = self.add("--no-merge", "--allow", "push", "--model", "gemini-4-neon-xhigh").stdout
        self.assertIn("comparison run: not merged", out)
        tid = int(out.split("#")[1].split()[0])
        self.assertIn("[done", self.run_until(tid, ENDED))
        # it went through worker, check and verifier as any ticket
        for stage in ("worker", "check", "verifier"):
            self.assertTrue(self.runs_of(tid, stage), stage)
        row = self.ticket_row(tid)
        self.assertEqual(json.loads(row["card"])["merge"], False)
        # not merged: main is where it was and has none of the work
        self.assertEqual(self.base_sha(), before_main)
        self.assertFalse((self.repo / "feature.txt").exists())
        # the branch is kept, with the work on it, and so is its worktree
        tip = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "--verify", row["branch"]],
                             capture_output=True, text=True)
        self.assertEqual(tip.returncode, 0, f"branch {row['branch']} is gone")
        self.assertIn("feature.txt", subprocess.run(
            ["git", "-C", str(self.repo), "show", "--name-only", "--format=", f"main..{row['branch']}"],
            capture_output=True, text=True).stdout)
        self.assertTrue(row["worktree"] and Path(row["worktree"]).is_dir())
        # not pushed, though the card allows push: the remote has exactly what it had
        self.assertEqual(self.refs(), before_remote)
        # and `show` says so, as does the done message
        show = self.cli("show", str(tid), "--events", "50")
        self.assertIn(f"merge: not merged (comparison run): branch {row['branch']} kept, not merged and not pushed",
                      show)
        self.assertNotIn("merged into", show)
        done, = self.notifications(tid, ("done",))
        self.assertIn("not merged (comparison run)", done["text"])

    def test_a_queued_comparison_run_says_it_will_not_be_merged(self):
        tid = self.filed("--no-merge")
        self.assertIn("merge: no, a comparison run: it ends done with its branch kept, not merged and not pushed",
                      self.cli("show", str(tid)))

    def test_merge_false_in_a_json_card_is_the_same(self):
        tid = self.ticket(merge=False)
        self.assertIn("[done", self.run_until(tid, ENDED))
        self.assertFalse((self.repo / "feature.txt").exists())
        self.assertIn("not merged (comparison run)", self.cli("show", str(tid)))


class AddRefusesTest(GeminiModelCase):
    def test_an_unknown_gemini_model_is_refused_with_the_ones_offered(self):
        r = self.add("--model", "gemini-4-neon-ultra", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("gemini-4-neon-ultra: no configured Gemini account offers this model. They offer: ", r.stderr)
        self.assertIn("gemini-4-neon-xhigh", r.stderr)
        self.assertNotIn("claude-opus", r.stderr, "agy's Claude models are not Gemini ones")
        self.assertNotIn("#", r.stdout, "nothing was queued")

    def test_a_verifier_model_is_held_to_the_same(self):
        r = self.add("--verifier-model", "gemini-9-nope", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("gemini-9-nope: no configured Gemini account offers this model", r.stderr)

    def test_a_gemini_model_with_no_gemini_account_configured_is_refused(self):
        self._cfg(gemini_accounts=[])
        r = self.add("--model", "gemini-4-neon-xhigh", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("worker model gemini-4-neon-xhigh: no Gemini account is configured (config gemini_accounts)",
                      r.stderr)

    def test_an_account_that_cannot_say_is_named(self):
        (self.tmp / "gem" / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text("{}")
        r = self.add("--model", "gemini-4-neon-xhigh", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("g is not signed in with Google", r.stderr)

    def test_triage_is_never_given_a_gemini_model(self):
        spec = {"title": "Fake feature", "repo": str(self.repo), "base_branch": "main",
                "card": {"goal": "add feature.txt", "done_criteria": ["feature.txt exists"],
                         "models": {"triage": "gemini-4-neon-high"}}}
        p = self.tmp / "t.json"
        p.write_text(json.dumps(spec))
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "add", "--json", str(p)],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("triage runs on Claude", r.stderr)

    def test_a_claude_model_is_not_asked_about(self):
        self.env["FAKE_GEMINI_MODELS"] = ""           # agy would say it offers nothing
        self.assertIn("worker claude-sonnet-5-5,", self.add("--model", "sonnet").stdout)

    def test_a_listed_model_is_taken(self):
        self.env["FAKE_GEMINI_MODELS"] = "gemini-4-neon-high,gemini-4-carbon-low"
        self.assertIn("worker gemini-4-carbon-low on Gemini", self.add("--model", "gemini-4-carbon-low").stdout)


class PiecesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = {**supervisor.config.load(), "gemini_bin": str(GEMINI),
                    "claude_accounts": [{"name": "a", "dir": str(self.tmp / "a")}],
                    "gemini_accounts": [{"name": "g", "dir": str(google_home(self.tmp / "g"))}],
                    "gemini_models": {"worker": "gemini-4-neon-xhigh", "verifier": "gemini-4-neon-high"}}
        supervisor._gemini_usage.clear()
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")

    def tearDown(self):
        supervisor._gemini_usage.clear()

    def test_a_model_id_decides_the_engine_per_role(self):
        card = {"models": {"worker": "gemini-4-neon-xhigh"}}
        self.assertEqual(supervisor.model_engine("gemini-4-neon-xhigh"), "gemini")
        self.assertEqual(supervisor.model_engine("claude-opus-5-5"), "claude")
        self.assertEqual(supervisor.pick_account(self.conn, self.cfg, card, role="worker")["name"], "g")
        self.assertEqual(supervisor.pick_account(self.conn, self.cfg, card, role="verifier")["name"], "a")
        self.assertEqual(supervisor.pick_account(self.conn, self.cfg, card, gemini=False, role="triage")["name"], "a")
        self.assertEqual(supervisor.pick_account(self.conn, self.cfg, {}, role="worker")["name"], "a")

    def test_the_gemini_argv_carries_the_model(self):
        card = {"models": {"worker": "gemini-4-neon-xhigh"}}
        g = supervisor.gemini_accounts(self.cfg)[0]
        argv, env = supervisor._claude_argv(self.cfg, "worker", {}, card, g)
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-neon-xhigh")
        # a fallback verifier on the same account gets the config's verifier model
        argv, _ = supervisor._claude_argv(self.cfg, "verifier", {}, card, g)
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-neon-high")
        # and the Claude run of a Claude role its Claude model
        argv, _ = supervisor._claude_argv(self.cfg, "verifier", {}, card, supervisor.accounts(self.cfg)[0])
        self.assertEqual(argv[argv.index("--model") + 1], "claude-sonnet-5-5")

    def test_a_pinned_gemini_account_is_the_one_a_gemini_role_gets(self):
        self.cfg["gemini_accounts"].append({"name": "g2", "dir": str(google_home(self.tmp / "g2"))})
        card = {"models": {"worker": "gemini-4-neon-xhigh"}, "account": "g2"}
        self.assertEqual(supervisor.pick_account(self.conn, self.cfg, card, role="worker")["name"], "g2")
        # a pin on a Claude account is for the Claude roles
        card = {"models": {"worker": "gemini-4-neon-xhigh"}, "account": "a"}
        self.assertEqual(supervisor.pick_account(self.conn, self.cfg, card, role="worker")["name"], "g")
        self.assertEqual(supervisor.pick_account(self.conn, self.cfg, card, role="verifier")["name"], "a")

    def test_a_comparison_run_is_never_merged_or_pushed(self):
        cfg = {"default_allowed": ["merge", "push"]}
        self.assertEqual(supervisor.ticket_allowed(cfg, {"merge": False, "allowed": ["push"]}), [])
        self.assertTrue(supervisor.is_comparison({"merge": False}))
        self.assertFalse(supervisor.is_comparison({}))

    def test_the_first_comparison_card_as_it_was_filed_is_never_merged_or_pushed(self):
        """#125 (repo navi) was queued for this before it existed, with exactly this card: it must
        never reach navi's main, whatever the config allows by default."""
        card = {"goal": "x", "models": {"worker": "gemini-4-neon-xhigh"}, "merge": False, "allowed": []}
        cfg = {**self.cfg, "default_allowed": ["merge", "push"]}
        self.assertEqual(supervisor.ticket_allowed(cfg, card), [])
        self.assertTrue(supervisor.gemini_role(cfg, card, "worker"))
        self.assertFalse(supervisor.gemini_role(cfg, card, "verifier"))
        row = {"card": json.dumps(card), "branch": "ustabasi/125-x"}
        self.assertEqual(supervisor.kept_line(row, cfg),
                         "not merged (comparison run): branch ustabasi/125-x kept, not merged and not pushed")

    def test_show_reads_the_engine_of_a_run_from_before_engines(self):
        rows = [{"ts": 0, "msg": "worker round 1 pid 5 model - account g"},
                {"ts": 0, "msg": "worker round 2 pid 6 model claude-opus-5-5 account a"},
                {"ts": 0, "msg": "check round 2 pid 7 model - account -"}]
        lines = cli._runs(self.cfg, rows)
        self.assertIn("Gemini agy default  (g)", lines[0])
        self.assertIn("Claude claude-opus-5-5  (a)", lines[1])
        self.assertIn("shell, no model", lines[2])

    def test_agy_models_is_read_for_the_gemini_ids_only(self):
        offered, problems = supervisor.gemini_models_offered(self.cfg)
        self.assertIn("gemini-4-neon-xhigh", offered)
        self.assertIn("gemini-4-hydrogen-xhigh", offered)
        self.assertFalse([m for m in offered if not m.startswith("gemini-")])
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
