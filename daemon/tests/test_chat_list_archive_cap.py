"""`chat.list` sends only the newest archived chats unless asked for all.

    uv run python -m pytest -q tests/test_chat_list_archive_cap.py

29 Nov 2026: 1001 archived chats made the list 1.4 MB; the phone stopped
reading it part way, the daemon dropped the socket and the app never opened.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from divan.db import DB


def _db_with(archived: int, current: int) -> DB:
    db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
    for i in range(archived):
        c = db.create_chat(title=f"old {i}")
        db.update_chat(c["id"], archived=1)
    for i in range(current):
        db.create_chat(title=f"now {i}")
    return db


def test_the_archive_is_capped_and_the_list_is_not() -> None:
    db = _db_with(archived=30, current=5)
    rows = db.list_chats(True, archived_limit=10)
    assert sum(1 for r in rows if not r["archived"]) == 5
    kept = [r["title"] for r in rows if r["archived"]]
    assert len(kept) == 10
    # The newest archived ones are the ones kept.
    assert set(kept) == {f"old {i}" for i in range(20, 30)}


def test_no_limit_is_everything_and_no_archive_is_none() -> None:
    db = _db_with(archived=30, current=5)
    assert len(db.list_chats(True)) == 35
    assert len(db.list_chats(True, archived_limit=None)) == 35
    assert len(db.list_chats(False, archived_limit=10)) == 5


def test_the_server_caps_by_default() -> None:
    from divan import server
    src = Path(server.__file__).read_text(encoding="utf-8")
    assert server.ARCHIVED_IN_LIST <= 200
    assert 'd.get("archived_limit", ARCHIVED_IN_LIST)' in src


def test_the_archive_pages_newest_first() -> None:
    db = _db_with(archived=25, current=3)
    first = db.archived_page(None, 10)
    assert [r["title"] for r in first] == [f"old {i}" for i in range(24, 14, -1)]
    nxt = db.archived_page(first[-1]["updated_at"], 10)
    assert [r["title"] for r in nxt] == [f"old {i}" for i in range(14, 4, -1)]
    last = db.archived_page(nxt[-1]["updated_at"], 10)
    assert len(last) == 5 and all(r["archived"] for r in first + nxt + last)
