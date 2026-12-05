"""Brand packs (divan/brand.py) and the `brand.get` request that hands them out.

Every pack here is written into the test's own temporary folder, or is the
example pack in docs/examples/brand read in place; DIVAN_HOME and
DIVAN_BRAND_DIR point at temporary folders, so nothing of the real home or the
machine's shared folder is read.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from divan import brand
from divan.server import Server

EXAMPLE = Path(__file__).resolve().parents[2] / "docs" / "examples" / "brand"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="currentColor" d="M1 1h22v22H1z"/></svg>'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("DIVAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DIVAN_BRAND_DIR", str(tmp_path / "brand"))
    monkeypatch.setattr(brand, "SHARED_DIR", tmp_path / "no-shared")
    brand.reset()
    yield
    brand.reset()


def write_pack(root: Path, manifest: dict, files: dict[str, bytes | str] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "brand.json").write_text(json.dumps(manifest))
    for rel, data in (files or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)
    return root


def ask(have: str | None = None) -> dict:
    return asyncio.run(Server.h_brand_get(None, None, {"have": have} if have else {}))


def test_the_example_pack_is_served_whole(monkeypatch):
    monkeypatch.setenv("DIVAN_BRAND_DIR", str(EXAMPLE))
    got = ask()
    b = got["brand"]
    assert b["name"] == "Harbor" and b["short_name"] == "Harbor" and b["tagline"]
    assert b["tokens"]["light"]["amber"] == "#1f6feb" and b["tokens"]["dark"]["bg"] == "#0d1520"
    assert set(b["fonts"]["ui"]) == {"400", "500", "600", "700"}
    assert set(b["icons"]) == {"search", "check"} and set(b["logo"]) == {"mark", "favicon"}
    refs = {*b["fonts"]["ui"].values(), *b["icons"].values(), *b["logo"].values()}
    assert refs == set(got["assets"]), "every ref is an asset and every asset is referenced"
    font = got["assets"][b["fonts"]["ui"]["400"]]
    assert font.startswith("data:font/ttf;base64,")
    assert base64.b64decode(font.split(",", 1)[1]) == (EXAMPLE / "fonts" / "Poppins-SemiBold.ttf").read_bytes()
    assert len(set(b["fonts"]["ui"].values())) == 1, "one file for four weights is sent once"
    assert got["assets"]["icon:search"].startswith("data:image/svg+xml;base64,")
    assert len(got["version"]) == 16
    # The version a client already holds: nothing to send again.
    assert ask(got["version"]) == {"version": got["version"], "brand": {}, "assets": {}}
    assert ask("stale")["brand"] == b


def test_no_pack_is_the_empty_answer_and_logged_once(caplog):
    caplog.set_level("INFO", logger="divan.brand")
    assert ask() == {"version": "", "brand": {}, "assets": {}}
    assert ask() == {"version": "", "brand": {}, "assets": {}}
    assert sum("no brand pack" in r.message for r in caplog.records) == 1


def test_the_dir_is_the_env_then_the_home_then_the_shared_one(monkeypatch, tmp_path):
    shared = tmp_path / "shared" / "brand"
    write_pack(shared, {"name": "Shared"})
    for p in (shared.parent, shared):
        p.chmod(0o755)
    (shared / "brand.json").chmod(0o644)
    monkeypatch.setattr(brand, "SHARED_DIR", shared)

    assert brand.brand_dir() == tmp_path / "brand"
    monkeypatch.delenv("DIVAN_BRAND_DIR")
    if hasattr(os, "getuid"):
        assert brand.brand_dir() == shared, "a home without a pack reads the machine's shared one"
        assert ask()["brand"]["name"] == "Shared"
        shared.parent.chmod(0o777)
        assert brand.brand_dir() == tmp_path / "home" / "brand", "a folder anybody can write to is not read"
        assert ask() == {"version": "", "brand": {}, "assets": {}}
        shared.parent.chmod(0o755)
    write_pack(tmp_path / "home" / "brand", {"name": "Mine"})
    assert brand.brand_dir() == tmp_path / "home" / "brand", "a pack of its own comes first"
    brand.reset()
    assert ask()["brand"]["name"] == "Mine"


def test_invalid_values_are_dropped_one_by_one(tmp_path, caplog):
    caplog.set_level("INFO", logger="divan.brand")
    write_pack(tmp_path / "brand", {
        "name": "Ok", "short_name": "x" * 80, "tagline": 12, "colour": "red",
        "tokens": {
            "light": {"amber": "#123456", "bogus": "#000000", "ink": "red", "bg": "#12", "s1": "rgba(1,2,3,0.5)",
                      "s2": "url(javascript:x)", "line": "#ffffffff"},
            "dark": "nope", "sepia": {"bg": "#000"},
        },
        "fonts": {"ui": {"400": "fonts/a.ttf", "450": "fonts/a.ttf", "700": "fonts/a.exe"}, "serif": {"400": "fonts/a.ttf"}},
        "icons": {"search": "icons/search.svg", "Bad Name": "icons/search.svg", "evil": "icons/evil.svg",
                  "check": "icons/missing.svg"},
        "logo": {"mark": "logo/mark.png", "banner": "logo/mark.png", "favicon": "logo/fake.png"},
    }, {
        "fonts/a.ttf": b"\0\1\0\0font", "fonts/a.exe": b"MZ",
        "icons/search.svg": SVG, "icons/evil.svg": '<svg onload="alert(1)"><script>x</script></svg>',
        "logo/mark.png": b"\x89PNG\r\n\x1a\n" + b"\0" * 16, "logo/fake.png": b"GIF89a",
    })
    got = ask()
    b = got["brand"]
    assert b["name"] == "Ok" and "short_name" not in b and "tagline" not in b
    assert b["tokens"] == {"light": {"amber": "#123456", "s1": "rgba(1,2,3,0.5)", "line": "#ffffffff"}}
    assert b["fonts"] == {"ui": {"400": "font:ui-400"}}
    assert b["icons"] == {"search": "icon:search"}
    assert b["logo"] == {"mark": "logo:mark"}
    assert set(got["assets"]) == {"font:ui-400", "icon:search", "logo:mark"}
    said = " ".join(r.message for r in caplog.records)
    for what in ("short_name", "light.bogus", "light.ink", "tokens.dark", "font ui.450", "fonts.serif",
                 "icon evil", "logo.banner", "logo favicon", "colour"):
        assert what in said, what


def test_a_broken_manifest_is_no_brand_and_no_crash(tmp_path):
    root = tmp_path / "brand"
    root.mkdir()
    for text in ("{not json", "[1, 2]", '"a string"', json.dumps({"name": ""}), "x" * (brand.MAX_MANIFEST + 1)):
        (root / "brand.json").write_text(text)
        brand.reset()
        assert ask() == {"version": "", "brand": {}, "assets": {}}


def test_paths_never_leave_the_pack(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.svg").write_text(SVG)
    (outside / "f.ttf").write_bytes(b"\0\1\0\0")
    root = write_pack(tmp_path / "brand", {
        "name": "Escape",
        "icons": {"dots": "../outside/x.svg", "abs": str(outside / "x.svg"), "link": "icons/link.svg",
                  "dirlink": "linked/x.svg", "back": "icons\\..\\..\\outside\\x.svg", "dot": "./icons/ok.svg",
                  "ok": "icons/ok.svg"},
        "fonts": {"ui": {"400": "fonts/../../outside/f.ttf"}},
        "logo": {"mark": "/etc/hosts"},
    }, {"icons/ok.svg": SVG})
    (root / "icons" / "link.svg").symlink_to(outside / "x.svg")
    (root / "linked").symlink_to(outside, target_is_directory=True)
    got = ask()
    assert got["brand"] == {"name": "Escape", "icons": {"ok": "icon:ok"}}
    assert set(got["assets"]) == {"icon:ok"}
    assert brand.inside(root, "icons/ok.svg") == root / "icons" / "ok.svg"
    for rel in ("../outside/x.svg", "icons/link.svg", "linked/x.svg", "icons", "", None, "/etc/hosts"):
        assert brand.inside(root, rel) is None, rel


def test_a_pack_folder_that_is_itself_a_symlink_is_not_followed(tmp_path, monkeypatch):
    real = write_pack(tmp_path / "real", {"name": "Real", "icons": {"ok": "icons/ok.svg"}}, {"icons/ok.svg": SVG})
    (tmp_path / "via").symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("DIVAN_BRAND_DIR", str(tmp_path / "via"))
    assert ask()["brand"] == {}


def test_sizes_are_capped(tmp_path, monkeypatch):
    monkeypatch.setitem(brand.MAX_BYTES, "font", 100)
    monkeypatch.setattr(brand, "MAX_TOTAL", 150)
    write_pack(tmp_path / "brand", {
        "name": "Big",
        "fonts": {"ui": {"400": "fonts/big.ttf", "500": "fonts/small.ttf"}, "mono": {"400": "fonts/small2.ttf"}},
    }, {"fonts/big.ttf": b"\0" * 101, "fonts/small.ttf": b"\0" * 90, "fonts/small2.ttf": b"\1" * 90})
    b = ask()["brand"]
    assert b["fonts"] == {"ui": {"500": "font:ui-500"}}, "over its own limit, then over the pack's"


def test_a_changed_pack_is_read_again(tmp_path):
    root = write_pack(tmp_path / "brand", {"name": "One"})
    first = ask()
    assert first["brand"]["name"] == "One"
    write_pack(root, {"name": "Two, longer"})
    second = ask()
    assert second["brand"]["name"] == "Two, longer" and second["version"] != first["version"]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks")
def test_the_example_pack_copied_into_a_home_is_found(tmp_path, monkeypatch):
    monkeypatch.delenv("DIVAN_BRAND_DIR")
    shutil.copytree(EXAMPLE, tmp_path / "home" / "brand")
    assert ask()["brand"]["name"] == "Harbor"
