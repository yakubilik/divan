#!/usr/bin/env python3
"""Settings a chat changes must reach the next turn. No model turns, no network.

    python scripts/test_session.py

Two things used to go wrong, and both looked the same from the phone: the chat
said the new setting was saved and then kept behaving like the old one.

  1. `chat.update` only rebuilt the provider for a hand-written list of fields,
     and `account_id` was not on it — so switching account changed nothing.
  2. `reconfigure()` returned early while a turn was running and left no trace,
     so a change made while the model was answering was lost for good.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.config import Config                       # noqa: E402
from divan.db import DB                               # noqa: E402
from divan.providers.base import ProviderConfig, TurnResult  # noqa: E402
from divan.providers.claude import ClaudeProvider     # noqa: E402
from divan.server import Server                        # noqa: E402
from divan.session import (PROVIDER_FIELDS, RECAP_MSG_CHARS, RECAP_TOTAL_CHARS,  # noqa: E402
                           ChatSession)

failures: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


class FakeProvider:
    """Stands in for a connected CLI. Records the config it was built with."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.closed = False
        self.gate: asyncio.Event | None = None
        self.prompts: list[str] = []

    async def steer(self, prompt, attachments=None):
        # Nothing is ever in flight here to steer into, so a message always
        # waits for a turn of its own.
        return False

    async def run(self, prompt, attachments=None):
        if self.gate is not None:
            await self.gate.wait()
        self.prompts.append(prompt)
        return TurnResult(session_id="sess-1", cost_usd=None, usage=None,
                          duration_ms=1, num_turns=1)

    def has_pending(self):
        # A real provider answers this from its reader queue; this one is never
        # spoken to unasked.
        return False

    async def interrupt(self):
        pass

    async def close(self):
        self.closed = True


def make_session(db, chat):
    built: list[FakeProvider] = []

    async def broadcast(_ev):
        pass

    async def notify(_kind, _chat):
        pass

    s = ChatSession(chat, db, Config(), broadcast, notify)

    def fake_make_provider(c):
        # Same read of the row the real one does, so a stale rebuild shows up.
        p = FakeProvider(type("C", (), {
            "perm_mode": c["perm_mode"], "model": c["model"],
            "account_id": c.get("account_id"),
        })())
        built.append(p)
        return p

    s._make_provider = fake_make_provider
    return s, built


async def turn(s, text="hi"):
    await s.send(text, None)
    await s.running


async def scenario_idle(db):
    print("\nchanging a setting between turns")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    s, built = make_session(db, chat)
    # What the agent touched during a turn is what the chat is filed under at
    # the end of it; the folder it was opened in claimed nothing.
    ledger = db.divan.create_project("Ledger", repos=["/srv/ledger"])
    db.append_event(chat["id"], "tool.use", {"tool": "Read", "input": {"file_path": "/srv/ledger/a.py"}})
    await turn(s)
    check(len(built) == 1 and built[0].cfg.perm_mode == "ask", "first turn uses the saved mode")
    check(db.get_chat(chat["id"])["project"] == "Ledger", "the end of a turn files the chat under its product",
          f"{db.get_chat(chat['id'])['project']!r}")

    db.update_chat(chat["id"], perm_mode="bypass")
    await s.reconfigure()
    check(built[0].closed, "the old provider is closed")
    await turn(s)
    check(len(built) == 2 and built[1].cfg.perm_mode == "bypass",
          "the next turn runs with the new mode",
          f"built={len(built)} mode={built[-1].cfg.perm_mode}")


async def scenario_mid_turn(db):
    print("\nchanging a setting while the model is answering")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    s, built = make_session(db, chat)

    gate = asyncio.Event()
    orig = s._make_provider

    def gated(c):
        p = orig(c)
        p.gate = gate
        return p

    s._make_provider = gated
    await s.send("long one", None)
    check(s.is_busy(), "the turn is in flight")

    db.update_chat(chat["id"], perm_mode="bypass", account_id="acct-2")
    await s.reconfigure()
    check(s.is_busy(), "the running turn is not torn down under it")
    check(s.dirty, "the change is remembered instead of dropped")

    gate.set()
    await s.running
    s._make_provider = orig
    await turn(s)
    check(len(built) == 2, "the next turn builds a fresh provider", f"built={len(built)}")
    check(built[-1].cfg.perm_mode == "bypass" and built[-1].cfg.account_id == "acct-2",
          "and it carries the setting changed mid-turn",
          f"mode={built[-1].cfg.perm_mode} account={built[-1].cfg.account_id}")
    check(not s.dirty, "the flag is cleared once applied")


