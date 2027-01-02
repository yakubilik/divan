"""Plane's labels decide who does a work item; In Progress starts the queue."""
import asyncio
import json
import subprocess
import os
from pathlib import Path
import sqlite3
import sys

import pytest

import httpx

from divan.config import Config
from divan.plane_sync import BOT, HUMAN, PlaneSync, labels, spec_for, who
from langpack import tr_data

PID = "p1"
STATES = [{"id": s, "name": n, "group": g} for s, n, g in
          [("s-todo", "Todo", "unstarted"), ("s-prog", "In Progress", "started"),
           ("s-done", "Done", "completed"), ("s-cx", "Cancelled", "cancelled")]]
LABELS = [{"id": "l-bot", "name": "Bot"}, {"id": "l-hum", "name": "Human"}]


class FakePlane:
    def __init__(self):
        self.items = {}
        self.calls = []
        self.clock = 0
        self.notes = {}
        self.failures = []
        self.lose_comment_response = False
        self.page_size = 50
        self.comment_list = False

    def put(self, iid, state="s-todo", labels=(), **kw):
        self.clock += 1
        it = self.items.setdefault(iid, {"id": iid, "name": f"item {iid}", "description_html": "<p>do it</p>",
                                         "external_source": None, "external_id": None})
        it.update(state=state, labels=list(labels), updated_at=f"2026-11-07T00:00:{self.clock:02d}Z", **kw)

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.split("/workspaces/skola/")[1]
        self.calls.append((req.method, path, json.loads(req.content) if req.content else None))
        for failure in self.failures:
            if req.method == failure[0] and path == failure[1]:
                self.failures.remove(failure)
                return httpx.Response(failure[2])
        if path.endswith("/states/"):
            return httpx.Response(200, json={"results": STATES})
        if path.endswith("/labels/"):
            return httpx.Response(200, json={"results": LABELS})
        if req.method == "GET" and path.endswith("/issues/"):
            res = sorted(self.items.values(), key=lambda i: i["updated_at"], reverse=True)
            n = min(int(req.url.params.get("per_page", 50)), self.page_size)
            offset = int(req.url.params.get("cursor", 0))
            more = offset + n < len(res)
            return httpx.Response(200, json={"results": res[offset:offset + n],
                                            "next_page_results": more,
                                            "next_cursor": str(offset + n) if more else None})
        if req.method == "PATCH":
            iid = path.rstrip("/").split("/")[-1]
            self.put(iid, **{**{k: self.items[iid][k] for k in ("state", "labels")}, **json.loads(req.content)})
            return httpx.Response(200, json=self.items[iid])
        if path.endswith("/comments/"):
            if req.method == "GET":
                notes = self.notes.get(path, [])
                return httpx.Response(200, json=notes if self.comment_list else {"results": notes})
            self.notes.setdefault(path, []).append(json.loads(req.content))
            if self.lose_comment_response:
                self.lose_comment_response = False
                raise httpx.ReadError("Response lost", request=req)
            return httpx.Response(201, json={})
        return httpx.Response(404)


def make(tmp_path, plane, status=None, repos=("/repo/x",)):
    cfg = Config()
    cfg.plane = {"url": "http://plane", "workspace": "skola", "projects": {"x": PID}}
    filed = []

    async def add(spec):
        for n, previous in enumerate(filed, 901):
            if previous["idempotency_key"] == spec["idempotency_key"]:
                return n
        filed.append(spec)
        return 900 + len(filed)

    sync = PlaneSync(cfg, repos_for=lambda slug: list(repos), is_allowed=lambda p: True,
                     state_path=tmp_path / "s.json", key=lambda: "k", add=add,
                     status_of=lambda n: (status or {}).get(n), transport=httpx.MockTransport(plane.handler))
    return sync, filed


def comments(plane):
    return [c for c in plane.calls if c[0] == "POST" and c[1].endswith("/comments/")]


