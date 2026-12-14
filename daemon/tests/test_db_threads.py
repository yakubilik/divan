"""Concurrent reads and writes on the daemon's shared SQLite connection.

`DB` opens one `sqlite3.Connection` (`check_same_thread=False`) shared with
`divan.Board` and `residents.Store`. Handlers run work in `asyncio.to_thread`
while the event loop thread reads the same connection; every read and write on
it must serialize without deadlocking nested calls.
"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from divan import divan as divanmod, residents as residentsmod, server
from divan.config import Config


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(server.Server, "_load_accounts", lambda self: None)
    s = server.Server(Config())
    yield s
    s.db._c.close()


def _seed(srv: server.Server, tmp_path) -> list[str]:
    repo_a = tmp_path / "alpha"
    repo_b = tmp_path / "beta"
    repo_a.mkdir()
    repo_b.mkdir()
    pa = srv.db.divan.create_project("Alpha", repos=[str(repo_a)])
    pb = srv.db.divan.create_project("Beta", repos=[str(repo_b)])

    chat_ids: list[str] = []
    for i in range(12):
        repo = repo_a if i % 2 == 0 else repo_b
        pid = pa["id"] if i % 2 == 0 else pb["id"]
        c = srv.db.create_chat(title=f"Chat {i}", cwd=str(repo))
        srv.db.set_project(c["id"], pid)
        for j in range(4):
            srv.db.append_event(c["id"], "message.user", {"text": f"hello {j}", "client_id": f"c{i}-{j}"})
            srv.db.append_event(c["id"], "tool.use", {"id": f"t{j}", "tool": "Read", "input": {"path": str(repo / "a.py")}})
            srv.db.append_event(c["id"], "tool.result", {"id": f"t{j}", "output": "ok"})
            srv.db.append_event(c["id"], "message.assistant", {"text": f"reply {j} [secret-share rac-secret-svc{j}]"})
            srv.db.append_event(c["id"], "turn.done", {})
        chat_ids.append(c["id"])

    for i in range(4):
        aid = f"user:agent{i}"
        home = chat_ids[i]
        srv.db.residents.put_resident(aid, home_chat_id=home, provider="claude",
                                      cwd=str(repo_a), label=f"Agent {i}", character=f"look-{i}")
        rt = srv.db.residents.add_routine(agent_id=aid, title=f"Check {i}", prompt="Check status",
                                          schedule="every 1h", kind="check", next_run_at=1e12)
        run_id = srv.db.residents.claim(rt, float(1000 + i), status="reported")
        if run_id is not None:
            srv.db.residents.set_run(run_id, status="reported", ended_at=2000.0, result="All clear")

    return chat_ids


def test_concurrent_reads_and_mirror_across_threads(srv, tmp_path):
    chat_ids = _seed(srv, tmp_path)
    dev = SimpleNamespace(id="dev-1", name="panel")
    repo_a = str(tmp_path / "alpha")
    repo_b = str(tmp_path / "beta")

    def snapshot_for(step: int) -> dict:
        statuses = ("queued", "running", "blocked", "done")
        return {
            "available": True,
            "tickets": [
                {
                    "id": 100 + k,
                    "title": f"Ticket {k}",
                    "status": statuses[(step + k) % len(statuses)],
                    "stage": "verifier" if (step + k) % 3 == 0 else "worker",
                    "repo": repo_a if k % 2 == 0 else repo_b,
                    "goal": f"Fix issue {k}. Verify carefully.",
                    "done_criteria": [f"Criterion {k}"],
                }
                for k in range(8)
            ],
        }

    errors: list[BaseException] = []
    stop = threading.Event()
    rounds_per_worker = 45

    def resident_worker() -> None:
        try:
            for _ in range(rounds_per_worker):
                rows = [srv._resident_row(r) for r in srv.db.residents.residents()]
                assert len(rows) == 4
                srv._distinct_characters()
        except BaseException as exc:
            errors.append(exc)
            stop.set()

    def chat_list_worker() -> None:
        try:
            for _ in range(rounds_per_worker):
                chats = srv.db.list_chats(True, 20)
                assert len(chats) >= 12
                srv._project_marks(chats)
                srv.db.list_groups()
        except BaseException as exc:
            errors.append(exc)
            stop.set()

    def mirror_worker(offset: int) -> None:
        try:
            for step in range(rounds_per_worker):
                srv.db.divan.sync_ustabasi(snapshot_for(step + offset), "mac", srv.policy.project_for)
                srv.db.divan.project_for_repo(repo_a + "/sub")
                srv.db._file_unfiled()
                srv.db.shared_services()
        except BaseException as exc:
            errors.append(exc)
            stop.set()

    async def drive() -> None:
        pool = ThreadPoolExecutor(max_workers=8)
        loop = asyncio.get_running_loop()
        futures = [
            loop.run_in_executor(pool, resident_worker),
            loop.run_in_executor(pool, resident_worker),
            loop.run_in_executor(pool, chat_list_worker),
            loop.run_in_executor(pool, chat_list_worker),
            loop.run_in_executor(pool, mirror_worker, 0),
            loop.run_in_executor(pool, mirror_worker, 3),
        ]
        # Also invoke the real async handlers (`resident.list`, `chat.list`) while
        # reading chats directly on the event loop thread.
        handler_tasks = [
            asyncio.create_task(srv.h_resident_list(dev, {})),
            asyncio.create_task(srv.h_chat_list(dev, {"include_archived": True})),
        ]
        try:
            i = 0
            while not all(f.done() for f in futures) and not stop.is_set():
                cid = chat_ids[i % len(chat_ids)]
                assert srv.db.get_chat(cid) is not None
                assert len(srv.db.list_chats(True)) >= 12
                assert srv.db._last_turn_end(cid) > 0
                assert len(srv.db.events(cid)) > 0
                assert len(srv.db.recent_events(cid, limit=10)) > 0
                if i % 8 == 0:
                    handler_tasks.append(asyncio.create_task(srv.h_resident_list(dev, {})))
                    handler_tasks.append(asyncio.create_task(srv.h_chat_list(dev, {"include_archived": True})))
                i += 1
                await asyncio.sleep(0)
            await asyncio.gather(*futures)
            results = await asyncio.gather(*handler_tasks)
            assert all(r for r in results)
        finally:
            pool.shutdown(wait=True)

    asyncio.run(drive())
    assert not errors, f"concurrent DB operations raised: {errors!r}"


def test_nested_read_inside_locked_write_completes(srv, tmp_path):
    chat_ids = _seed(srv, tmp_path)
    done = threading.Event()
    failure: list[BaseException] = []

    def locked_work() -> None:
        try:
            db = srv.db
            cid = chat_ids[0]
            # Explicit nested reads across DB, Board and Store while holding the write lock.
            with db._lock, db._c:
                db._c.execute("UPDATE chats SET last_preview=? WHERE id=?", ("in write", cid))
                assert db.get_chat(cid)["last_preview"] == "in write"
                assert len(db.list_chats(True)) >= 12
                assert len(db.events(cid)) > 0
                assert len(db.divan.list_projects()) == 2
                assert db.divan.project_for_repo(str(tmp_path / "alpha")) is not None
                assert len(db.divan.cards()) >= 0
                assert len(db.residents.residents()) == 4
                assert len(db.residents.routines("user:agent0")) >= 1

            # Built-in write paths that perform nested reads under the lock.
            db.replace_quota("claude:default", clear=True)
            assert db.quota_generation("claude:default") == 1
            origin = {"kind": "routine", "run_id": 777}
            first = db.append_event(cid, "message.assistant", {"text": "once", "origin": origin})
            second = db.append_event(cid, "message.assistant", {"text": "twice", "origin": origin})
            assert first["seq"] == second["seq"]
            extra = db.create_chat(title="Disposable", cwd=str(tmp_path / "alpha"))
            db.delete_chat(extra["id"])
            assert db.get_chat(extra["id"]) is None

            # Standalone Board/Store handed a plain threading.Lock still complete nested reads.
            raw = sqlite3.connect(str(tmp_path / "standalone.sqlite"))
            raw.row_factory = sqlite3.Row
            try:
                divanmod.migrate(raw)
                plain_lock = threading.Lock()
                board = divanmod.Board(raw, plain_lock)
                store = residentsmod.Store(raw, plain_lock)
                proj = board.create_project("Solo", repos=[str(tmp_path / "alpha")])
                store.put_resident("user:solo", label="Solo")
                with board._lock:
                    assert board.find_project("solo")["id"] == proj["id"]
                    assert store.resident("user:solo")["label"] == "Solo"
            finally:
                raw.close()
        except BaseException as exc:
            failure.append(exc)
        finally:
            done.set()

    t = threading.Thread(target=locked_work, daemon=True)
    t.start()
    assert done.wait(timeout=10.0), "nested read inside a locked write path deadlocked"
    assert not failure, f"nested read failed: {failure!r}"