async def scenario_switch_ownership(db):
    print("\na turn finishing after a switch keeps its original session owner")
    for destination in ("claude", "codex"):
        chat = db.create_chat(provider="claude", account_id="claude-one", cwd="/tmp")
        s, built = make_session(db, chat)
        gate = asyncio.Event()
        original = s._make_provider

        def gated(c):
            p = original(c)
            p.gate = gate
            return p

        s._make_provider = gated
        await s.send("long turn", None)
        db.update_chat(chat["id"], provider=destination, account_id=destination + "-two",
                       provider_session_id="destination-transcript")
        await s.reconfigure()
        gate.set()
        await s.running
        updated = db.get_chat(chat["id"])
        check(updated["provider_session_id"] == "destination-transcript",
              f"switch to {destination} does not inherit the old turn's session")
        check(json.loads(updated["session_ids"])["claude:claude-one"] == "sess-1",
              "the completed transcript stays resumable by its original account")
        await s.close()


async def scenario_queue(db):
    """A message typed while the model is answering.

    The phone used to be told "busy", and the composer swapped its send button
    for a stop button — so the only way to add a thought to a running turn was
    to kill the turn. Nothing about that is necessary: the message can simply
    wait its turn, which is what a person means when they keep typing.
    """
    print("\nsomething typed while the model is answering waits its turn")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    s, built = make_session(db, chat)
    seen: list[dict] = []

    async def record(ev):
        seen.append(ev)

    s.broadcast = record
    dones = []
    s.notify = lambda kind, c: _noop(dones.append(kind))

    gate = asyncio.Event()
    orig = s._make_provider
    s._make_provider = lambda c: _gated(orig(c), gate)

    queued = await s.send("first", None)
    check(not queued and s.is_busy(), "the first message starts a turn")
    check(await s.send("second", None), "one sent mid-turn is queued, not refused")
    await s.send("third", None, phone=True)
    check(len(s.queued) == 2, "both wait in line", f"queued={len(s.queued)}")
    check(sum(e["event"] == "message.user" for e in seen) == 3,
          "and all three show up on the phone right away")

    s._asked_at -= 120  # an answer slow enough to be pushed
    gate.set()
    await s.running
    check(built[0].prompts == ["first", "second", "third"],
          "the queue drains in order, on one provider", f"{[p.prompts for p in built]}")
    check(sum(e["event"] == "turn.done" for e in seen) == 3, "each one is a turn of its own")
    check(dones == ["done"], "and only the last one says the chat is done",
          f"notifies={dones}")
    check(not s.queued and db.get_chat(chat["id"])["status"] == "idle",
          "the chat lands idle once the line is empty")


async def scenario_queue_interrupt(db):
    print("\nstopping a turn drops what was waiting behind it")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    s, built = make_session(db, chat)
    gate = asyncio.Event()
    orig = s._make_provider
    s._make_provider = lambda c: _gated(orig(c), gate)

    await s.send("first", None)
    await asyncio.sleep(0)  # The first provider call is already in flight when Stop arrives.
    await s.send("second", None)
    check(len(s.queued) == 1, "the second one is waiting")
    await s.interrupt()
    check(not s.queued, "stopping clears the line")
    gate.set()
    await s.running
    check(built[0].prompts == ["first"],
          "what was waiting never reaches the agent", f"{built[0].prompts}")
    check(db.get_chat(chat["id"])["status"] == "idle", "and the chat is idle")


def _gated(p, gate):
    p.gate = gate
    return p


async def scenario_done_push(db):
    print("\na finished turn is pushed once per message, and only when it was slow")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    s, _ = make_session(db, chat)
    dones = []
    s.notify = lambda kind, c: _noop(dones.append(kind))
    await s.send("from an agent", None)
    await s.running
    check(s._asked_at is None, "a message no phone sent owes no push")
    await s.send("quick one", None, phone=True)
    await s.running
    check(dones == [], "an answer within the minute is not pushed", f"notifies={dones}")
    s._asked_at -= 120
    await s._finish()
    check(dones == ["done"], "the first turn to end past the minute is", f"notifies={dones}")
    await s._finish()
    check(dones == ["done"], "and the turns the agent starts after it are not", f"notifies={dones}")
    again, _ = make_session(db, db.get_chat(chat["id"]))
    check(again._asked_at is None, "a session built anew owes nothing for an answered chat")
    await s.emit("message.user", {"text": "long one", "attachments": [], "phone": True}, True)
    again, _ = make_session(db, db.get_chat(chat["id"]))
    check(again._asked_at is not None, "but still owes a push across a restart mid-turn")


