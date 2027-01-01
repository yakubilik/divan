"""The two live scripts answer only the approvals of the chat they made.

e2e.py and client.py are run against a person's own daemon, which sends every chat's events
to every client. They are loaded here without being run (no daemon, no model turn) and their
own rules are asked about requests of their chat and of another one.
"""
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(f"live_{name}", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, [str(HERE / f"{name}.py")]     # neither may parse ours
    try:
        spec.loader.exec_module(module)
    finally:
        sys.argv = argv
    return module


def request(chat, danger=False):
    return {"type": "event", "event": "approval.request", "chat_id": chat,
            "data": {"request_id": "r1", "danger": danger, "preview": "edit a file"}}


class E2eApprovals(unittest.TestCase):
    def setUp(self):
        self.e2e = load("e2e")

    def test_its_own_chats_safe_request_is_allowed(self):
        self.assertTrue(self.e2e.approvable(request("mine"), "mine"))

    def test_another_chats_request_is_left_alone(self):
        self.assertFalse(self.e2e.approvable(request("theirs"), "mine"))

    def test_nothing_is_answered_before_its_chat_exists(self):
        self.assertFalse(self.e2e.approvable(request("theirs"), None))

    def test_a_dangerous_request_is_left_to_the_deny_check(self):
        self.assertFalse(self.e2e.approvable(request("mine", danger=True), "mine"))


class ClientApprovals(unittest.TestCase):
    def setUp(self):
        self.client = load("client")

    def test_another_chats_events_are_not_acted_on(self):
        self.assertFalse(self.client.ours(request("theirs"), "mine"))
        self.assertFalse(self.client.ours(request("theirs"), None))
        self.assertTrue(self.client.ours(request("mine"), "mine"))
        self.assertTrue(self.client.ours({"type": "event", "event": "host.status", "data": {}}, None))

    def test_auto_allow_asks_the_person_about_a_dangerous_request(self):
        self.assertEqual(self.client.auto_decision({"danger": False}, True), "allow")
        self.assertIsNone(self.client.auto_decision({"danger": True}, True))
        self.assertIsNone(self.client.auto_decision({"danger": False}, False))


if __name__ == "__main__":
    unittest.main()