def test_who_reads_the_two_labels():
    assert who(["bot"]) == "bot" and who(["HUMAN"]) == "human" and who(["Bot", "web"]) == "bot" and who(["web"]) is None
    assert who(["Agents"], "agents", "people") == "bot" and who(["bot"], "agents", "people") is None


def test_the_label_names_come_from_config():
    assert labels({}) == (BOT, HUMAN) and labels(None) == (BOT, HUMAN)
    assert labels({"bot_label": " agents ", "human_label": "people"}) == ("agents", "people")


def test_who_reads_a_turkish_board_in_its_casings():
    tr = tr_data("test_plane_sync")
    bot, human = tr["bot_label"], tr["human_label"]
    for name in tr["bot"]:
        assert who([name], bot, human) == "bot", name
    for name in tr["human"]:
        assert who([name], bot, human) == "human", name
    for name in tr["neither"]:
        assert who([name], bot, human) is None, name


def test_the_first_pass_only_learns_where_now_is(tmp_path):
    plane = FakePlane(); plane.put("a", state="s-prog", labels=["l-bot"])
    sync, filed = make(tmp_path, plane)
    asyncio.run(sync.run_once())
    assert filed == []  # an item already in progress before the daemon looked is not filed


def test_an_ustabasi_item_moved_to_in_progress_is_filed_once(tmp_path):
    plane = FakePlane(); plane.put("a", labels=["l-bot"])
    sync, filed = make(tmp_path, plane)
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert len(filed) == 1 and filed[0]["repo"] == "/repo/x" and filed[0]["card"]["goal"] == "do it"
    assert plane.items["a"]["external_id"] == "901" and plane.items["a"]["external_source"] == "ustabasi"
    assert any("#901" in json.dumps(c[2], ensure_ascii=False) for c in comments(plane))
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog", labels=["l-bot"], name="renamed")
    asyncio.run(sync.run_once())
    assert len(filed) == 1


def test_a_person_item_is_left_alone(tmp_path):
    plane = FakePlane(); plane.put("a", labels=["l-hum"])
    sync, filed = make(tmp_path, plane)
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog", labels=["l-hum"])
    asyncio.run(sync.run_once())
    assert filed == [] and plane.items["a"]["state"] == "s-prog" and comments(plane) == []


def test_an_item_nobody_owns_goes_back_to_todo_and_says_why(tmp_path):
    plane = FakePlane(); plane.put("a")
    sync, filed = make(tmp_path, plane)
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog")
    asyncio.run(sync.run_once())
    assert filed == [] and plane.items["a"]["state"] == "s-todo" and len(comments(plane)) == 1


def test_an_item_already_numbered_is_not_filed_again(tmp_path):
    plane = FakePlane(); plane.put("a", labels=["l-bot"], external_source="ustabasi", external_id="12")
    sync, filed = make(tmp_path, plane)
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert filed == []


def test_what_the_queue_finishes_moves_to_done(tmp_path):
    plane = FakePlane(); plane.put("a", labels=["l-bot"])
    status = {}
    sync, filed = make(tmp_path, plane, status=status)
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    status[901] = "blocked"
    asyncio.run(sync.run_once()); asyncio.run(sync.run_once())
    assert sum("is blocked" in json.dumps(c[2], ensure_ascii=False) for c in comments(plane)) == 1
    status[901] = "done"
    asyncio.run(sync.run_once())
    assert plane.items["a"]["state"] == "s-done"
    assert "a" not in sync.state["filed"]


def test_spec_reads_the_description_as_the_goal():
    s = spec_for({"name": "T", "description_html": "<p>one &amp; two</p><ul><li><p>three</p></li></ul>"}, "/r")
    assert s["card"]["goal"] == "one & two\nthree" and s["card"]["done_criteria"] == ["T"]


def restart(sync):
    return PlaneSync(sync.cfg, sync.repos_for, sync.is_allowed, sync.state_path,
                     key=sync._key, add=sync._add, status_of=sync._status_of,
                     transport=sync._transport)