async def _noop(_=None):
    return None


async def scenario_perm_modes():
    """What each permission mode actually interrupts.

    "bypass" is chosen by somebody who does not want to be asked, and it used
    to ask about a `tail` of the daemon's own log. It no longer does: the log
    is off the list, and bypass asks about nothing that is not on it. What is
    on it — the destructive commands — asks in every mode, bypass included.
    """
    print("\npermission modes decide who is interrupted")
    LOG_TAIL = "tail -n 40 ~/.divan/logs/daemon.log"   # on nobody's list
    ORDINARY = "ls -la /tmp"                                    # on nobody's list
    NASTY = "sudo rm -rf /var/tmp"                              # on every list

    async def run(mode: str, cmd: str) -> tuple[bool, bool, str | None]:
        """(was asked, hook installed, decision) for one command in one mode."""
        asked = False

        async def approval(tool, tool_input, reason):
            nonlocal asked
            asked = True
            return "allow"

        async def emit(*a, **kw):
            pass

        cfg = ProviderConfig(model="opus", effort=None, perm_mode=mode,
                             cwd=str(Path.home()), session_id=None)
        prov = ClaudeProvider(cfg, emit, approval)
        out = await prov._pre_tool_hook({"tool_name": "Bash", "tool_input": {"command": cmd}}, None, None)
        installed = bool(getattr(prov._options(), "hooks", None))
        decision = ((out.get("hookSpecificOutput") or {}).get("permissionDecision")) if out else None
        return asked, installed, decision

    asked, installed, decision = await run("bypass", LOG_TAIL)
    check(not asked, "bypass does not ask about reading the daemon's log")
    check(installed, "bypass installs the pre-tool hook too")
    check(decision is None, "bypass leaves the decision to the tool", f"decision={decision}")
    asked, _, _ = await run("bypass", NASTY)
    check(asked, "bypass still asks about sudo rm -rf")

    asked, installed, _ = await run("ask", ORDINARY)
    check(asked, "ask asks about an ordinary command")
    check(installed, "ask installs the pre-tool hook")

    asked, _, _ = await run("accept-edits", ORDINARY)
    check(not asked, "accept-edits lets an ordinary command through")
    asked, _, decision = await run("accept-edits", NASTY)
    check(asked, "accept-edits still asks about sudo rm -rf")
    check(decision == "allow", "an approved command comes back allowed", f"decision={decision}")


def scenario_default_mode():
    """What a chat opens in when nobody picks: bypass, for every tool.

    Both clients read `default_perm_mode` before any word they remembered, and
    `chat.create` without a mode falls back to the same field — so one
    declaration decides, and it is the same for Claude and Codex.
    """
    print("\na new chat opens in bypass unless somebody picks otherwise")
    from divan.providers.codex import CodexProvider
    for prov in (ClaudeProvider, CodexProvider):
        cat = prov.catalog()
        check(cat.get("default_perm_mode") == "bypass", f"{prov.name} declares bypass as the default")
        check("bypass" in cat["perm_modes"], f"{prov.name} offers the mode it declares")
    src = inspect.getsource(Server.h_chat_create)
    check('cat.get("default_perm_mode")' in src, "chat.create falls back to the declared default")


def scenario_coverage():
    print("\nevery setting the provider reads can be changed")
    src = inspect.getsource(ChatSession._make_provider)
    # resolve_account/agent_prompt take the whole row; they key off account_id
    # and agent_id, which the same source names outright.
    read = set(re.findall(r'chat(?:\.get)?[\[\(]"([a-z_]+)"', src))
    missing = read - PROVIDER_FIELDS
    check(not missing, "PROVIDER_FIELDS covers what _make_provider reads",
          f"missing: {sorted(missing)}")
    stale = PROVIDER_FIELDS - read
    check(not stale, "PROVIDER_FIELDS has nothing _make_provider ignores",
          f"unused: {sorted(stale)}")
    check("account_id" in PROVIDER_FIELDS, "switching account rebuilds the provider")


