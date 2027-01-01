"""The read-only MCP bridge: what it reads, what it masks, what it refuses."""
import json
import sqlite3

import pytest

from divan import mcp_bridge as mb


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DIVAN_HOME", str(tmp_path))
    db = sqlite3.connect(tmp_path / "db.sqlite")
    db.executescript("""
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT, provider TEXT, status TEXT,
          archived INTEGER, cwd TEXT, task TEXT, done TEXT, last_preview TEXT,
          created_at REAL, updated_at REAL, project_id TEXT);
        CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT,
          type TEXT, payload TEXT, ts REAL);
        INSERT INTO projects VALUES ('p1', 'Divan');
        INSERT INTO chats VALUES ('abcd1111', 'divan · newsletter', 'claude', 'idle', 0, '/x',
          'write the newsletter', 'written', '', 1, 20, 'p1');
        INSERT INTO chats VALUES ('abcd2222', 'babysee fix', 'codex', 'running', 1, '/y',
          '', '', '', 1, 10, NULL);
    """)
    def ev(chat, typ, text, ts):
        db.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                   (chat, typ, json.dumps({"text": text}), ts))
    ev("abcd1111", "message.user", "first question", 1)
    ev("abcd1111", "message.assistant", "old answer", 2)
    ev("abcd1111", "message.user", "key sk-ant-api03-" + "A" * 90 + " use this", 3)
    ev("abcd1111", "message.assistant", "alpha", 4)
    ev("abcd1111", "message.assistant", "bravo", 5)
    db.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES ('abcd1111','turn.done','{}',6)")
    db.commit()
    db.close()
    return tmp_path


def test_list_newest_first_and_search(home):
    assert [c["id"] for c in mb.list_chats()["chats"]] == ["abcd1111", "abcd2222"]
    assert [c["id"] for c in mb.list_chats("divan")["chats"]] == ["abcd1111"]
    assert [c["id"] for c in mb.list_chats(running_only=True)["chats"]] == ["abcd2222"]
    assert [c["id"] for c in mb.list_chats(include_archived=False)["chats"]] == ["abcd1111"]


def test_result_is_the_newest_turn_only_and_masked(home):
    r = mb.chat_result("abcd11")
    assert r["state"] == "finished"
    assert r["answer"] == "alpha\n\nbravo"
    assert "sk-ant-api03" not in json.dumps(r)


def test_read_chat_oldest_first(home):
    msgs = mb.read_chat("abcd1111", last=2)["messages"]
    assert [m["text"] for m in msgs] == ["alpha", "bravo"]


def test_running_chat_says_so(home):
    assert mb.chat_result("abcd2222")["state"] == "still working"


def test_refuses_short_or_ambiguous_ids(home):
    with pytest.raises(mb.Refused):
        mb.read_chat("ab")
    with pytest.raises(mb.Refused):
        mb.read_chat("abcd")
    with pytest.raises(mb.Refused):
        mb.read_chat("ffff0000")


def test_database_is_opened_read_only(home):
    with mb._connect() as conn, pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM chats")


