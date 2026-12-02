"""A question asked from a chat goes to that chat first, and to the phone only after.

The owner, 25 Oct 2026: "if you cannot answer the message that came to you either, then let it come to me." A
ticket filed from a chat (card.origin_chat) that blocks used to reach him three ways at
once: the Divan daemon's post into the chat, the push and Telegram. Now the `blocked` row
is recorded for the chat alone; the first reminder, `chat_first_minutes` later, or the
chat's own `ustabasi escalate` is what reaches the phone. Both external paths are the fake
in tests/fakebin/notify, so "not invoked" is read off what it wrote down.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest

import isolate  # noqa: E402,F401  (before ustabasi: fake xcrun, throwaway state)
from test_notify import ROOT, NotifyBase  # noqa: E402

ASK = "Which Stripe account should it use?"


class ChatFirstBase(NotifyBase):
    def chat_ticket(self, chat: str | None = "chat-42") -> int:
        """A queued ticket, filed from `chat` the way the CLI records it (DIVAN_CHAT_ID)."""
        env = {**self.env, **({"DIVAN_CHAT_ID": chat} if chat else {})}
        if not chat:
            env.pop("DIVAN_CHAT_ID", None)
        p = self.tmp / "t.json"
        p.write_text(json.dumps({"title": "Fake feature", "repo": str(self.repo), "base_branch": "main",
                                 "card": {"goal": "g", "done_criteria": ["c"], "verify_cmd": "true"}}))
        return int(self.cli("add", "--json", str(p), env=env).split("#")[1].split()[0])

    def py(self, code: str) -> None:
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def escalate(self, tid: int, status: str = "blocked") -> None:
        """What the supervisor does when a worker blocks (or gives up) on this ticket."""
        self.py("from ustabasi import db, supervisor\n"
                "with db.tx() as conn:\n"
                f"    supervisor._escalate(conn, db.get(conn, {tid}), 'the worker essay', "
                f"status={status!r}, ask={ASK!r})\n")

    def events(self, tid: int, kind: str) -> list[dict]:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        conn.row_factory = sqlite3.Row
        out = [dict(r) for r in conn.execute("SELECT * FROM events WHERE ticket_id=? AND kind=?",
                                             (tid, kind))]
        conn.close()
        return out

    def status(self, tid: int) -> str:
        conn = sqlite3.connect(self.state / "ustabasi.db")
        s = conn.execute("SELECT status FROM tickets WHERE id=?", (tid,)).fetchone()[0]
        conn.close()
        return s


class ChatFirstBlockTest(ChatFirstBase):
    def test_a_chat_ticket_s_question_goes_to_the_chat_only(self):
        tid = self.chat_ticket()
        self.escalate(tid)
        rows = self.rows(tid, "blocked")
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(json.loads(rows[0]["paths"]), {"chat": {"ok": True}})
        self.assertEqual(rows[0]["ok"], 1)
        self.assertIn(ASK, rows[0]["text"], "the chat wake reads the question off this row")
        self.assertEqual(self.sent_for(tid), [], "neither push nor Telegram may be invoked")
        self.assertEqual(self.status(tid), "blocked")

    def test_a_ticket_without_a_chat_still_reaches_the_phone_at_once(self):
        tid = self.chat_ticket(chat=None)
        self.escalate(tid)
        rows = self.rows(tid, "blocked")
        self.assertEqual(len(rows), 1, rows)
        paths = json.loads(rows[0]["paths"])
        self.assertEqual(set(paths), {"rac", "telegram"})
        self.assertTrue(paths["rac"]["ok"] and paths["telegram"]["ok"], paths)
        sent = self.sent_for(tid)
        self.assertEqual([s["path"] for s in sent], ["rac", "telegram"])
        self.assertEqual(json.loads(sent[0]["text"])["data"]["kind"], "blocked")
        self.assertIn(ASK, sent[1]["text"])

    def test_failed_and_done_of_a_chat_ticket_are_delivered_as_today(self):
        tid = self.chat_ticket()
        self.escalate(tid, status="failed")
        paths = json.loads(self.rows(tid, "failed")[0]["paths"])
        self.assertEqual(set(paths), {"rac", "telegram"})
        self.py("from ustabasi import notify\n"
                f"notify.send('#{tid} ✅ Fake feature — done', ticket_id={tid}, kind='done',\n"
                "            title='Fake feature')\n")
        paths = json.loads(self.rows(tid, "done")[0]["paths"])
        self.assertTrue(paths["rac"]["ok"] and paths["telegram"]["ok"], paths)
        kinds = [(s["path"], json.loads(s["text"])["data"]["kind"] if s["path"] == "rac" else None)
                 for s in self.sent_for(tid)]
        self.assertEqual(kinds, [("rac", "failed"), ("telegram", None), ("rac", "done"), ("telegram", None)])


class ChatFirstReminderTest(ChatFirstBase):
    def test_the_first_reminder_comes_after_chat_first_minutes_to_the_phone(self):
        tid = self.chat_ticket()
        self.escalate(tid)
        self.rewind(tid, 19 * 60)
        self.cli("tick")
        self.assertEqual(self.rows(tid, "reminder"), [], "the chat still has a minute")
        self.rewind(tid, 2 * 60)                       # 21 minutes: past the default 20
        self.cli("tick")
        rem = self.rows(tid, "reminder")
        self.assertEqual(len(rem), 1, rem)
        paths = json.loads(rem[0]["paths"])
        self.assertTrue(paths["rac"]["ok"] and paths["telegram"]["ok"], paths)
        sent = self.sent_for(tid)
        self.assertEqual([s["path"] for s in sent], ["rac", "telegram"])
        self.assertEqual(json.loads(sent[0]["text"])["data"]["kind"], "reminder")
        self.assertIn("reminder 1/6", sent[1]["text"])
        # after the first, the ordinary hourly gap
        self.rewind(tid, 59 * 60)
        self.cli("tick")
        self.assertEqual(len(self.rows(tid, "reminder")), 1)
        self.rewind(tid, 2 * 60)
        self.cli("tick")
        self.assertEqual(len(self.rows(tid, "reminder")), 2)

    def test_chat_first_minutes_is_the_config_key(self):
        self.write_cfg(chat_first_minutes=5)
        tid = self.chat_ticket()
        self.escalate(tid)
        self.rewind(tid, 6 * 60)
        self.cli("tick")
        self.assertEqual(len(self.rows(tid, "reminder")), 1)

    def test_a_ticket_without_a_chat_keeps_reminder_first_minutes(self):
        tid = self.chat_ticket(chat=None)
        self.escalate(tid)
        self.rewind(tid, 21 * 60)
        self.cli("tick")
        self.assertEqual(self.rows(tid, "reminder"), [], "30 minutes still holds without a chat")
        self.rewind(tid, 10 * 60)
        self.cli("tick")
        self.assertEqual(len(self.rows(tid, "reminder")), 1)


class EscalateCommandTest(ChatFirstBase):
    def test_escalate_hands_the_question_to_the_phone_now(self):
        tid = self.chat_ticket()
        self.escalate(tid)
        self.assertEqual(self.sent_for(tid), [])
        out = self.cli("escalate", str(tid), "why: I do not have the account details")
        self.assertIn(f"#{tid} escalated", out)
        sent = self.sent_for(tid)
        self.assertEqual([s["path"] for s in sent], ["rac", "telegram"], sent)
        push = json.loads(sent[0]["text"])
        self.assertEqual(push["data"]["kind"], "blocked")
        self.assertNotIn("account details", json.dumps(push, ensure_ascii=False), "the banner carries no detail")
        self.assertIn(ASK, sent[1]["text"])
        self.assertIn("why: I do not have the account details", sent[1]["text"])
        rows = self.rows(tid, "blocked")
        self.assertEqual(len(rows), 2, rows)
        self.assertEqual(set(json.loads(rows[-1]["paths"])), {"rac", "telegram"})
        self.assertEqual(rows[-1]["text"], sent[1]["text"])
        self.assertEqual(len(self.events(tid, "escalated")), 1)
        self.assertEqual(self.status(tid), "blocked")

    def test_escalate_refuses_a_ticket_that_is_not_blocked(self):
        tid = self.chat_ticket()
        r = subprocess.run([sys.executable, "-m", "ustabasi.cli", "escalate", str(tid), "why"],
                           cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        msg = (r.stdout + r.stderr).strip()
        self.assertEqual(len(msg.splitlines()), 1, msg)
        self.assertIn("queued", msg)
        self.assertEqual(self.sent_for(tid), [])
        self.assertEqual(self.rows(tid), [])
        self.assertEqual(self.status(tid), "queued")


if __name__ == "__main__":
    unittest.main()
