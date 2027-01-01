"""The phones hear of an update that has been waiting for hours, once per wait.

27 Dec 2026: three merges nobody pushed held every update for 65 hours, and only
the log said so.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import divan.server as server
from divan.config import Device
from divan.db import DB
from divan.server import Server

HOUR = 3600.0


def make_host(path):
    s = object.__new__(Server)
    s.db = DB(path)
    s.cfg = SimpleNamespace(host_name="mac", devices={
        "p": Device(id="p", name="phone", token_hash="0" * 64, created_at=0, push_token="tok-p")})
    s._alerts = set()
    return s


@pytest.fixture
def world(tmp_path, monkeypatch):
    sent: list[tuple[str, dict]] = []
    now = [1_000_000.0]

    async def push(tokens, title, body, data=None):
        sent.append((body, data))
    monkeypatch.setattr(server, "send_push", push)
    monkeypatch.setattr(server, "time", SimpleNamespace(time=lambda: now[0]))
    hosts = [make_host(tmp_path / "db")]

    def at(hours, *why):
        async def go():
            now[0] = 1_000_000.0 + hours * HOUR
            hosts[-1]._update_held(list(why))
            await asyncio.gather(*list(hosts[-1]._alerts))
        asyncio.run(go())
    return SimpleNamespace(at=at, sent=sent, restart=lambda: hosts.append(make_host(tmp_path / "db")))


def test_a_wait_is_told_once_after_six_hours_and_a_restart_changes_nothing(world):
    world.at(0, "unpushed commits")
    world.at(5.9, "unpushed commits")
    assert world.sent == []
    world.restart()
    world.at(6.1, "unpushed commits", "a turn is running")
    [(body, data)] = world.sent
    assert "6 hours" in body and "unpushed commits, a turn is running" in body
    assert data["kind"] == "update_held" and data["device_id"] == "p"
    world.restart()
    world.at(40, "unpushed commits")
    assert len(world.sent) == 1


def test_a_wait_that_ended_starts_the_next_one_from_zero(world):
    world.at(0, "a turn is running")
    world.at(5)
    world.at(7, "a turn is running")
    assert world.sent == []
    world.at(13.5, "a turn is running")
    assert len(world.sent) == 1


def test_a_reason_the_table_does_not_know_is_said_as_it_is(world):
    world.at(0, "the update to abc failed; waiting for a newer commit")
    world.at(7, "the update to abc failed; waiting for a newer commit")
    assert "the update to abc failed" in world.sent[0][0]
