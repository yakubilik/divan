"""The loopback fixture's provider and delivery ledger, without opening a socket."""
import asyncio
import os
import runpy
import sys
from pathlib import Path

from divan import held, server as servermod
from divan.config import Config
from divan.providers.demo import DemoProvider


def test_soak_provider_attempts_and_ack_survive_daemon_restart(tmp_path, monkeypatch):
    script = Path(__file__).parents[1] / "scripts" / "soak_peer.py"
    monkeypatch.setattr(sys, "argv", [str(script), "--home", os.environ["DIVAN_HOME"], "--port", "1", "--outbox"])
    fixture = runpy.run_path(str(script))  # Load the dummy turn; do not start uvicorn.
    monkeypatch.setattr(DemoProvider, "run", fixture["outbox_turn"])
    monkeypatch.setattr(servermod, "DB_PATH", tmp_path / "dummy.sqlite")
    monkeypatch.setattr(held, "enabled", lambda: False)

    async def go():
        cfg = Config()
        cfg.demo = True
        cfg.auto_update = False
        servers = []
        try:
            first = servermod.Server(cfg)
            servers.append(first)
            cid = first.db.create_chat(title="Dummy outbox", cwd=str(tmp_path))["id"]
            data = {"chat_id": cid, "client_id": "dummy-lost-ack", "text": "Dummy lost acknowledgement"}
            ack = await first.h_chat_send(None, data)
            await first.sessions.get(cid).running
            assert isinstance(first.sessions.get(cid).provider, DemoProvider)
            assert ack == {"accepted": True, "queued": False, "client_id": data["client_id"]}
            assert await first.h_chat_send(None, data) == ack
            await first.sessions.close_all()

            second = servermod.Server(cfg)
            servers.append(second)
            assert await second.h_chat_send(None, data) == ack
            assert len(second.db.tail_events(cid, ("message.user",))) == 1
            attempts = sorted(second.db.tail_events(cid, ("soak.provider",)), key=lambda event: event["seq"])
            assert [e["data"] for e in attempts] == [{"text": data["text"], "attachments": []}]
            assert len(second.db.tail_events(cid, ("turn.done",))) == 1
            assert second.db.tail_events(cid, ("turn.error",)) == []

            # A fresh pending message after restart still reaches the provider.
            await second.h_chat_send(None, {**data, "client_id": "dummy-next", "text": "Dummy next message"})
            await second.sessions.get(cid).running
            attempts = sorted(second.db.tail_events(cid, ("soak.provider",)), key=lambda event: event["seq"])
            assert [e["data"]["text"] for e in attempts] == [data["text"], "Dummy next message"]
            assert len(second.db.tail_events(cid, ("turn.done",))) == 2
            assert second.db.tail_events(cid, ("turn.error",)) == []
        finally:
            for server in servers:
                await server.sessions.close_all()
                server.db._c.close()

    asyncio.run(go())
