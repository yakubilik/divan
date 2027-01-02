"""Agent art: the defaults the daemon ships, and a computer's own pack over
them (divan/agent_art.py, docs/AGENT-ART.md).

What is guarded: a pack replaces one picture and leaves the rest; a pack adds
a look through its manifest; anything malformed in it falls back to the
defaults instead of breaking the roster; the version moves when the pack
does; and the route hands out only the files the list names, to a token
carried in a header.

    uv run python -m pytest -q tests/test_agent_art.py
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from divan import agent_art, config
from divan.config import Config
from divan.server import Server

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 24


def png(tag: str) -> bytes:
    return PNG + tag.encode()


@pytest.fixture()
def pack():
    folder = Path(tempfile.mkdtemp(prefix="divan-art-"))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def look(cat: dict, lid: str) -> dict | None:
    return next((x for x in cat["looks"] if x["id"] == lid), None)


def test_the_defaults_alone(pack):
    cat = agent_art.catalogue(pack)
    assert [x["id"] for x in cat["looks"]][:2] == ["doctor", "engineer"]
    # Every look the bundled manifest names is drawn, in its order.
    named = json.loads((agent_art.BUNDLED / agent_art.MANIFEST).read_text())["looks"]
    assert named and [x["id"] for x in cat["looks"]] == [x["id"] for x in named]
    doctor = look(cat, "doctor")
    assert doctor["posed"] and doctor["head"] == "head-doctor.png"
    assert doctor["poses"]["walk-front"] == "doctor-walk-front.png"
    one = look(cat, "avatar-3")
    assert not one["posed"] and one["poses"] == {"face": "avatar-3.png"}


def test_a_pack_replaces_one_file_and_keeps_the_rest(pack):
    (pack / "doctor-face.png").write_bytes(png("mine"))
    assert agent_art.find("doctor-face.png", pack) == pack / "doctor-face.png"
    assert agent_art.find("doctor-back.png", pack).parent == agent_art.BUNDLED
    assert agent_art.find("head-doctor.png", pack).parent == agent_art.BUNDLED


def test_a_file_that_is_not_a_png_does_not_replace_the_default(pack):
    (pack / "avatar-1.png").write_bytes(b"<svg/>")
    assert agent_art.find("avatar-1.png", pack).parent == agent_art.BUNDLED


def test_a_pack_adds_a_look(pack):
    (pack / "looks.json").write_text(json.dumps({"looks": [
        {"id": "pirate", "label": "Pirate", "poses": ["face", "back", "dance"]},
        {"id": "robot", "label": "Robot"},
    ]}))
    for name in ("pirate-face.png", "pirate-back.png", "head-pirate.png", "robot.png"):
        (pack / name).write_bytes(png(name))
    cat = agent_art.catalogue(pack)
    ids = [x["id"] for x in cat["looks"]]
    assert ids[:10] == agent_art.ids(Path(tempfile.gettempdir()) / "no-such-pack")
    assert ids[10:] == ["pirate", "robot"]
    pirate = look(cat, "pirate")
    # An unknown pose is left out, and a pose with no picture is not offered.
    assert pirate == {"id": "pirate", "label": "Pirate", "posed": True, "head": "head-pirate.png",
                      "poses": {"face": "pirate-face.png", "back": "pirate-back.png"}}
    # No head of its own: the whole figure stands in.
    assert look(cat, "robot")["head"] == "robot.png"
    assert agent_art.has("robot", pack) and not agent_art.has("wizard", pack)
    assert agent_art.find("pirate-back.png", pack) == pack / "pirate-back.png"


@pytest.mark.parametrize("manifest", [
    "not json at all {",
    json.dumps(["doctor"]),
    json.dumps({"looks": "pirate"}),
])
def test_a_malformed_manifest_falls_back_to_the_defaults(pack, manifest):
    (pack / "looks.json").write_text(manifest)
    (pack / "pirate.png").write_bytes(png("p"))
    cat = agent_art.catalogue(pack)
    assert [x["id"] for x in cat["looks"]] == [x["id"] for x in agent_art.catalogue(pack.parent / "none")["looks"]]


def test_a_malformed_look_is_skipped_alone(pack):
    (pack / "looks.json").write_text(json.dumps({"looks": [
        {"id": "../evil", "label": "x"}, {"id": "Shout"}, "robot", {"id": "ghost"},
        {"id": "robot", "poses": "face"}, {"id": "cat", "label": 7},
        # A pack's word on a default it cannot draw leaves the default standing.
        {"id": "doctor", "label": "Not drawable"},
    ]}))
    (pack / "cat.png").write_bytes(png("c"))
    cat = agent_art.catalogue(pack)
    ids = [x["id"] for x in cat["looks"]]
    assert ids[10:] == ["cat"] and look(cat, "cat")["label"] == "cat"
    assert look(cat, "doctor")["label"] == "Doctor" and look(cat, "doctor")["posed"]


def test_the_version_changes_when_the_pack_does(pack):
    first = agent_art.catalogue(pack)["version"]
    assert agent_art.catalogue(pack)["version"] == first
    (pack / "avatar-2.png").write_bytes(png("one"))
    second = agent_art.catalogue(pack)["version"]
    assert second != first
    (pack / "avatar-2.png").write_bytes(png("a longer second picture"))
    third = agent_art.catalogue(pack)["version"]
    assert third != second
    (pack / "looks.json").write_text(json.dumps({"looks": [{"id": "avatar-2", "label": "Renamed"}]}))
    assert agent_art.catalogue(pack)["version"] != third


@pytest.mark.parametrize("name", [
    "../agents.py", "..", "looks.json", "/etc/passwd", "agent_art/doctor-face.png",
    "doctor-face.png/..", "DOCTOR-FACE.PNG", "doctor-walk.png", "head-wizard.png",
])
def test_only_the_files_the_list_names_are_found(pack, name):
    assert agent_art.find(name, pack) is None


# ── over HTTP ────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def served():
    cfg = Config.load()
    _, token = cfg.add_device("phone")
    cfg.save()
    with TestClient(Server(Config.load()).app) as client:
        yield client, token
    shutil.rmtree(agent_art.PACK, ignore_errors=True)


def test_the_route_serves_a_picture_to_a_header(served):
    client, token = served
    r = client.get("/agent-art", params={"name": "head-engineer.png", "v": "x"},
                   headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content == (agent_art.BUNDLED / "head-engineer.png").read_bytes()


def test_the_route_wants_the_header_not_a_token_in_the_address(served):
    client, token = served
    assert client.get("/agent-art", params={"name": "avatar-1.png"}).status_code == 401
    assert client.get("/agent-art", params={"name": "avatar-1.png", "token": token}).status_code == 401


@pytest.mark.parametrize("name", ["../agents.py", "../../config.toml", "looks.json", "%2e%2e/agents.py"])
def test_the_route_refuses_traversal(served, name):
    client, token = served
    r = client.get("/agent-art", params={"name": name}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 404


def test_the_route_serves_the_pack_in_this_home(served):
    client, token = served
    agent_art.PACK.mkdir(parents=True, exist_ok=True)
    (agent_art.PACK / "avatar-5.png").write_bytes(png("home"))
    try:
        r = client.get("/agent-art", params={"name": "avatar-5.png"},
                       headers={"Authorization": f"Bearer {token}"})
        assert r.content == png("home")
        # The pack is the daemon home's own folder, wherever that home is.
        assert agent_art.PACK == config.CONFIG_DIR / "agent-art"
    finally:
        (agent_art.PACK / "avatar-5.png").unlink()


def test_the_list_request_has_the_pack_in_this_home(served):
    """`agent.looks`, as both clients ask it: the defaults, then a look this
    home's pack adds, with a version that moves when the pack does."""
    import asyncio

    client, _ = served
    # The server the route belongs to: the one this app was made by.
    srv = next(r.endpoint.__self__ for r in client.app.routes if getattr(r, "path", "") == "/agent-art")
    before = asyncio.run(srv.h_agent_looks(None, {}))
    agent_art.PACK.mkdir(parents=True, exist_ok=True)
    try:
        (agent_art.PACK / "looks.json").write_text(json.dumps({"looks": [{"id": "pirate", "label": "Pirate"}]}))
        (agent_art.PACK / "pirate.png").write_bytes(png("arr"))
        after = asyncio.run(srv.h_agent_looks(None, {}))
        assert [x["id"] for x in after["looks"]][-1] == "pirate"
        assert [x["id"] for x in before["looks"]] == [x["id"] for x in after["looks"]][:-1]
        assert after["version"] != before["version"]
    finally:
        (agent_art.PACK / "looks.json").unlink()
        (agent_art.PACK / "pirate.png").unlink()