def test_ticket_preserves_queue_shape_and_masks_all_strings_before_truncation(monkeypatch):
    dummy = "sk-ant-api03-" + "A" * 140
    events = [{"kind": "start", "ts": 1, "msg": "worker round 1 pid 42 model dummy account fixture"},
              {"kind": "failed", "ts": 2, "msg": "Dummy failure " + dummy}]
    steps = mb.ustabasi._steps(events, "failed")
    row = {"id": 7, "title": "Fixture " + dummy, "status": "failed", "stage": "worker", "round": 1,
           "repo": "/fixture", "branch": dummy, "created_at": 1, "updated_at": 2,
           "started_at": 1, "finished_at": 2, "escalation": "", "notes": "[]",
           "card": json.dumps({"goal": dummy, "summary": "Fixture summary"}),
           "verdict": json.dumps({"ok": False, "findings": [{"note": dummy}], dummy: "Dummy"})}
    with sqlite3.connect(":memory:") as conn:
        conn.row_factory = sqlite3.Row
        stored = conn.execute("SELECT " + ", ".join(f"? AS {k}" for k in row), list(row.values())).fetchone()
        ticket = mb.ustabasi._ticket(stored, events[-1], [(1, 1)], dummy, steps, git=False)
    monkeypatch.setattr(mb.ustabasi, "snapshot", lambda **kwargs: {"available": True, "tickets": [ticket]})
    result = mb.ticket(7)
    assert result["verdict"]["ok"] is False
    assert result["steps"][0]["stage"] == "worker"
    assert result["steps"][0]["outcome"] == "failed"
    assert result["steps"][0]["round"] == 1 and result["steps"][0]["pid"] == 42
    assert result["steps"][0]["at"] == 1 and result["steps"][0]["ended_at"] == 2
    assert "sk-ant-api03-" not in json.dumps([result, mb.list_tickets(), steps])
    assert "secret" in result["steps"][0]["note"]


def test_chat_metadata_is_masked_too(home):
    dummy = "sk-ant-api03-" + "B" * 90
    with sqlite3.connect(home / "db.sqlite") as conn:
        conn.execute("UPDATE projects SET name = ?", (dummy,))
        conn.execute("UPDATE chats SET cwd = ?", (dummy,))
    for result in (mb.list_chats(), mb.read_chat("abcd1111"), mb.chat_result("abcd1111")):
        assert "sk-ant-api03-" not in json.dumps(result)


def test_awaiting_approval_stopped_turns_and_long_answer_tail(home):
    with sqlite3.connect(home / "db.sqlite") as conn:
        conn.execute("INSERT INTO chats VALUES ('wait3333', 'needs ok', 'claude', 'awaiting_approval', 0, '/z',"
                     " '', '', 'Bash: rm -rf build', 1, 30, NULL)")
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("wait3333", "message.user", json.dumps({"text": "clean build"}), 1))

        conn.execute("INSERT INTO chats VALUES ('stop4444', 'halted', 'claude', 'idle', 0, '/z',"
                     " '', '', 'Stopped', 1, 25, NULL)")
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("stop4444", "message.user", json.dumps({"text": "refactor"}), 1))
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("stop4444", "message.assistant", json.dumps({"text": "starting work"}), 2))
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("stop4444", "turn.done", json.dumps({"stop_reason": "interrupted"}), 3))

        conn.execute("INSERT INTO chats VALUES ('long5555', 'long report', 'claude', 'idle', 0, '/z',"
                     " '', '', 'done', 1, 15, NULL)")
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("long5555", "message.user", json.dumps({"text": "investigate"}), 1))
        secret = "sk-ant-api03-" + "C" * 90
        early = "early progress " * 400 + secret + " middle " * 500
        conclusion = "FINAL REPORT: everything verified and green."
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("long5555", "message.assistant", json.dumps({"text": early}), 2))
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("long5555", "message.assistant", json.dumps({"text": conclusion}), 3))
        conn.execute("INSERT INTO events (chat_id, type, payload, ts) VALUES (?,?,?,?)",
                     ("long5555", "turn.done", json.dumps({"stop_reason": "end_turn"}), 4))

    running_ids = [c["id"] for c in mb.list_chats(running_only=True)["chats"]]
    assert "wait3333" in running_ids and "abcd2222" in running_ids
    waiting = mb.chat_result("wait3333")
    assert waiting["state"] == "waiting for the user's approval"
    assert waiting["chat"]["running"] is True and waiting["chat"]["awaiting_approval"] is True

    stopped = mb.chat_result("stop4444")
    assert stopped["state"] == "stopped"
    assert stopped["answer"] == "starting work"

    long_res = mb.chat_result("long5555")
    assert long_res["state"] == "finished"
    assert long_res["answer"].endswith(conclusion)
    assert "earlier characters" in long_res["answer"]
    assert "sk-ant-api03-" not in long_res["answer"]