async def scenario_update_routing(db):
    """The real `chat.update` path, not just the constant it should consult.

    Driven through the unbound handler with a stub host, so the routing runs
    without standing up a whole server. This is the check that would have caught
    `account_id` missing from the rebuild list: the phone sends that field on its
    own when you switch account, so a list that omits it rebuilds nothing.
    """
    print("\nchat.update rebuilds the session for a settings change")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    s, _built = make_session(db, chat)
    calls: list[int] = []
    s.reconfigure = lambda: (calls.append(1), asyncio.sleep(0))[1]

    class Host:
        pass

    host = Host()
    host.db = db
    host.sessions = type("S", (), {"peek": staticmethod(lambda _cid: s)})()
    host._account = lambda account_id, provider: type("Account", (), {"id": account_id})()
    host.broadcast = lambda _ev: asyncio.sleep(0)
    host.policy = type("P", (), {"is_allowed_cwd": staticmethod(lambda _p: True),
                                 "cwd_error": staticmethod(lambda _p: None),
                                 # a rename asks which project it is in
                                 "project_for": staticmethod(lambda _p: None)})()

    for field, value in (("account_id", "acct-2"), ("perm_mode", "bypass"),
                         ("max_turns", 5), ("max_budget_usd", 2.5)):
        calls.clear()
        await Server.h_chat_update(host, None, {"chat_id": chat["id"], field: value})
        check(len(calls) == 1, f"{field} triggers a rebuild", f"reconfigure called {len(calls)}x")

    calls.clear()
    await Server.h_chat_update(host, None, {"chat_id": chat["id"], "title": "renamed"})
    check(not calls, "a rename does not tear the session down")


async def scenario_dropped_session(db):
    """A chat whose CLI session was dropped gets its own history back.

    Switching account clears the resume id — it belongs to the account that is
    gone. The chat on the phone still shows everything that came before, so the
    next turn opens a session that knows none of it while the user is looking at
    all of it. A "carry on" then has nothing to carry on from, and the model
    fills the gap from the tool's transcript folder, which is keyed by working
    folder rather than by chat: the newest session sitting in there belongs to
    whichever other chat was last opened on that folder. That is the whole bug —
    one chat answered as though it were another.
    """
    print("\na session opened without a resume id is told what it missed")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    cid = chat["id"]

    s, built = make_session(db, chat)
    await turn(s, "first question")
    check("[Divan]" not in built[0].prompts[0],
          "a brand new chat gets no recap")
    check(db.get_chat(cid)["provider_session_id"] == "sess-1",
          "the turn records the resume id")

    # A second turn resumes, so there is nothing to catch up on.
    s2, built2 = make_session(db, db.get_chat(cid))
    await turn(s2, "second question")
    check("[Divan]" not in built2[0].prompts[0],
          "a resumed session is not handed the history it already has")

    # Now the account changes: the resume id goes, the chat history stays.
    db.update_chat(cid, account_id="acct-2", provider_session_id=None)
    s3, built3 = make_session(db, db.get_chat(cid))
    await turn(s3, "Carry on")
    sent = built3[0].prompts[0]
    check("[Divan]" in sent, "a dropped session is handed the chat's history")
    check("first question" in sent and "second question" in sent,
          "the history is this chat's own, both turns of it")
    check(sent.count("Carry on") == 1, "the new message is not quoted back as history")
    check(sent.endswith("Carry on"), "and it still ends with what the user actually typed")

    # The catch-up is a one-off: the turn that follows resumes normally.
    await turn(s3, "and now?")
    check("[Divan]" not in built3[0].prompts[1],
          "the next turn on the same session gets no second recap")


def recap_lines(recap: str | None) -> list[str]:
    """The transcript lines of a recap, oldest first."""
    return [ln for ln in (recap or "").splitlines() if ln.startswith(("User: ", "You: "))]


