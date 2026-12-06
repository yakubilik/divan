"""One malformed card must not hold later Plane edits behind it."""
import asyncio

import test_plane_sync as p


def test_local_card_error_does_not_block_later_intake(tmp_path, monkeypatch):
    async def run():
        plane = p.FakePlane()
        monkeypatch.setattr(p, "STATES", [
            {**row, "name": "Backlog"} if row["id"] == "s-todo" else row for row in p.STATES])
        plane.put("old")
        sync, filed = p.make(tmp_path, plane)
        await sync.run_once()
        plane.put("old", state="s-prog")
        await sync.run_once()
        plane.put("good", state="s-prog", labels=["l-bot"])
        await sync.run_once()
        assert len(filed) == 1 and filed[0]["idempotency_key"] == "plane:p1:good"
        pending = sync.state["pending"][p.PID]["items"]
        assert len(pending) == 1 and pending[0]["id"] == "old" and pending[0]["item_retry"]
        # The pending card survives a restart and an owner edit releases it.
        sync, _ = p.make(tmp_path, plane)
        plane.put("old", state="s-prog", labels=["l-hum"])
        await sync.run_once()
        assert p.PID not in sync.state["pending"]
    asyncio.run(run())


def test_local_comment_error_preserves_completed_return_patch(tmp_path, monkeypatch):
    async def run():
        plane = p.FakePlane()
        plane.put("old")
        sync, filed = p.make(tmp_path, plane)
        await sync.run_once()
        original = sync._comment
        async def broken(c, pid, iid, body):
            if iid == "old":
                raise ValueError("Plane repeated a comment page cursor")
            await original(c, pid, iid, body)
        monkeypatch.setattr(sync, "_comment", broken)
        plane.put("old", state="s-prog")
        await sync.run_once()
        plane.put("good", state="s-prog", labels=["l-bot"])
        await sync.run_once()
        assert len(filed) == 1
        pending = sync.state["pending"][p.PID]["items"]
        assert pending[0]["id"] == "old" and pending[0]["returned"]
        assert pending[0]["item_retry"]
        monkeypatch.setattr(sync, "_comment", original)
        await sync.run_once()
        assert p.PID not in sync.state["pending"]
        patches = [call for call in plane.calls if call[:2] == ("PATCH", "projects/p1/issues/old/")]
        assert len(patches) == 1
        assert len(plane.notes["projects/p1/issues/old/comments/"]) == 1
    asyncio.run(run())
