"""words: what the queue writes for its owner comes from a pack in the owner's language, and is
English where there is none; and every line the code asks for is one the tables have.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import config, notify, prompts, words  # noqa: E402

# a language code no pack of the maintainer's is named after: the pack here is made up
LANG = "xx"


class PackCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="ustabasi-lang-"))
        env = mock.patch.dict(os.environ, {"DIVAN_LANG_DIR": str(self.dir)})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = self.dir / "config.json"
        cfg = mock.patch.object(config, "CONFIG_FILE", self.cfg)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))
        words._cache.clear()

    def pack(self, area: str, data, lang: str = LANG) -> None:
        path = self.dir / lang / "ustabasi" / f"{area}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))

    def owner(self, lang: str) -> None:
        self.cfg.write_text(json.dumps({"owner_language": lang}))


class PackTest(PackCase):
    def test_a_pack_overrides_a_templated_line(self):
        self.pack("notify", {"hand_merged": "PACKED merge {sha}"})
        self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="abc1234"), "PACKED merge abc1234")
        self.assertEqual(words.say("notify.hand_merged", lang="en", sha="abc1234"),
                         "merged by hand (abc1234), closed.")

    def test_a_missing_pack_falls_back_to_english(self):
        self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="abc1234"),
                         "merged by hand (abc1234), closed.")

    def test_a_key_the_pack_lacks_a_slot_it_invents_and_a_broken_pack_are_english(self):
        english = words.say("notify.hand_merged", lang="en", sha="abc1234")
        self.pack("notify", {"digest_title": "PACKED"})                  # no such text for this key
        self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="abc1234"), english)
        self.pack("notify", {"hand_merged": "PACKED {sha} {nothing}"})   # a slot the call has no value for
        self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="abc1234"), english)
        self.pack("notify", "[not an object")
        self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="abc1234"), english)

    def test_a_pack_may_leave_a_slot_out(self):
        self.pack("notify", {"hand_merged": "PACKED"})
        self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="abc1234"), "PACKED")

    def test_the_machine_wide_pack_is_read_when_the_home_has_none_and_nobody_else_can_write_it(self):
        home, shared = self.dir / "home", self.dir / "shared"
        (shared / LANG / "ustabasi").mkdir(parents=True)
        file = shared / LANG / "ustabasi" / "notify.json"
        file.write_text(json.dumps({"hand_merged": "SHARED {sha}"}))
        shared.chmod(0o755)
        file.chmod(0o644)
        with mock.patch.dict(os.environ, {"DIVAN_LANG_DIR": ""}), mock.patch.object(config, "DIVAN_HOME", home), \
                mock.patch.object(words, "SHARED_DIR", shared):
            self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="x"), "SHARED x")
            (home / "lang" / LANG / "ustabasi").mkdir(parents=True)     # a home of its own wins
            (home / "lang" / LANG / "ustabasi" / "notify.json").write_text(json.dumps({"hand_merged": "HOME {sha}"}))
            self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="x"), "HOME x")
            (home / "lang" / LANG / "ustabasi" / "notify.json").unlink()
            (home / "lang" / LANG / "ustabasi").rmdir()
            (home / "lang" / LANG).rmdir()
            (home / "lang").rmdir()
            file.chmod(0o666)                                           # anybody could change it: not read
            words._cache.clear()
            self.assertEqual(words.say("notify.hand_merged", lang=LANG, sha="x"), "merged by hand (x), closed.")

    def test_the_owners_language_is_read_from_the_config(self):
        self.pack("notify", {"answer": "PACKED answer {id}", "detail": "PACKED detail {id}"})
        self.pack("push", {"blocked": "PACKED push"})
        self.owner(LANG)
        msg = notify.escalation_message(7, "A title", "blocked", "- which one?")
        # what a program reads stays as it was; what a person reads is the pack's
        self.assertTrue(msg.startswith("#7 ⛔ A title — BLOCKED\n"), msg)
        self.assertTrue(msg.endswith("PACKED answer 7\nPACKED detail 7"), msg)
        self.assertEqual(json.loads(notify._rac_payload(7, "A title", "blocked"))["line"], "PACKED push")
        self.assertEqual(json.loads(notify._rac_payload(7, "A title", "done"))["line"], "done")
        self.owner("en")
        msg = notify.escalation_message(7, "A title", "blocked", "- which one?")
        self.assertTrue(msg.endswith('Answer: ustabasi note 7 "..."\nDetail: ustabasi show 7'), msg)
        self.assertEqual(json.loads(notify._rac_payload(7, "A title", "blocked"))["line"], "waiting for an answer")

    def test_a_worker_and_a_verifier_write_for_an_owner_who_does_not_read_english(self):
        ticket = {"title": "t", "worktree": "/tmp/wt", "branch": "b", "base_branch": "main", "round": 1}
        card = {"goal": "g", "done_criteria": ["c"]}
        for lang, told in (("en", False), ("tr", True)):
            worker = prompts.worker_prompt(ticket, card, [], owner_language=lang)
            verifier = prompts.verifier_prompt(ticket, card, [], {}, "", "", 0, owner_language=lang)
            self.assertEqual("never copy it into a commit message" in worker, told, lang)
            self.assertEqual("The owner reads your verdict in Turkish" in verifier, told, lang)
        # no git-bound field is in the owner's language: the rule keeps `commits` and the rest as they are
        self.assertIn("keep `criterion`, `owner_note`, `tests_run` and `commits` exactly as they are", worker)


class UsedLinesTest(unittest.TestCase):
    """Every `words.say("area.name", ...)` the queue's code makes names a line the tables have,
    and gives it the values its slots ask for: a typo would show as a bare `{slot}` on a phone,
    in a branch no other test takes."""

    FILES = ("supervisor.py", "cli.py", "notify.py")
    #: keys the code builds from a variable
    BUILT = [f"notify.merge_why_{w}" for w in
             ("uncommitted", "dirty", "middle", "branch", "conflict", "conflict_tried", "check", "other")] \
        + [f"notify.ci_{c}" for c in ("failure", "cancelled", "timed_out", "startup_failure")] \
        + ["notify.limit_five_hour", "notify.limit_weekly", "notify.limit_unknown", "notify.kept_comparison",
           "notify.kept_no_merge", "notify.auth_fix_gemini", "notify.auth_fix_claude"]

    def calls(self):
        for name in self.FILES:
            tree = ast.parse((ROOT / "ustabasi" / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "say"
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "words"):
                    yield name, node

    def test_every_line_asked_for_exists_and_gets_its_slots(self):
        seen = 0
        for name, node in self.calls():
            first = node.args[0]
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                continue                              # a conditional or built key: BUILT below
            key = first.value
            self.assertTrue(words.has(key), f"{name}:{node.lineno} asks for {key}, which no table has")
            area, _, short = key.partition(".")
            if any(k.arg is None for k in node.keywords):
                continue
            given = {k.arg for k in node.keywords} - {"lang"}
            wanted = set(re.findall(r"\{(\w+)\}", words.TABLES[area][short]))
            self.assertEqual(given, wanted, f"{name}:{node.lineno} {key}")
            seen += 1
        self.assertGreater(seen, 40)

    def test_the_lines_built_from_a_variable_exist(self):
        for key in self.BUILT:
            self.assertTrue(words.has(key), key)


if __name__ == "__main__":
    unittest.main()