def start_item(tmp_path, status=None):
    plane = FakePlane()
    sync, filed = make(tmp_path, plane, status=status)
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog", labels=["l-bot"])
    return plane, sync, filed


def test_metadata_failure_keeps_the_batch_across_restart(tmp_path):
    plane, sync, filed = start_item(tmp_path)
    plane.failures.append(("GET", "projects/p1/labels/", 500))
    asyncio.run(sync.run_once())
    saved = json.loads(sync.state_path.read_text())
    assert saved["seen"][PID] == "" and saved["pending"][PID]["items"][0]["id"] == "a"
    sync = restart(sync)
    asyncio.run(sync.run_once())
    assert len(filed) == 1 and sync.state["seen"][PID] != ""


def test_partial_batch_retries_without_refiling_or_repeating_comments(tmp_path):
    plane, sync, filed = start_item(tmp_path)
    plane.put("b", state="s-prog", labels=["l-bot"])
    add = sync._add
    failed = False

    async def flaky_add(spec):
        nonlocal failed
        number = await add(spec)
        if spec["title"] == "item a" and not failed:
            failed = True
            raise OSError("Queue reply lost")
        return number

    sync._add = flaky_add
    asyncio.run(sync.run_once())
    assert sync.state["seen"][PID] == "" and len(filed) == 2
    sync = restart(sync)
    asyncio.run(sync.run_once())
    asyncio.run(sync.run_once())
    assert len(filed) == 2 and not sync.state["pending"]
    assert sum("Queued as" in str(c[2]) for c in comments(plane)) == 2


@pytest.mark.parametrize("code", [403, 429, 500])
@pytest.mark.parametrize("method,suffix", [("PATCH", ""), ("POST", "comments/")])
def test_rejected_link_delivery_keeps_ticket_across_restart(tmp_path, code, method, suffix):
    plane, sync, filed = start_item(tmp_path)
    plane.failures.append((method, "projects/p1/issues/a/" + suffix, code))
    asyncio.run(sync.run_once())
    saved = json.loads(sync.state_path.read_text())
    assert saved["filed"]["a"]["said"] is None
    sync = restart(sync)
    asyncio.run(sync.run_once())
    assert len(filed) == 1 and sync.state["filed"]["a"]["said"] == "queued"
    assert plane.items["a"]["external_id"] == "901"
    assert len(plane.notes["projects/p1/issues/a/comments/"]) == 1


@pytest.mark.parametrize("status", ["done", "cancelled", "blocked", "failed"])
@pytest.mark.parametrize("code", [403, 429, 500])
def test_rejected_completion_comment_stays_pending(tmp_path, status, code):
    statuses = {}
    plane, sync, filed = start_item(tmp_path, statuses)
    asyncio.run(sync.run_once())
    statuses[901] = status
    plane.failures.append(("POST", "projects/p1/issues/a/comments/", code))
    asyncio.run(sync.run_once())
    assert json.loads(sync.state_path.read_text())["filed"]["a"]["said"] == "queued"
    sync = restart(sync)
    asyncio.run(sync.run_once())
    if status in ("done", "cancelled"):
        assert "a" not in sync.state["filed"]
        assert plane.items["a"]["state"] == ("s-done" if status == "done" else "s-cx")
    else:
        assert sync.state["filed"]["a"]["said"] == status
    assert len(filed) == 1 and len(plane.notes["projects/p1/issues/a/comments/"]) == 2


