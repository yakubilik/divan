"""ChatSession turn handoffs, recovery, quota accounting, and approval discrimination."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import accounts as acct, held, pool, session as sessions
from divan.config import Config
from divan.db import DB
from divan.errors import Err
from divan.providers.base import EXPIRED, Provider, ProviderConfig, TurnResult
from divan.providers.codex import CodexError, CodexProvider
from divan.server import Server
from divan.session import ChatSession, HANDOVER_NOTE, RESUME_NOTE, REVIVE_PROMPT, SessionManager, handoff_note


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DIVAN_HOME", str(tmp_path / "divan-home"))
    monkeypatch.setattr(acct.subprocess, "run", Mock(side_effect=AssertionError("No real CLI")))
    monkeypatch.setattr(acct, "_keychain_read", Mock(return_value=None))
    monkeypatch.setattr(acct, "_keychain_delete", Mock())
    monkeypatch.setattr(acct, "_keychain_exists", Mock(return_value=False))
    monkeypatch.setattr(acct, "refresh", lambda a: a)
    monkeypatch.setattr(sessions.preamble, "build", lambda *args, **kwargs: "")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)


def _cfg(tmp_path: Path) -> Config:
    cfg = Config()
    cfg.allowed_roots = [str(tmp_path)]
    cfg.approval_timeout_s = 0.05
    return cfg


class _FakeProvider(Provider):
    @staticmethod
    def catalog() -> dict:
        return {"models": [{"id": "m", "label": "m"}], "efforts": ["high"],
                "perm_modes": ["ask", "suggest", "bypass"], "default_perm_mode": "bypass"}

    async def interrupt(self) -> None:
        pass

    async def close(self) -> None:
        pass


def test_tool_input_kind_without_structured_flag_stays_plain_approval(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    try:
        events: list[dict] = []

        async def broadcast(ev: dict) -> None:
            events.append(ev)

        async def noop(*_a, **_kw) -> None:
            pass

        chat = db.create_chat(provider="gemini", model="gemini-4-neon-high", effort=None,
                              perm_mode="ask", cwd=str(tmp_path))
        s = ChatSession(chat, db, _cfg(tmp_path), broadcast, noop)

        async def allow_plain():
            payload = {
                "command": "echo hello",
                "kind": "user_input",
                "questions": [{"id": "q", "question": "Prompt?", "options": [{"label": "Yes"}]}],
            }
            task = asyncio.create_task(s._approval("Bash", payload, None))
            await asyncio.sleep(0.01)
            req = next(e["data"] for e in events if e.get("event") == "approval.request")
            assert "structured" not in req
            # Answering as a plain approval succeeds without structured form answers.
            assert s.respond(req["request_id"], "allow") is True
            return await task

        assert asyncio.run(allow_plain()) == "allow"

        # Timing out without structured=True returns EXPIRED rather than structured "deny".
        timed_out = asyncio.run(
            s._approval("Tool", {"kind": "mcp_elicitation", "mode": "form",
                                 "requestedSchema": {"type": "object", "properties": {}}}, None)
        )
        assert timed_out == EXPIRED

        # Genuine provider-initiated structured request sets structured=True and validates answers.
        events.clear()

        async def allow_structured():
            req_input = {
                "kind": "user_input",
                "questions": [{"id": "q", "question": "Which?", "options": [{"label": "A"}]}],
            }
            p = CodexProvider(ProviderConfig(model="m", effort=None, perm_mode="suggest",
                                             cwd=str(tmp_path), session_id="t1"),
                              s.emit, s._approval)
            sent: list[dict] = []
            p._send = AsyncMock(side_effect=lambda msg: sent.append(msg))
            task = asyncio.create_task(p._server_request(1, "item/tool/requestUserInput", req_input))
            await asyncio.sleep(0.01)
            req = next(e["data"] for e in events if e.get("event") == "approval.request")
            assert req.get("structured") is True
            with pytest.raises(Err):
                s.respond(req["request_id"], "allow", {"answers": {}})
            assert s.respond(req["request_id"], "allow", {"answers": {"q": {"answers": ["A"]}}}) is True
            await task
            assert sent == [{"id": 1, "result": {"answers": {"q": {"answers": ["A"]}}}}]

        asyncio.run(allow_structured())
    finally:
        db._c.close()


def test_handoff_note_survives_reap_restart_and_stopped_first_turn(tmp_path, monkeypatch):
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)
        cfg.idle_disconnect_s = 0.0

        async def noop(*_a, **_kw) -> None:
            pass

        prompts: list[str] = []
        should_interrupt_before_submit = True

        class FakeGemini(_FakeProvider):
            name = "gemini"

            async def run(self, prompt: str, attachments=None) -> TurnResult:
                if should_interrupt_before_submit:
                    # Simulate a stop landing while the CLI starts before submitting the prompt.
                    self.stop_event.set()
                    return TurnResult("unsubmitted-gem-sess", None, None, 5, None, stop_reason="interrupted")
                self.submitted_delivery_id = self.delivery_id
                prompts.append(prompt)
                await self.emit("message.assistant", {"segment": 0, "text": "Read transcript."}, True)
                return TurnResult("gem-sess-1", None, None, 10, 1)

        monkeypatch.setitem(sessions.PROVIDERS, "gemini", FakeGemini)

        chat = db.create_chat(provider="claude", model="opus", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path),
                              provider_session_id="claude-sess-1")
        db.append_event(chat["id"], "message.user", {"text": "Initial plan"})
        db.append_event(chat["id"], "message.assistant", {"segment": 0, "text": "Agreed on step 1."})

        note = handoff_note(str(tmp_path / "handoff-claude.jsonl"), "claude")
        db.update_chat(chat["id"], provider="gemini", model="gemini-4-neon-high",
                       provider_session_id=None, handoff_note=note)

        async def go():
            nonlocal should_interrupt_before_submit
            mgr1 = SessionManager(db, cfg, noop, noop)
            s1 = mgr1.get(chat["id"])
            assert s1._handoff == note
            s1.last_active = 0.0
            await mgr1.reap_idle()
            assert mgr1.peek(chat["id"]) is None

            # Simulate a fresh manager (daemon restart) reading handoff_note from SQLite.
            mgr2 = SessionManager(db, cfg, noop, noop)
            s2 = mgr2.get(chat["id"])
            assert s2._handoff == note

            # First turn is stopped before prompt submission: note must stay on disk and in memory.
            await s2.send("First attempt", [])
            await s2.running
            assert db.get_chat(chat["id"])["handoff_note"] == note
            assert db.get_chat(chat["id"])["provider_session_id"] is None

            # Next turn runs to completion: receives handoff_note, then clears it.
            should_interrupt_before_submit = False
            await s2.send("Carry on now", [])
            await s2.running
            assert len(prompts) == 1
            assert note in prompts[0]
            assert "Carry on now" in prompts[0]
            assert db.get_chat(chat["id"])["handoff_note"] is None
            assert db.get_chat(chat["id"])["provider_session_id"] == "gem-sess-1"

            # Subsequent turn on the active Gemini session does not repeat the handoff note.
            await s2.send("Third turn", [])
            await s2.running
            assert len(prompts) == 2
            assert note not in prompts[1]

        asyncio.run(go())
    finally:
        db._c.close()


def test_stopped_first_turn_after_account_switch_preserves_recap(tmp_path, monkeypatch):
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)

        async def noop(*_a, **_kw) -> None:
            pass

        prompts: list[tuple[str | None, str]] = []
        stop_first = True

        class FakeCodex(_FakeProvider):
            name = "codex"

            async def run(self, prompt: str, attachments=None) -> TurnResult:
                if stop_first:
                    # CLI started a thread id before noticing stop_event prior to turn/start.
                    self.stop_event.set()
                    return TurnResult("empty-thread", None, None, 5, None, stop_reason="interrupted")
                self.submitted_delivery_id = self.delivery_id
                prompts.append((self.cfg.session_id, prompt))
                await self.emit("message.assistant", {"segment": 0, "text": "Continuing."}, True)
                return TurnResult("live-thread", None, None, 10, 1)

        monkeypatch.setitem(sessions.PROVIDERS, "codex", FakeCodex)

        chat = db.create_chat(provider="codex", model="gpt-6.1-sol", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path),
                              account_id="acc-a", provider_session_id="old-thread")
        db.append_event(chat["id"], "message.user", {"text": "Deploy target is staging-eu"})
        db.append_event(chat["id"], "message.assistant", {"segment": 0, "text": "Noted staging-eu."})

        # Switch to account B: resume handle cleared.
        db.update_chat(chat["id"], account_id="acc-b", provider_session_id=None)

        async def go():
            nonlocal stop_first
            s = ChatSession(db.get_chat(chat["id"]), db, cfg, noop, noop)
            await s.send("Stopped question", [])
            await s.running
            assert db.get_chat(chat["id"])["provider_session_id"] is None

            stop_first = False
            await s.send("Which deploy target did we pick?", [])
            await s.running
            assert len(prompts) == 1
            resumed_id, delivered_prompt = prompts[0]
            assert resumed_id is None
            assert "Deploy target is staging-eu" in delivered_prompt
            assert "Noted staging-eu." in delivered_prompt
            assert "Which deploy target did we pick?" in delivered_prompt

        asyncio.run(go())
    finally:
        db._c.close()


def test_reconfigure_mid_turn_blocks_steer_and_closes_stale_provider(tmp_path, monkeypatch):
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)

        async def noop(*_a, **_kw) -> None:
            pass

        gate = asyncio.Event()
        built: list[FakeClaude] = []

        class FakeClaude(_FakeProvider):
            name = "claude"

            def __init__(self, pcfg, emit, approval):
                super().__init__(pcfg, emit, approval)
                self.closed = False
                self.steered = False
                self.continued = False
                built.append(self)

            def has_pending(self) -> bool:
                return True

            async def steer(self, text: str, attachments: list[dict]) -> bool | str:
                self.steered = True
                return "steered-turn"

            async def run(self, prompt: str, attachments=None) -> TurnResult:
                self.submitted_delivery_id = self.delivery_id
                await gate.wait()
                await self.emit("message.assistant", {"segment": 0, "text": "Done."}, True)
                return TurnResult("sess-1", None, None, 10, 1)

            async def run_continuation(self) -> TurnResult:
                self.continued = True
                return TurnResult("sess-1", None, None, 5, 1)

            async def close(self) -> None:
                self.closed = True

        monkeypatch.setitem(sessions.PROVIDERS, "claude", FakeClaude)
        chat = db.create_chat(provider="claude", model="opus", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path))

        async def go():
            s = ChatSession(chat, db, cfg, noop, noop)
            await s.send("Start turn", [])
            await asyncio.sleep(0.02)
            assert len(built) == 1
            first = built[0]

            # Tighten permissions while the turn is running.
            db.update_chat(chat["id"], perm_mode="ask")
            await s.reconfigure()
            assert s.dirty is True

            # Steering into the stale permissive provider must be refused.
            assert await s._steer("Follow-up", []) is False
            assert first.steered is False

            # Finishing the turn closes the stale provider instead of opening has_pending() continuation.
            gate.set()
            await s.running
            assert first.continued is False
            assert first.closed is True
            assert s.provider is None

            # If a provider becomes dirty while idle and signals idle output, it is rebuilt, not continued.
            s.provider = s._build_provider(db.get_chat(chat["id"]))
            second = built[-1]
            s.dirty = True
            await s._on_idle_output()
            assert second.closed is True
            assert s.provider is None
            assert not s.is_busy()

        asyncio.run(go())
    finally:
        db._c.close()


def test_first_turn_limit_wait_on_same_account_resumes_session(tmp_path, monkeypatch):
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)
        monkeypatch.setattr(sessions, "RESET_SLACK_S", 0.0)

        async def noop(*_a, **_kw) -> None:
            pass

        calls: list[tuple[str | None, str]] = []
        session_ref: list[ChatSession] = []

        class FakeClaude(_FakeProvider):
            name = "claude"

            async def run(self, prompt: str, attachments=None) -> TurnResult:
                self.submitted_delivery_id = self.delivery_id
                calls.append((self.cfg.session_id, prompt))
                if len(calls) == 1:
                    await self.emit("message.assistant", {"segment": 0, "text": "Halfway…"}, True)
                    await session_ref[0].handover(None, "limit")
                    return TurnResult("first-turn-sess", None, None, 10, None, stop_reason="interrupted")
                await self.emit("message.assistant", {"segment": 0, "text": "Completed."}, True)
                return TurnResult(self.cfg.session_id or "other", None, None, 10, 1)

        monkeypatch.setitem(sessions.PROVIDERS, "claude", FakeClaude)
        chat = db.create_chat(provider="claude", model="opus", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path), account_id="acc-1")

        async def go():
            s = ChatSession(chat, db, cfg, noop, noop)
            session_ref.append(s)
            s.pool_next = AsyncMock(return_value=pool.Wait(until=0.0, stay=True))
            s.pool_pick = AsyncMock(return_value=None)
            await s.send("Build feature", [])
            await s.running
            assert len(calls) == 2
            assert calls[0][0] is None
            assert calls[1] == ("first-turn-sess", RESUME_NOTE)
            assert db.get_chat(chat["id"])["provider_session_id"] == "first-turn-sess"

        asyncio.run(go())
    finally:
        db._c.close()


def test_account_switch_during_limit_blip_delay_delivers_single_clean_recap(tmp_path, monkeypatch):
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)

        async def noop(*_a, **_kw) -> None:
            pass

        prompts: list[tuple[str | None, str]] = []

        class FakeClaude(_FakeProvider):
            name = "claude"

            async def run(self, prompt: str, attachments=None) -> TurnResult:
                self.submitted_delivery_id = self.delivery_id
                prompts.append((self.cfg.account_id, prompt))
                if len(prompts) == 1:
                    return TurnResult("s-a", None, None, 5, None, True,
                                      "You've hit your usage limit")
                await self.emit("message.assistant", {"segment": 0, "text": "Answered on B."}, True)
                return TurnResult("s-b", None, None, 10, 1)

        monkeypatch.setitem(sessions.PROVIDERS, "claude", FakeClaude)
        chat = db.create_chat(provider="claude", model="opus", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path), account_id="acc-a")
        db.append_event(chat["id"], "message.user", {"text": "Earlier fact: port 8090"})
        db.append_event(chat["id"], "message.assistant", {"segment": 0, "text": "Using port 8090."})

        async def go():
            s = ChatSession(db.get_chat(chat["id"]), db, cfg, noop, noop)

            async def switch_during_delay(_seconds: float) -> bool:
                db.update_chat(chat["id"], account_id="acc-b", provider_session_id=None)
                await s.reconfigure()
                return True

            s._retry_delay = switch_during_delay
            await s.send("Start server now", [])
            await s.running
            assert len(prompts) == 2
            assert prompts[1][0] == "acc-b"
            retried_prompt = prompts[1][1]
            # Exactly one recap header and one copy of the incoming user prompt.
            assert retried_prompt.count("--- transcript, oldest first ---") == 1
            assert retried_prompt.count("Start server now") == 1
            assert "Earlier fact: port 8090" in retried_prompt

        asyncio.run(go())
    finally:
        db._c.close()


def test_mid_turn_auth_failure_after_output_revives_instead_of_replaying_request(tmp_path, monkeypatch):
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)
        monkeypatch.setattr(sessions, "AUTH_RETRY_DELAY_S", 0.0)

        async def noop(*_a, **_kw) -> None:
            pass

        calls: list[tuple[str | None, str | None, str]] = []

        class FakeClaude(_FakeProvider):
            name = "claude"

            async def run(self, prompt: str, attachments=None) -> TurnResult:
                self.submitted_delivery_id = self.delivery_id
                calls.append((self.cfg.account_id, self.cfg.session_id, prompt))
                if len(calls) == 1:
                    await self.emit("tool.use", {"id": "t1", "tool": "Bash",
                                                 "input": {"command": "echo once"}}, True)
                    await self.emit("tool.result", {"id": "t1", "output": "once", "is_error": False}, True)
                    return TurnResult("partial-sess", None, None, 10, None, True,
                                      "Failed to authenticate", auth_failed=True)
                if len(calls) <= 3:
                    return TurnResult("partial-sess", None, None, 5, None, True,
                                      "Failed to authenticate", auth_failed=True)
                await self.emit("message.assistant", {"segment": 0, "text": "Finished on B."}, True)
                return TurnResult("sess-b", None, None, 10, 1)

        monkeypatch.setitem(sessions.PROVIDERS, "claude", FakeClaude)
        chat = db.create_chat(provider="claude", model="opus", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path), account_id="acc-a")

        async def go():
            s = ChatSession(chat, db, cfg, noop, noop)
            s.live_account = AsyncMock(side_effect=lambda _c, failed: "acc-b" if failed else None)
            await s.send("Send release email once", [])
            await s.running

            # Calls 2 & 3 (same sign-in retries) resumed partial-sess with REVIVE_PROMPT.
            assert calls[1] == ("acc-a", "partial-sess", REVIVE_PROMPT)
            assert calls[2] == ("acc-a", "partial-sess", REVIVE_PROMPT)
            # Call 4 (moved to acc-b) sent handover recap + REVIVE_PROMPT, not raw user prompt.
            assert calls[3][0] == "acc-b"
            assert calls[3][1] is None
            assert REVIVE_PROMPT in calls[3][2]
            assert "changed hands part-way through" in calls[3][2]
            assert not calls[3][2].endswith("Send release email once")

        asyncio.run(go())
    finally:
        db._c.close()


def test_spent_codex_accounts_record_quota_and_exhaust_without_blip_wait_or_cycling(tmp_path, monkeypatch):
    srv = object.__new__(Server)
    srv.db = DB(tmp_path / "db.sqlite")
    try:
        srv.cfg = SimpleNamespace(demo=False, save=Mock(), devices={}, host_name="mac", office=False)
        srv._alerts = set()
        srv._sweeps = set()
        srv.outbox = {}
        srv._presence = {}
        srv.talk = SimpleNamespace(observe=Mock())
        srv.accounts = {
            "codex-a": acct.Account("codex-a", "codex", "First Codex",
                                    home=str(tmp_path / "ca"), logged_in=True),
            "codex-b": acct.Account("codex-b", "codex", "Second Codex",
                                    home=str(tmp_path / "cb"), logged_in=True),
        }
        srv.limits = {}
        srv._usage_asked = {}
        srv._live_checked = {}
        srv.sessions = SimpleNamespace(sessions={}, peek=lambda cid: srv.sessions.sessions.get(cid))
        srv.pool = pool.Pool(pool.Settings(enabled=True, use_overage="never", wait_under_s=60),
                             lambda: srv.accounts, srv._limit_rows)

        tried_accounts: list[str | None] = []
        blip_delays: list[float] = []
        reset_waits: list[tuple[float, bool]] = []

        async def fake_ensure(self):
            tried_accounts.append(self.cfg.account_id)
            raise CodexError({
                "message": "Plan quota reached",
                "codexErrorInfo": "usageLimitExceeded",
            })

        monkeypatch.setattr(CodexProvider, "_ensure", fake_ensure)

        chat = srv.db.create_chat(provider="codex", model="gpt-6.1-sol", effort="high",
                                  perm_mode="bypass", cwd=str(tmp_path), account_id="codex-a")
        s = ChatSession(chat, srv.db, _cfg(tmp_path), srv.broadcast, AsyncMock())
        s.resolve_account = lambda c: (srv.accounts[c["account_id"]].home, {})
        s.pool_pick = srv._pool_pick
        s.pool_next = srv._pool_next_for
        s.pool_on = srv._pool_on
        srv.sessions.sessions[chat["id"]] = s

        orig_delay = s._retry_delay

        async def watch_delay(seconds: float) -> bool:
            blip_delays.append(seconds)
            return await orig_delay(0.0)

        async def stop_at_reset_wait(until: float, stay: bool) -> bool:
            reset_waits.append((until, stay))
            return False

        s._retry_delay = watch_delay
        s._wait_for_reset = stop_at_reset_wait

        async def go():
            await s.send("Run build", [])
            await s.running
            if srv._sweeps:
                await asyncio.gather(*list(srv._sweeps), return_exceptions=True)

        asyncio.run(go())

        # No 60-second limit-blip sleep, each spent account tried at most once, both recorded rejected.
        assert blip_delays == []
        assert tried_accounts == ["codex-a", "codex-b"]
        assert len(reset_waits) == 1
        assert reset_waits[0][1] is False
        saved = srv.db.load_limits()
        assert saved["codex-a"]["five_hour"]["status"] == "rejected"
        assert saved["codex-b"]["five_hour"]["status"] == "rejected"
    finally:
        srv.db._c.close()


def test_restart_attach_stops_held_cli_with_broader_permissions(tmp_path):
    cli = tmp_path / "quiet-cli"
    cli.write_text(
        f"#!{sys.executable}\nimport time\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)

        async def noop(*_a, **_kw) -> None:
            pass

        chat = db.create_chat(provider="codex", model="gpt-6.1-sol", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path))
        cid = chat["id"]

        async def spawn_held(perm_mode: str, *, in_turn: bool = False) -> dict:
            env = {
                **__import__("os").environ,
                **held.relay_env(cid, "codex", str(cli), fresh=True, perm_mode=perm_mode),
            }
            fp = held.fingerprint(str(cli), ["app-server"], str(tmp_path), env)
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-P", "-m", "divan.held", "hold", cid, "codex", fp,
                "--", str(cli), "app-server",
                env=env, cwd=str(tmp_path),
            )
            for _ in range(100):
                st = held.read_state(cid)
                if st and held.sock_path(cid).exists():
                    if in_turn:
                        st = {**st, "in_turn": True}
                        held.state_path(cid).write_text(json.dumps(st), encoding="utf-8")
                    return st
                await asyncio.sleep(0.05)
            proc.kill()
            raise AssertionError("holder did not start")

        async def go():
            # 1. Idle holder started in bypass, chat tightened to suggest before restart.
            st = await spawn_held("bypass", in_turn=False)
            assert st["perm_mode"] == "bypass"
            db.update_chat(cid, perm_mode="suggest")
            s_idle = ChatSession(db.get_chat(cid), db, cfg, noop, noop)
            assert await s_idle.attach(st) is False
            assert cid not in held.live_keys()

            # 2. In-turn holder started in bypass, chat tightened to suggest before restart:
            # attach stops the permissive holder and raises so attach_held recovers on a fresh CLI.
            st2 = await spawn_held("bypass", in_turn=True)
            s_turn = ChatSession(db.get_chat(cid), db, cfg, noop, noop)
            with pytest.raises(RuntimeError, match="broader permissions"):
                await s_turn.attach(st2)
            assert cid not in held.live_keys()

        asyncio.run(go())
    finally:
        asyncio.run(held.stop(chat["id"]))
        db._c.close()


def test_concurrent_send_during_dirty_early_exit_rebuilds_and_runs_message(tmp_path, monkeypatch):
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)

        async def noop(*_a, **_kw) -> None:
            pass

        built: list[FakeClaude] = []
        prompts: list[tuple[str, str]] = []
        in_wait = asyncio.Event()

        class FakeClaude(_FakeProvider):
            name = "claude"

            def __init__(self, pcfg, emit, approval):
                super().__init__(pcfg, emit, approval)
                self.closed = False
                built.append(self)

            async def run(self, prompt: str, attachments=None) -> TurnResult:
                self.submitted_delivery_id = self.delivery_id
                prompts.append((self.cfg.perm_mode, prompt))
                await self.emit("message.assistant", {"segment": 0, "text": f"Reply in {self.cfg.perm_mode}."}, True)
                return TurnResult(f"sess-{len(prompts)}", None, None, 10, 1)

            async def close(self) -> None:
                self.closed = True

        monkeypatch.setitem(sessions.PROVIDERS, "claude", FakeClaude)
        chat = db.create_chat(provider="claude", model="opus", effort="high",
                              perm_mode="bypass", cwd=str(tmp_path), account_id="acc-1")

        async def go():
            s = ChatSession(chat, db, cfg, noop, noop)

            # Force turn 1 into _pending_wait -> _settle returning None (early _run_all exit),
            # while holding self.lock from outside right as _run_all exits so a concurrent send()
            # contends with turn exit while self.dirty is True.
            plans = [pool.Wait(until=9999999999.0, stay=True), None]
            s.pool_pick = AsyncMock(side_effect=lambda _c: plans.pop(0) if plans else None)

            async def fake_wait(_until: float, _stay: bool) -> bool:
                in_wait.set()
                await asyncio.sleep(0.05)
                return False

            s._wait_for_reset = fake_wait

            await s.send("Blocked first turn", [])
            await in_wait.wait()
            assert len(built) == 1
            stale = built[0]

            # Tighten perm_mode while turn 1 is in flight (sets s.dirty = True).
            db.update_chat(chat["id"], perm_mode="ask")
            await s.reconfigure()
            assert s.dirty is True

            # Hold s.lock briefly while fake_wait returns False, and queue a concurrent send()
            # right behind it so send() and _run_all's exit race on s.lock.
            async with s.lock:
                send_task = asyncio.create_task(s.send("Second turn after stop", []))
                await asyncio.sleep(0.08)

            await send_task
            if s.running is not None:
                await s.running

            assert stale.closed is True
            assert s.queued == []
            assert len(prompts) == 1
            assert prompts[0][0] == "ask"
            assert prompts[0][1].endswith("Second turn after stop")
            assert db.get_chat(chat["id"])["status"] == "idle"

        asyncio.run(go())
    finally:
        db._c.close()


@pytest.mark.parametrize("from_mode,to_mode", [("bypass", "suggest"), ("suggest", "bypass")])
def test_attach_with_changed_perm_mode_and_idle_holder_reconciles_running_deliveries(
    tmp_path, from_mode, to_mode
):
    cli = tmp_path / "quiet-cli"
    cli.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n", encoding="utf-8")
    cli.chmod(0o755)
    db = DB(tmp_path / "db.sqlite")
    try:
        cfg = _cfg(tmp_path)

        async def noop(*_a, **_kw) -> None:
            pass

        chat = db.create_chat(provider="codex", model="gpt-6.1-sol", effort="high",
                              perm_mode=from_mode, cwd=str(tmp_path))
        cid = chat["id"]

        # Record two 'running' deliveries in SQLite: one completed by the holder, one unclaimed.
        ev_done = db.append_event(cid, "message.user", {"text": "Finished before restart", "client_id": "c-done"})
        db.delivery_state(ev_done["seq"], "running", "turn-done")
        ev_unclaimed = db.append_event(cid, "message.user", {"text": "Never reached holder", "client_id": "c-pending"})
        db.delivery_state(ev_unclaimed["seq"], "running", "turn-unclaimed")

        async def go():
            env = {
                **__import__("os").environ,
                **held.relay_env(cid, "codex", str(cli), fresh=True, perm_mode=from_mode),
            }
            fp = held.fingerprint(str(cli), ["app-server"], str(tmp_path), env)
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-P", "-m", "divan.held", "hold", cid, "codex", fp,
                "--", str(cli), "app-server",
                env=env, cwd=str(tmp_path),
            )
            st = None
            for _ in range(100):
                st = held.read_state(cid)
                if st and held.sock_path(cid).exists():
                    break
                await asyncio.sleep(0.05)
            else:
                proc.kill()
                raise AssertionError("holder did not start")

            st = {
                **st,
                "in_turn": False,
                "delivery_ids": [],
                "completed_delivery_ids": ["turn-done"],
            }
            db.update_chat(cid, perm_mode=to_mode)
            s = ChatSession(db.get_chat(cid), db, cfg, noop, noop)
            assert await s.attach(st) is False
            assert cid not in held.live_keys()

            # Completed delivery is marked done; unclaimed 'running' delivery is returned to pending.
            done_rows = db.deliveries(cid, ("done",))
            pending_rows = db.deliveries(cid, ("pending",))
            running_rows = db.deliveries(cid, ("running",))
            assert [m["seq"] for m in done_rows] == [ev_done["seq"]]
            assert [m["seq"] for m in pending_rows] == [ev_unclaimed["seq"]]
            assert running_rows == []

        asyncio.run(go())
    finally:
        asyncio.run(held.stop(chat["id"]))
        db._c.close()
