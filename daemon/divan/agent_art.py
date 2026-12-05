"""The pictures an agent is drawn with, for the panel and the phone alike
(docs/AGENT-ART.md).

The defaults ship beside this file (`agent_art/`, with `looks.json` naming
them). A pack in this daemon's home (`<DIVAN_HOME>/agent-art/`) is the owner's
and no update touches it: a file there with a default's name replaces that one
picture, and its own `looks.json` adds looks. It is read again on every ask, so
a picture dropped in shows up without a restart, and the version that comes
with the list changes with it, which is what lets a client cache by it.

Whatever is wrong in a pack — a manifest that is not JSON, a look with no
picture, a file that is not a PNG — is left out and the default stands. The
roster must always be able to draw somebody.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .config import CONFIG_DIR

BUNDLED = Path(__file__).parent / "agent_art"
PACK = CONFIG_DIR / "agent-art"
MANIFEST = "looks.json"
# The poses a client draws, by what the agent is doing: `face` at rest,
# `front` thinking, `back` at the desk while a routine runs, `walk-front`
# coming over with news. A look drawn in one picture has only `face`.
POSES = ("face", "front", "back", "walk-front")
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_FILE = re.compile(r"[a-z0-9][a-z0-9-]{0,90}\.png")
_PNG = b"\x89PNG\r\n\x1a\n"
MAX_BYTES = 4 << 20


def _png(path: Path) -> bool:
    """A picture this can hand out: a real file (not a link out of the
    folder), small enough, and a PNG by its first bytes."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return False
        with path.open("rb") as f:
            return f.read(8) == _PNG
    except OSError:
        return False


def _manifest(folder: Path) -> list[dict]:
    """The looks a folder's manifest names, each one checked. A manifest that
    cannot be read names none; a look that is malformed is skipped alone."""
    try:
        raw = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = raw.get("looks") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        lid, label, poses = item.get("id"), item.get("label"), item.get("poses") or []
        if not isinstance(lid, str) or not _ID.fullmatch(lid):
            continue
        if not isinstance(poses, list) or not all(isinstance(p, str) for p in poses):
            continue
        label = " ".join(label.split())[:40] if isinstance(label, str) else ""
        out.append({"id": lid, "label": label or lid, "poses": [p for p in POSES if p in poses]})
    return out


def _resolve(look: dict, pack: Path) -> tuple[dict, dict[str, Path]] | None:
    """A look with every picture it can be drawn with, each from the pack when
    the pack has a good copy and from the defaults otherwise; None when it has
    no picture to stand in."""
    files: dict[str, Path] = {}

    def find(name: str) -> str | None:
        for folder in (pack, BUNDLED):
            if _png(folder / name):
                files[name] = folder / name
                return name
        return None

    lid = look["id"]
    names = {p: f"{lid}-{p}.png" for p in look["poses"]} if look["poses"] else {"face": f"{lid}.png"}
    poses = {p: n for p, n in names.items() if find(n)}
    if "face" not in poses:
        return None
    head = find(f"head-{lid}.png") or poses["face"]
    return {"id": lid, "label": look["label"], "posed": len(poses) > 1, "head": head, "poses": poses}, files


def _read(pack: Path) -> tuple[list[dict], dict[str, Path]]:
    defaults = {x["id"]: x for x in _manifest(BUNDLED)}
    own = {x["id"]: x for x in _manifest(pack)}
    looks: list[dict] = []
    files: dict[str, Path] = {}
    for lid in [*defaults, *(i for i in own if i not in defaults)]:
        # The pack's own word on a look first; where that cannot be drawn,
        # the default of the same name, which can.
        for cand in (own.get(lid), defaults.get(lid)):
            got = cand and _resolve(cand, pack)
            if got:
                looks.append(got[0])
                files.update(got[1])
                break
    return looks, files


def catalogue(pack: Path | None = None) -> dict:
    """`{version, looks}`: every look, in the order a new agent is given one.
    Each is `{id, label, posed, head, poses: {pose: file}}`; `version` changes
    whenever a picture or the manifest in the pack does."""
    pack = PACK if pack is None else pack
    looks, files = _read(pack)
    h = hashlib.sha1()
    for name in sorted(files):
        try:
            st = files[name].stat()
        except OSError:
            continue
        h.update(f"{name}\0{files[name].parent == pack}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
    try:
        h.update((pack / MANIFEST).read_bytes())
    except OSError:
        pass
    h.update(json.dumps(looks, sort_keys=True).encode())
    return {"version": h.hexdigest()[:16], "looks": looks}


def ids(pack: Path | None = None) -> list[str]:
    return [x["id"] for x in _read(PACK if pack is None else pack)[0]]


def has(look: str | None, pack: Path | None = None) -> bool:
    return bool(look) and look in ids(pack)


def find(name: str, pack: Path | None = None) -> Path | None:
    """The file to send for `name`: only a plain file name, and only one the
    catalogue hands out. Anything else — a path, `..`, a name no look uses —
    is None."""
    if not isinstance(name, str) or not _FILE.fullmatch(name):
        return None
    return _read(PACK if pack is None else pack)[1].get(name)