def test_completion_patch_failure_does_not_block_another_ticket(tmp_path):
    statuses = {}
    plane, sync, filed = start_item(tmp_path, statuses)
    plane.put("b", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    statuses.update({901: "done", 902: "done"})
    plane.failures.append(("PATCH", "projects/p1/issues/b/", 500))
    asyncio.run(sync.run_once())
    assert set(sync.state["filed"]) == {"b"}
    sync = restart(sync)
    asyncio.run(sync.run_once())
    assert not sync.state["filed"] and len(filed) == 2


@pytest.mark.parametrize("completion", [False, True])
@pytest.mark.parametrize("comment_list", [False, True])
def test_lost_comment_response_is_read_back_on_retry(tmp_path, completion, comment_list):
    statuses = {}
    plane, sync, filed = start_item(tmp_path, statuses)
    plane.comment_list = comment_list
    if completion:
        asyncio.run(sync.run_once())
        statuses[901] = "done"
    plane.lose_comment_response = True
    asyncio.run(sync.run_once())
    assert "a" in sync.state["filed"]
    sync = restart(sync)
    asyncio.run(sync.run_once())
    assert len(filed) == 1 and len(comments(plane)) == (2 if completion else 1)
    if completion:
        assert "a" not in sync.state["filed"]
    else:
        assert sync.state["filed"]["a"]["said"] == "queued"


def test_return_comment_retries_after_the_item_has_moved_to_todo(tmp_path):
    plane, sync, filed = start_item(tmp_path)
    plane.put("a", state="s-prog")
    plane.failures.append(("POST", "projects/p1/issues/a/comments/", 500))
    asyncio.run(sync.run_once())
    assert plane.items["a"]["state"] == "s-todo"
    sync = restart(sync)
    asyncio.run(sync.run_once())
    assert not sync.state["pending"] and not filed
    assert len(plane.notes["projects/p1/issues/a/comments/"]) == 1


@pytest.mark.parametrize("code", [404, 410])
@pytest.mark.parametrize("method,suffix", [("PATCH", ""), ("GET", "comments/"), ("POST", "comments/")])
def test_deleted_item_does_not_block_current_or_later_intake(tmp_path, code, method, suffix):
    plane, sync, filed = start_item(tmp_path)
    plane.put("deleted", state="s-prog")
    path = "projects/p1/issues/deleted/" + suffix
    plane.failures.extend([(method, path, code)] * 4)
    result = asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item a"]
    assert result["returned"] == 0 and not sync.state["pending"]
    del plane.items["deleted"]
    sync = restart(sync)
    plane.put("later", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item a", "item later"]
    assert sum(m == method and p == path for m, p, _ in plane.calls) == 1


@pytest.mark.parametrize("code", [401, 403, 429, 500])
@pytest.mark.parametrize("method,suffix", [("PATCH", ""), ("POST", "comments/")])
def test_http_retry_survives_restart_without_blocking_new_intake(tmp_path, code, method, suffix):
    plane, sync, filed = start_item(tmp_path)
    plane.put("retry", state="s-prog")
    path = "projects/p1/issues/retry/" + suffix
    plane.failures.extend([(method, path, code)] * 2)
    asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item a"]
    sync = restart(sync)
    plane.put("later", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item a", "item later"]
    saved = json.loads(sync.state_path.read_text())
    assert [i["id"] for i in saved["pending"][PID]["items"]] == ["retry"]
    assert saved["seen"][PID] == ""
    sync = restart(sync)
    asyncio.run(sync.run_once())
    asyncio.run(sync.run_once())
    assert not sync.state["pending"] and len(filed) == 2
    assert len(plane.notes["projects/p1/issues/retry/comments/"]) == 1
    assert sum(m == "PATCH" and p == "projects/p1/issues/retry/"
               for m, p, _ in plane.calls) == (3 if method == "PATCH" else 1)


def test_http_retry_cannot_undo_a_new_owner_assignment(tmp_path):
    plane, sync, filed = start_item(tmp_path)
    plane.put("claimed", state="s-prog")
    plane.failures.append(("PATCH", "projects/p1/issues/claimed/", 503))
    asyncio.run(sync.run_once())
    plane.put("claimed", state="s-prog", labels=["l-hum"])
    asyncio.run(restart(sync).run_once())
    assert plane.items["claimed"]["state"] == "s-prog"
    assert not plane.notes.get("projects/p1/issues/claimed/comments/")


def test_return_comment_with_lost_response_is_not_posted_again_after_restart(tmp_path):
    plane, sync, filed = start_item(tmp_path)
    plane.put("retry", state="s-prog")
    plane.lose_comment_response = True
    asyncio.run(sync.run_once())
    assert len(filed) == 1
    assert sync.state["pending"][PID]["items"][0]["returned"]
    sync = restart(sync)
    plane.put("later", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert not sync.state["pending"] and len(filed) == 2
    assert len(plane.notes["projects/p1/issues/retry/comments/"]) == 1


def test_checkpoint_write_failure_restores_memory_before_retry(tmp_path, monkeypatch):
    plane, sync, filed = start_item(tmp_path)
    original = type(sync.state_path).replace
    failed = False

    def fail_once(path, target):
        nonlocal failed
        if not failed:
            failed = True
            raise OSError("Checkpoint unavailable")
        return original(path, target)

    monkeypatch.setattr(type(sync.state_path), "replace", fail_once)
    asyncio.run(sync.run_once())
    assert sync.state["seen"][PID] == "" and not sync.state["pending"]
    asyncio.run(sync.run_once())
    assert len(filed) == 1


def test_unreadable_checkpoint_is_not_replaced_with_a_new_baseline(tmp_path):
    (tmp_path / "s.json").write_text("incomplete")
    sync, _ = make(tmp_path, FakePlane())
    with pytest.raises(ValueError):
        asyncio.run(sync.run_once())
    assert sync.state_path.read_text() == "incomplete"


def test_failed_download_retries_all_pages_before_checkpointing(tmp_path):
    plane, sync, filed = start_item(tmp_path)
    plane.page_size = 1
    for n in range(21):
        plane.put(f"item-{n}", state="s-prog", labels=["l-bot"])
    failed = False

    def handler(req):
        nonlocal failed
        if req.url.params.get("cursor") == "10" and not failed:
            failed = True
            return httpx.Response(500)
        return plane.handler(req)

    sync._transport = httpx.MockTransport(handler)
    asyncio.run(sync.run_once())
    assert sync.state["seen"][PID] == "" and not filed
    sync = restart(sync)
    asyncio.run(sync.run_once())
    assert len(filed) == 22 and not sync.state["pending"]


@pytest.fixture
def queue_adapter(tmp_path, monkeypatch):
    from divan import ustabasi

    state = tmp_path / "queue-state"
    config = tmp_path / "queue-config.json"
    # the folder the tickets are filed for: the queue files a ticket only for a git repository
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    config.write_text(json.dumps({"artifact_language": "en", "nudge": False}))
    bindir = tmp_path / "queue-bin"
    bindir.mkdir()
    (bindir / "python3").symlink_to(sys.executable)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("USTABASI_STATE_DIR", str(state))
    monkeypatch.setenv("USTABASI_CONFIG", str(config))
    monkeypatch.delenv("DIVAN_CHAT_ID", raising=False)
    monkeypatch.setattr(ustabasi, "CLI", Path(__file__).resolve().parents[2] / "ustabasi/bin/ustabasi")
    monkeypatch.setattr(ustabasi, "DB_PATH", state / "ustabasi.db")
    return ustabasi


def start_with_adapter(tmp_path, plane):
    cfg = Config()
    cfg.plane = {"url": "http://plane", "workspace": "skola", "projects": {"x": PID}}
    sync = PlaneSync(cfg, repos_for=lambda slug: [str(tmp_path)], is_allowed=lambda p: True,
                     state_path=tmp_path / "s.json", key=lambda: "dummy-key",
                     transport=httpx.MockTransport(plane.handler))
    asyncio.run(sync.run_once())
    plane.put("a", state="s-prog", labels=["l-bot"])
    return sync


def test_failed_checkpoint_after_queue_acceptance_reuses_the_ticket(tmp_path, monkeypatch, queue_adapter):
    plane = FakePlane()
    sync = start_with_adapter(tmp_path, plane)
    original = type(sync.state_path).replace
    failed = False

    def fail_once(path, target):
        nonlocal failed
        if not failed and json.loads(path.read_text())["filed"]:
            failed = True
            raise OSError("Checkpoint unavailable")
        return original(path, target)

    monkeypatch.setattr(type(sync.state_path), "replace", fail_once)
    asyncio.run(sync.run_once())
    assert failed and not sync.state["filed"] and sync.state["seen"][PID] == ""
    with sqlite3.connect(queue_adapter.DB_PATH) as conn:
        first = conn.execute("SELECT id, idempotency_key FROM tickets").fetchall()
    assert len(first) == 1 and first[0][1] == "plane:p1:a"
    sync = restart(sync)
    asyncio.run(sync.run_once())
    asyncio.run(sync.run_once())
    with sqlite3.connect(queue_adapter.DB_PATH) as conn:
        assert conn.execute("SELECT id, idempotency_key FROM tickets").fetchall() == first
    assert sync.state["filed"]["a"]["ticket"] == first[0][0]
    assert sync.state["filed"]["a"]["said"] == "queued" and not sync.state["pending"]
    assert plane.items["a"]["external_id"] == str(first[0][0])
    assert len(comments(plane)) == 1


def test_legacy_cli_refuses_keyed_filing_but_keeps_unkeyed_calls_compatible(tmp_path, monkeypatch, queue_adapter):
    bundled = queue_adapter.CLI
    accepted = tmp_path / "legacy-accepted.json"
    legacy = tmp_path / "legacy-cli"
    # The legacy parser accepts only its original options. Recording happens
    # after parsing so rejection proves that no add operation was dispatched.
    legacy.write_text(f"#!{sys.executable}\n" + '''
import argparse
import json
import subprocess
from pathlib import Path
import sys
p = argparse.ArgumentParser()
s = p.add_subparsers(dest="command", required=True).add_parser("add")
s.add_argument("--json")
p.parse_args()
Path(__file__).with_name("legacy-accepted.json").write_text(sys.stdin.read())
print("#77 queued: dummy ticket")
''')
    legacy.chmod(0o755)
    monkeypatch.setattr(queue_adapter, "CLI", legacy)
    plane = FakePlane()
    sync = start_with_adapter(tmp_path, plane)
    for _ in range(2):
        asyncio.run(sync.run_once())
        saved = json.loads(sync.state_path.read_text())
        assert saved["seen"][PID] == "" and not saved["filed"]
        assert saved["pending"][PID]["items"][0]["id"] == "a"
        assert not accepted.exists() and not queue_adapter.DB_PATH.exists()
        sync = restart(sync)
    plain = spec_for(plane.items["a"], str(tmp_path))
    assert asyncio.run(queue_adapter.add(plain)) == 77
    assert json.loads(accepted.read_text()) == plain
    monkeypatch.setattr(queue_adapter, "CLI", bundled)
    asyncio.run(sync.run_once())
    assert not sync.state["pending"] and sync.state["filed"]["a"]["said"] == "queued"
    with sqlite3.connect(queue_adapter.DB_PATH) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 1


@pytest.mark.parametrize("key", [None, "", "  "])
def test_cli_required_idempotency_refuses_missing_key_before_filing(queue_adapter, key):
    with pytest.raises(ValueError, match="nonempty idempotency_key"):
        asyncio.run(queue_adapter._cli("add", "--json", "-", "--require-idempotency",
                                      stdin=json.dumps({"idempotency_key": key})))
    assert not queue_adapter.DB_PATH.exists()


def test_legacy_checkpoint_repairs_the_link_and_delivers_completion(tmp_path):
    plane, sync, filed = start_item(tmp_path, {901: "done"})
    sync.state_path.write_text(json.dumps({"seen": {PID: plane.items["a"]["updated_at"]},
                                          "filed": {"a": {"project": PID, "ticket": 901, "said": "queued"}}}))
    asyncio.run(sync.run_once())
    assert not filed and not sync.state["filed"]
    assert plane.items["a"]["external_id"] == "901" and plane.items["a"]["state"] == "s-done"
    assert len(plane.notes["projects/p1/issues/a/comments/"]) == 2


def test_rejected_queue_item_allows_current_and_later_items_and_can_be_edited(tmp_path):
    plane, sync, filed = start_item(tmp_path)
    plane.put("bad", state="s-prog", labels=["l-bot"])
    add = sync._add

    async def reject_one(spec):
        if spec["title"] == "item bad":
            raise ValueError("Invalid ticket")
        return await add(spec)

    sync._add = reject_one
    asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item a"]
    sync = restart(sync)
    plane.put("later", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item a", "item later"]
    plane.put("bad", state="s-prog", labels=["l-bot"], name="Corrected ticket")
    asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item a", "item later", "Corrected ticket"]
    assert PID not in sync.state["pending"]


def test_the_queues_lines_follow_the_daemons_language(tmp_path, monkeypatch):
    sync, _ = make(tmp_path, FakePlane())
    assert sync._said("queued", n=7) == "Queued as ticket #7."
    pack = tmp_path / "lang" / "xx" / "daemon"
    pack.mkdir(parents=True)
    (pack / "plane.json").write_text(json.dumps({"queued": "Q {n}", "done": "D {missing}"}))
    monkeypatch.setenv("DIVAN_LANG_DIR", str(tmp_path / "lang"))
    sync.cfg.language = "xx"
    assert sync._said("queued", n=7) == "Q 7"
    # A line the pack lacks, or words it wrongly, stays English.
    assert sync._said("done", n=7) == "Ticket #7 is done."
    assert sync._said("cancelled", n=7) == "Ticket #7 was cancelled."


def test_state_changes_are_picked_up_without_restart(tmp_path, monkeypatch):
    plane = FakePlane()
    live_states = [{"id": "s-todo", "name": "Todo", "group": "unstarted"},
                   {"id": "s-prog", "name": "In Progress", "group": "started"}]
    monkeypatch.setattr(sys.modules[__name__], "STATES", live_states)
    statuses = {}
    plane.put("first", labels=["l-bot"])
    sync, filed = make(tmp_path, plane, status=statuses)
    asyncio.run(sync.run_once())
    # Seed state cache with the original state set.
    plane.put("first", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert len(filed) == 1
    # Replace In Progress with a recreated state id without restarting PlaneSync.
    live_states[:] = [{"id": "s-todo", "name": "Todo", "group": "unstarted"},
                      {"id": "s-prog-2", "name": "In Progress", "group": "started"}]
    plane.put("second", state="s-prog-2", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert [s["title"] for s in filed] == ["item first", "item second"]
    # Ticket finishes while Done state is missing, then Done is created in Plane.
    statuses[901] = "done"
    asyncio.run(sync.run_once())
    assert "first" in sync.state["filed"]
    live_states.append({"id": "s-done-new", "name": "Done", "group": "completed"})
    asyncio.run(sync.run_once())
    assert "first" not in sync.state["filed"]
    assert plane.items["first"]["state"] == "s-done-new"


@pytest.mark.parametrize("code", [404, 410])
def test_deleted_rejected_queue_item_leaves_pending(tmp_path, code):
    plane = FakePlane()
    plane.put("bad", labels=["l-bot"])
    sync, filed = make(tmp_path, plane)
    asyncio.run(sync.run_once())

    async def reject_all(spec):
        raise ValueError("Invalid ticket")

    sync._add = reject_all
    plane.put("bad", state="s-prog", labels=["l-bot"])
    asyncio.run(sync.run_once())
    assert [i["id"] for i in sync.state["pending"][PID]["items"]] == ["bad"]
    assert sync.state["pending"][PID]["items"][0]["queue_retry"] is True
    del plane.items["bad"]
    plane.failures.append(("GET", "projects/p1/issues/bad/comments/", code))
    asyncio.run(sync.run_once())
    assert PID not in sync.state["pending"]
    assert sync.state["seen"][PID] != ""
    assert not filed