async def scenario_recap_reaches_back(db):
    """A recap is built from the chat's own last messages, however far back.

    `seq` is one counter shared by every chat. The recap used to read a window
    of the last few hundred sequence numbers, so a chat that sat quiet while
    other chats worked found none of its own messages in it: on 26 Nov a chat
    with 95 messages was moved to another sign-in with a recap of one line, and
    the agent said the history was gone. A chat's own tool calls crowd its
    messages out the same way.
    """
    print("\na recap reaches back past other chats and past tool calls")
    a = db.create_chat(title="a", provider="claude", model="sonnet", effort=None,
                       perm_mode="ask", cwd="/tmp")
    b = db.create_chat(title="b", provider="claude", model="sonnet", effort=None,
                       perm_mode="ask", cwd="/tmp")
    said = []
    for i in range(40):
        kind = "message.user" if i % 2 == 0 else "message.assistant"
        db.append_event(a["id"], kind, {"text": f"a-msg-{i}"})
        said.append(("User: " if i % 2 == 0 else "You: ") + f"a-msg-{i}")
    for i in range(600):
        db.append_event(b["id"], "message.user" if i % 3 == 0 else "tool.use",
                        {"text": f"b-{i}"})
    # The user comes back to A: _prepare logs the new message before the turn
    # reaches the recap, so A's newest seq now sits past all of B's.
    db.append_event(a["id"], "message.user", {"text": "what next?"})
    s, _ = make_session(db, db.get_chat(a["id"]))
    for handover in (False, True):
        got = recap_lines(s._build_recap("what next?", handover=handover))
        check(got == said[-30:],
              f"another chat's 600 events do not push this chat's last 30 messages out"
              f" (handover={handover})", f"{len(got)} lines: {got[:2]}…")
        check(not any(ln.startswith(("User: b-", "You: b-")) for ln in got),
              f"and none of the other chat's messages get in (handover={handover})")

    c = db.create_chat(title="c", provider="claude", model="sonnet", effort=None,
                       perm_mode="ask", cwd="/tmp")
    said = []
    for i in range(30):
        kind = "message.user" if i % 2 == 0 else "message.assistant"
        db.append_event(c["id"], kind, {"text": f"c-msg-{i}"})
        said.append(("User: " if i % 2 == 0 else "You: ") + f"c-msg-{i}")
        for j in range(500 // 30 + 1):
            db.append_event(c["id"], "tool.use" if j % 2 == 0 else "tool.result",
                            {"name": "Bash", "text": f"tool {i}.{j}"})
    s, _ = make_session(db, db.get_chat(c["id"]))
    for handover in (False, True):
        got = recap_lines(s._build_recap("what next?", handover=handover))
        check(got == said, f"500 of the chat's own tool events do not crowd out its"
              f" 30 messages (handover={handover})", f"{len(got)} lines")

    # The caps still hold: a line is cut at RECAP_MSG_CHARS, the whole at
    # RECAP_TOTAL_CHARS, and the newest lines are the ones kept.
    d = db.create_chat(title="d", provider="claude", model="sonnet", effort=None,
                       perm_mode="ask", cwd="/tmp")
    for i in range(30):
        db.append_event(d["id"], "message.user", {"text": f"{i:02d}" + "x" * 2000})
    s, _ = make_session(db, db.get_chat(d["id"]))
    got = recap_lines(s._build_recap("what next?"))
    check(got and all(len(ln) == len("User: ") + RECAP_MSG_CHARS for ln in got),
          "each line is still cut at RECAP_MSG_CHARS")
    check(sum(len(ln) + 1 for ln in got) <= RECAP_TOTAL_CHARS and got[-1].startswith("User: 29"),
          "the whole is still cut at RECAP_TOTAL_CHARS, newest kept",
          f"{sum(len(ln) + 1 for ln in got)} chars")

    # The query walks the (chat_id, seq) index; it does not scan the table.
    plan = " ".join(str(r[-1]) for r in db._c.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM (SELECT * FROM events WHERE chat_id=?"
        " AND type IN ('message.user','message.assistant')"
        " ORDER BY seq DESC LIMIT ?) ORDER BY seq", ("x", 31)).fetchall())
    check("USING INDEX idx_events_chat" in plan, "the recap query uses idx_events_chat", plan)


async def scenario_list_lights(db):
    """What the lists light a chat with, stored on the chat, not on a screen.

    A turn ending stamps `done_at` (and whether it failed); a look from any
    screen stamps `seen_at`; neither moves `updated_at`, which the lists sort
    by. What a chat left running in the background rides on the row, and an
    idle session with a young helper in it is not reaped.
    """
    print("\nthe list's lights: done, seen, failed, background")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp")
    cid = chat["id"]
    s, built = make_session(db, chat)
    await turn(s)
    row = db.get_chat(cid)
    check((row["done_at"] or 0) > 0 and row["done_failed"] == 0, "a finished turn is stamped done", f"{row}")
    check(not row.get("seen_at"), "and nobody has seen it yet")

    class Host:
        pass

    host = Host()
    host.db = db
    told: list[dict] = []
    host.broadcast = lambda ev: (told.append(ev), asyncio.sleep(0))[1]
    moved = row["updated_at"]
    await Server.h_chat_seen(host, None, {"chat_id": cid})
    row = db.get_chat(cid)
    check((row["seen_at"] or 0) >= row["done_at"], "a look marks it seen")
    check(row["updated_at"] == moved, "without floating it up the list")
    check(len(told) == 1 and told[0]["event"] == "chat.updated", "and every screen is told")
    await Server.h_chat_seen(host, None, {"chat_id": cid})
    check(len(told) == 1, "looking again tells nobody")

    built[-1].run = lambda *a, **kw: asyncio.sleep(0, TurnResult(
        session_id=None, cost_usd=None, usage=None, duration_ms=1, num_turns=1,
        is_error=True, error="boom"))
    await turn(s)
    row = db.get_chat(cid)
    check(row["done_failed"] == 1 and row["done_at"] > row["seen_at"], "a failed turn is stamped failed", f"{row}")

    check(db.get_chat(cid)["bg"] == [], "no background work is an empty list, not a string")
    await s._on_tasks([{"id": "a1", "kind": "local_agent", "label": "review", "since": __import__("time").time()}])
    row = db.get_chat(cid)
    check([t["id"] for t in row["bg"]] == ["a1"], "background work rides on the row", f"{row['bg']}")
    check(s.has_background(), "a young helper holds the session")
    s.last_active -= 10 ** 6
    mgr = __import__("divan.session", fromlist=["SessionManager"]).SessionManager(
        db, Config(), lambda _e: asyncio.sleep(0), lambda *_a: asyncio.sleep(0))
    mgr.sessions[cid] = s
    await mgr.reap_idle()
    check(cid in mgr.sessions, "an idle session with a helper running is not reaped")
    s.bg[0]["since"] -= 10 ** 6
    check(not s.has_background(), "a task older than the keepalive no longer holds it")
    await mgr.reap_idle()
    check(cid not in mgr.sessions, "and the session is reaped as before")


async def scenario_limit_blip(db):
    print("\na limit refusal the account's windows do not back")
    import divan.session as session_mod
    session_mod.LIMIT_BLIP_DELAY_S = 0
    msg = "You've hit your monthly spend limit · your 5-hour limit resets 12am"

    async def run_case(status):
        chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp")
        db.update_chat(chat["id"], account_id="claude-blip")
        db.save_limits("claude-blip", [{"window": "five_hour", "status": status,
                                        "utilization": 0.2 if status == "allowed" else 1.0}],
                       time.time(), complete=True)
        s, built = make_session(db, db.get_chat(chat["id"]))
        calls = []
        orig = s._make_provider

        def refusing_once(c):
            p = orig(c)
            real = p.run

            async def run(prompt, attachments=None):
                calls.append(prompt)
                if len(calls) == 1:
                    return TurnResult(None, None, None, None, None, True, msg)
                return await real(prompt, attachments)
            p.run = run
            return p
        s._make_provider = refusing_once
        await turn(s)
        kinds = [e["event"] for e in db.events(chat["id"]) if e["event"] in ("turn.done", "turn.error")]
        return calls, kinds

    calls, kinds = await run_case("allowed")
    check(len(calls) == 2 and kinds == ["turn.done"],
          "windows read allowed: tried once more, quietly, and the turn finishes",
          f"calls={len(calls)} events={kinds}")
    calls, kinds = await run_case("rejected")
    check(len(calls) == 1 and kinds == ["turn.error"],
          "windows confirm the limit: no retry, the error stands", f"calls={len(calls)} events={kinds}")


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(Path(tmp) / "test.sqlite")
        await scenario_idle(db)
        await scenario_mid_turn(db)
        await scenario_switch_ownership(db)
        await scenario_update_routing(db)
        await scenario_dropped_session(db)
        await scenario_recap_reaches_back(db)
        await scenario_queue(db)
        await scenario_queue_interrupt(db)
        await scenario_done_push(db)
        await scenario_list_lights(db)
        await scenario_limit_blip(db)
        await scenario_perm_modes()
        scenario_default_mode()
        scenario_coverage()
    print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
