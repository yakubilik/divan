"""A repository's own recipe for trying a change like a person (`.claude/skills/verify/SKILL.md`)
reaches the queue's worker, whose session has skills switched off (30 Dec 2026).

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from ustabasi import config, prompts

TICKET = {"id": 1, "title": "t", "round": 1, "repo": "/r", "branch": "b", "base_branch": "main", "worktree": "/w"}


class VerifyRecipeTest(unittest.TestCase):
    def test_the_worker_is_told_the_file_because_its_session_has_no_skills(self):
        self.assertIn("--disable-slash-commands", config.DEFAULTS["claude_common_flags"])
        p = prompts.worker_prompt(TICKET, {"goal": "g", "done_criteria": ["d"], "verify_cmd": "true"}, [])
        self.assertIn(".claude/skills/verify/SKILL.md", p)
        # beside the tests, never instead of them, and nothing of it left running
        self.assertIn("beside the tests of rules 4 and 5, never instead of them", p)
        self.assertIn("you stop before you report", p)
        self.assertLess(p.index("4c. "), p.index("4d. "))


if __name__ == "__main__":
    unittest.main()
