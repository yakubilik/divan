"""Brand packs: another name, palette, typeface, icons and logo for Divan, kept
on the computer rather than in the code.

A brand pack is the white-label twin of a language pack (`lang.py`): a folder
of local files the clients ask for over the socket (`brand.get`, see
docs/PROTOCOL.md) and keep, so the next launch is drawn in the brand before
any socket is open. docs/BRANDING.md describes the format; a complete example
is docs/examples/brand/.

    <brand dir>/brand.json        name, tokens, fonts, icons, logo
    <brand dir>/fonts/...         .ttf / .otf / .woff2
    <brand dir>/icons/...         .svg
    <brand dir>/logo/...          .svg / .png

The brand dir is `$DIVAN_BRAND_DIR` when it is set, else `<divan home>/brand`
(`config.resolve_home`, which honours DIVAN_HOME), else the machine's shared
pack (`SHARED_DIR`) when nobody but its owner can change it, so every person's
daemon on a shared Mac wears the same brand.

A missing pack is not an error: `get` answers an empty brand, the clients keep
Divan's own look, and the absence is logged once. A pack is read leniently:
every value that is not understood is dropped on its own, with a log line,
and the rest is served. Nothing in a pack can crash the daemon, reach outside
its folder (no `..`, no absolute path, no symlink anywhere on the way) or send
a file larger than its kind's limit.

Assets travel inline, as data URIs, the way product pictures do in `chat.list`
(`projectmarks.py`): a handful of small files, no second request, no token on
a URL, and one JSON answer a phone can keep whole.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import stat
from pathlib import Path

from . import lang

log = logging.getLogger("divan.brand")

# The shared pack, used only when the home has none of its own (see lang.py).
SHARED_DIR = Path(os.environ.get("DIVAN_SHARED_BRAND_DIR", "").strip() or "/Users/Shared/divan/brand")

MANIFEST = "brand.json"
MAX_MANIFEST = 64 * 1024

# Per file, by kind, and for the whole answer. A font is the big one; an icon
# is a few hundred bytes of path, so anything near its limit is a mistake.
MAX_BYTES = {"font": 512 * 1024, "icon": 32 * 1024, "logo": 256 * 1024}
MAX_TOTAL = 2 * 1024 * 1024

MIME = {
    ".ttf": "font/ttf", ".otf": "font/otf", ".woff2": "font/woff2",
    ".svg": "image/svg+xml", ".png": "image/png",
}
EXTS = {"font": (".ttf", ".otf", ".woff2"), "icon": (".svg",), "logo": (".svg", ".png")}

# The colour tokens a pack may set: the phone's `Tokens` (app/src/tokens.ts)
# and the panel's (web/src/lib/theme.ts), which share every name but the last
# three. Anything else is dropped.
TOKENS = (
    "bg", "s1", "s2", "sLift", "line", "line2", "ink", "onInk", "ink2", "ink3",
    "amber", "amberBg", "onAmber", "amberRing", "red", "redBg", "run", "runBg", "sh",
    "scrim", "execLine", "execInk",
)
SCHEMES = ("light", "dark")
FONT_ROLES = ("ui", "mono")
LOGO_ROLES = ("mark", "favicon")
TEXT_LIMITS = {"name": 64, "short_name": 24, "tagline": 140}

_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_NUM = r"\s*(?:\d+(?:\.\d+)?|\.\d+)%?\s*"
_RGB = re.compile(rf"^rgba?\({_NUM},{_NUM},{_NUM}(?:,{_NUM})?\)$")
_ICON = re.compile(r"^[a-z0-9_]{1,48}$")
_WEIGHT = re.compile(r"^[1-9]00$")
# What an SVG drawn as an icon or a logo has no business holding.
_SVG_BAD = re.compile(r"<script|<foreignObject|javascript:|\bon[a-z]+\s*=|<!ENTITY|xlink:href\s*=\s*['\"](?!#)"
                      r"|\bhref\s*=\s*['\"](?!#)", re.I)

EMPTY = {"version": "", "brand": {}, "assets": {}}

_cache: dict[str, tuple[tuple, dict]] = {}
_told: set[str] = set()


def valid_colour(v: object) -> bool:
    """A colour every client can draw: `#rgb`, `#rgba`, `#rrggbb`,
    `#rrggbbaa`, `rgb(...)` or `rgba(...)`. Names and functions beyond those
    are refused, so a value means the same on a phone and in a browser."""
    return isinstance(v, str) and len(v) <= 64 and bool(_HEX.match(v) or _RGB.match(v))


def brand_dir() -> Path:
    """Where the pack is: $DIVAN_BRAND_DIR, else <divan home>/brand, else the
    machine's shared pack (SHARED_DIR) when it can be trusted."""
    env = os.environ.get("DIVAN_BRAND_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    try:
        from .config import resolve_home
        home = resolve_home() / "brand"
    except ImportError:
        h = os.environ.get("DIVAN_HOME", "").strip()
        home = (Path(h).expanduser() if h else Path.home() / ".divan") / "brand"
    if not home.is_dir() and SHARED_DIR.is_dir() and lang.shared_ok(SHARED_DIR):
        return SHARED_DIR
    return home


def inside(root: Path, rel: object) -> Path | None:
    """The file `rel` names inside `root`, or None when it is not a plain
    relative path to a regular file there: absolute, `..`, a backslash, or a
    symlink at any step (the pack folder itself included) all fail."""
    if not isinstance(rel, str) or not rel or len(rel) > 200 or "\\" in rel or "\x00" in rel:
        return None
    parts = rel.split("/")
    if rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
        return None
    try:
        if root.is_symlink():
            return None
        here = root
        for p in parts:
            here = here / p
            st = here.lstat()
            if stat.S_ISLNK(st.st_mode):
                return None
        if not stat.S_ISREG(st.st_mode):
            return None
        real = here.resolve()
        if root.resolve() not in real.parents:
            return None
    except OSError:
        return None
    return here


def _signature(root: Path) -> tuple:
    """What the cached answer was read from: every file's name, size and
    mtime. A changed asset is a changed pack without a daemon restart."""
    out = []
    try:
        for dirpath, dirs, files in os.walk(root):
            dirs.sort()
            for n in sorted(files):
                p = Path(dirpath) / n
                try:
                    st = p.lstat()
                except OSError:
                    continue
                out.append((str(p.relative_to(root)), st.st_size, st.st_mtime_ns))
    except OSError:
        return ()
    return tuple(out)


def get(have: str | None = None) -> dict:
    """`brand.get`: `{version, brand, assets}`, or the empty answer when there
    is no pack. `have` is the version the client already holds; when it is
    still current the answer is empty too, and the client keeps what it has."""
    root = brand_dir()
    key = str(root)
    if not (root / MANIFEST).is_file():
        _tell(key + ":missing", "no brand pack in %s: Divan's own look", root)
        return dict(EMPTY)
    sig = _signature(root)
    hit = _cache.get(key)
    if hit and hit[0] == sig:
        answer = hit[1]
    else:
        answer = _load(root)
        _cache[key] = (sig, answer)
    if have and answer["version"] and have == answer["version"]:
        return {"version": answer["version"], "brand": {}, "assets": {}}
    return answer


def _load(root: Path) -> dict:
    where = str(root)
    path = inside(root, MANIFEST)
    if path is None:
        _drop(where, "brand.json is not a plain file in %s", root)
        return dict(EMPTY)
    try:
        if path.stat().st_size > MAX_MANIFEST:
            _drop(where, "brand.json over %d bytes, ignored", MAX_MANIFEST)
            return dict(EMPTY)
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        _drop(where, "brand.json unreadable: %s", e)
        return dict(EMPTY)
    if not isinstance(raw, dict):
        _drop(where, "brand.json is not a JSON object")
        return dict(EMPTY)

    brand: dict = {}
    assets: dict[str, str] = {}
    total = 0
    digest = hashlib.sha256()
    # A file named twice (one typeface for every weight) is sent once.
    seen: dict[tuple[str, str], str] = {}

    for k, limit in TEXT_LIMITS.items():
        v = raw.get(k)
        if v is None:
            continue
        if isinstance(v, str) and v.strip() and len(v) <= limit and v.isprintable():
            brand[k] = v.strip()
        else:
            _drop(where, "brand %s dropped: a line of up to %d printable characters", k, limit)

    tokens = raw.get("tokens")
    if tokens is not None:
        if not isinstance(tokens, dict):
            _drop(where, "brand tokens dropped: not an object of light and dark")
            tokens = {}
        out: dict[str, dict[str, str]] = {}
        for scheme, values in tokens.items():
            if scheme not in SCHEMES or not isinstance(values, dict):
                _drop(where, "brand tokens.%s dropped: only light and dark, each an object", scheme)
                continue
            kept = {}
            for name, value in values.items():
                if name not in TOKENS:
                    _drop(where, "brand token %s.%s dropped: not a token Divan has", scheme, name)
                elif not valid_colour(value):
                    _drop(where, "brand token %s.%s dropped: %r is not a colour", scheme, name, value)
                else:
                    kept[name] = value
            if kept:
                out[scheme] = kept
        if out:
            brand["tokens"] = out

    def asset(kind: str, name: str, rel: object) -> str | None:
        nonlocal total
        label = f"{kind} {name}"
        p = inside(root, rel)
        if p is None:
            _drop(where, "brand %s dropped: %r is not a file inside the pack", label, rel)
            return None
        if (kind, str(rel)) in seen:
            return seen[(kind, str(rel))]
        ext = p.suffix.lower()
        if ext not in EXTS[kind]:
            _drop(where, "brand %s dropped: %s files only", label, "/".join(EXTS[kind]))
            return None
        try:
            size = p.stat().st_size
            if size > MAX_BYTES[kind]:
                _drop(where, "brand %s dropped: %d bytes, the limit is %d", label, size, MAX_BYTES[kind])
                return None
            if total + size > MAX_TOTAL:
                _drop(where, "brand %s dropped: the pack is over %d bytes", label, MAX_TOTAL)
                return None
            data = p.read_bytes()
        except OSError as e:
            _drop(where, "brand %s dropped: %s", label, e)
            return None
        if ext == ".svg":
            text = data.decode("utf-8", "replace")
            if "<svg" not in text or _SVG_BAD.search(text):
                _drop(where, "brand %s dropped: not a plain SVG (no script, link or entity)", label)
                return None
        if ext == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            _drop(where, "brand %s dropped: not a PNG", label)
            return None
        total += size
        ref = f"{kind}:{name}"
        digest.update(ref.encode() + b"\0" + data)
        assets[ref] = f"data:{MIME[ext]};base64," + base64.b64encode(data).decode("ascii")
        seen[(kind, str(rel))] = ref
        return ref

    fonts = raw.get("fonts")
    if fonts is not None:
        out = {}
        for role, weights in (fonts.items() if isinstance(fonts, dict) else []):
            if role not in FONT_ROLES or not isinstance(weights, dict):
                _drop(where, "brand fonts.%s dropped: roles are ui and mono, each {weight: file}", role)
                continue
            kept = {}
            for w, rel in weights.items():
                if not _WEIGHT.match(str(w)):
                    _drop(where, "brand font %s.%s dropped: a weight is 100 to 900", role, w)
                    continue
                ref = asset("font", f"{role}-{w}", rel)
                if ref:
                    kept[str(w)] = ref
            if kept:
                out[role] = kept
        if not isinstance(fonts, dict):
            _drop(where, "brand fonts dropped: not an object")
        if out:
            brand["fonts"] = out

    icons = raw.get("icons")
    if icons is not None:
        out = {}
        for name, rel in (icons.items() if isinstance(icons, dict) else []):
            if not _ICON.match(str(name)):
                _drop(where, "brand icon %r dropped: names are lower case letters, digits and _", name)
                continue
            ref = asset("icon", name, rel)
            if ref:
                out[name] = ref
        if not isinstance(icons, dict):
            _drop(where, "brand icons dropped: not an object")
        if out:
            brand["icons"] = out

    logo = raw.get("logo")
    if logo is not None:
        out = {}
        for role, rel in (logo.items() if isinstance(logo, dict) else []):
            if role not in LOGO_ROLES:
                _drop(where, "brand logo.%s dropped: roles are mark and favicon", role)
                continue
            ref = asset("logo", role, rel)
            if ref:
                out[role] = ref
        if not isinstance(logo, dict):
            _drop(where, "brand logo dropped: not an object")
        if out:
            brand["logo"] = out

    for k in raw:
        if k not in (*TEXT_LIMITS, "tokens", "fonts", "icons", "logo", "$schema", "about"):
            _drop(where, "brand %s dropped: not a field of brand.json", k)

    if not brand:
        return dict(EMPTY)
    digest.update(json.dumps(brand, sort_keys=True).encode())
    log.info("brand pack %s: %s, %d asset(s)", root, brand.get("name", "(no name)"), len(assets))
    return {"version": digest.hexdigest()[:16], "brand": brand, "assets": assets}


def reset() -> None:
    """Forget what was read (tests that point DIVAN_BRAND_DIR somewhere else)."""
    _cache.clear()
    _told.clear()


def _tell(key: str, msg: str, *args) -> None:
    if key not in _told:
        _told.add(key)
        log.info(msg, *args)


def _drop(where: str, msg: str, *args) -> None:
    """A value of the pack left out. Said once per pack and message, so a
    client asking on every connect does not fill the log."""
    try:
        line = msg % args
    except TypeError:
        line = msg
    _tell(f"{where}:{line}", "%s", line)
