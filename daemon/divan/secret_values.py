"""The values of Divan's own keychain items, blanked wherever they turn up.

`security.redact` finds a secret by its shape (`secrets.FAMILIES`). A plain
password has none: on the incident that started this, an agent piped a sudo
password and a value into `sudo -S … secret put`, sudo had its credentials
cached and never read the first line, the password was stored as part of the
value, and a later check printed it in a tool result — into the events table
and onto the phone.

So the daemon also keeps, in memory only, the current values of the
`rac-secret-` items it may hand out or hand to sudo:

- the item `sudo_secret` names (askpass.py);
- every item a chat has shared: at start-up the `[secret-share …]` tokens
  already in the events table (`DB.shared_services`), so a restart does not
  forget a share that `secret.copy` still hands out;
- every `rac-secret-` item a chat names from then on: a `[secret-share …]`
  token, the token `divan secret put` prints, a command that reads or writes one.

An item named in a chat event is read again every time it is named, before
that event is stored or sent (`ChatSession.emit`, `to_read`): a `divan secret
put` that overwrites a watched item prints its token, and the new value is
known before the next event. Streamed text (`text.delta`, `thinking.delta`)
reads only items it names for the first time; the finished message reads again.

Every exact occurrence of such a value, six characters or longer, is blanked
before an event is stored (`DB.append_event`), in what is stored on the chat
row (its title, last preview and recap), before anything is broadcast or
answered to a client (`Server.broadcast`, `Server.send_to`; the answer to
`secret.copy` is the one exception, as handing the value out is what it is
for), in push text, and by `security.redact`, which the providers run over
tool results and assistant text. Shorter values are left alone: they would
blank ordinary words.

Streamed text is sent in pieces, and a value could be cut across two of them.
`Stream` holds back the end of what was streamed while it could still be the
start of a known value, so the pieces a client puts together never hold one
whole; what is held is sent when the stream ends (the message itself, or the
next stored event).

Reading never asks the person anything. The values are read the way
`secret.copy` reads one (`secret_share.lookup`: `/usr/bin/security -g`), and
only `rac-secret-` items are read; those are written by `security` itself
(`divan secret put`, `secrets.Keychain`), which trusts `security` to read them
back without a dialog. An item `security` could not read (refused, or no
answer in time) is not asked for again for an hour, so an item that does want
a dialog does not raise one every few minutes. An item that is not there at
all is no such case: it is read again the next time it is named, and on every
periodic refresh, so one created after it was first named is followed. The
watched items are read again every few minutes (`REFRESH_S`) so a changed value
is followed even when nothing names it.

What this does not cover: the provider CLI's own transcript (Claude Code's
`~/.claude/projects/*.jsonl`, Codex's sessions) is written by the CLI, outside
the daemon, and still holds whatever the tool printed. The person's own
terminal (the Terminal screen, `term.py`) is blanked piece by piece as it is
sent, with no holding back, so a value cut across two of its pieces is not
caught there. A value the daemon does not know yet (an item not named in any
chat since the start, not shared and not the sudo item) is not blanked.

Nothing in this module logs a value.
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Callable

MIN_LEN = 6
BLANK = "••••••"
REFRESH_S = 300
FAIL_BACKOFF_S = 3600
MAX_WATCHED = 256
#: Former values kept per item after it changes: a copy of the old one can
#: still be printed (a file, a config written from it).
MAX_FORMER = 3

#: What a reader returns for an item the keychain does not have (as opposed to
#: None, an item it could not read).
MISSING = object()

#: Events whose text a client puts together piece by piece.
STREAMED = ("text.delta", "thinking.delta")

_SERVICE = re.compile(r"rac-secret-[a-z0-9][a-z0-9-]{1,80}")

_lock = threading.Lock()
_watched: set[str] = set()
_values: dict[str, str] = {}
_former: dict[str, list[str]] = {}
_failed: dict[str, float] = {}
_pattern: re.Pattern | None = None
_needles: tuple[str, ...] = ()
_last_refresh = 0.0


def _rebuild() -> None:
    global _pattern, _needles
    needles: set[str] = set()
    for v in [*_values.values(), *(f for former in _former.values() for f in former)]:
        if len(v) < MIN_LEN:
            continue
        needles.add(v)
        # The same value inside JSON text: a tool result that is a JSON document.
        escaped = json.dumps(v, ensure_ascii=False)[1:-1]
        if escaped != v:
            needles.add(escaped)
    ordered = tuple(sorted(needles, key=len, reverse=True))
    _pattern = re.compile("|".join(re.escape(n) for n in ordered)) if ordered else None
    _needles = ordered


def set_value(service: str, value: str | None) -> None:
    """Remember (or, with None, forget) the value of `service`."""
    with _lock:
        if value:
            _values[service] = value
        else:
            _values.pop(service, None)
        _rebuild()


def clear() -> None:
    """Forget everything: watched items, values and failures. For tests."""
    global _last_refresh
    with _lock:
        _watched.clear()
        _values.clear()
        _former.clear()
        _failed.clear()
        _last_refresh = 0.0
        _rebuild()


def watch(service: str) -> bool:
    """Keep `service`'s value from now on. True if it was not watched before."""
    if not _SERVICE.fullmatch(service or ""):
        return False
    with _lock:
        if service in _watched or len(_watched) >= MAX_WATCHED:
            return False
        _watched.add(service)
        return True


def watched() -> set[str]:
    with _lock:
        return set(_watched)


def services_in(obj) -> set[str]:
    """The `rac-secret-` items named anywhere in the strings of `obj`."""
    found: set[str] = set()

    def walk(o) -> None:
        if isinstance(o, str):
            if "rac-secret-" in o:
                found.update(_SERVICE.findall(o))
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
    walk(obj)
    return found


def watch_in(obj) -> set[str]:
    """Watch every item named in `obj`; return the ones that are new."""
    return {s for s in services_in(obj) if watch(s)}


def to_read(obj, streamed: bool = False) -> set[str]:
    """The items to read before `obj` (an event's payload) is stored or sent.

    Every item it names is watched from now on, and every one it names is
    read again: naming an item is what happens around a change to it (the
    token `divan secret put` prints, a share, a command that writes one).
    Streamed text, sent many times a second, reads only the ones it names
    for the first time."""
    named = services_in(obj)
    new = {s for s in named if watch(s)}
    if streamed:
        return new
    with _lock:
        return {s for s in named if s in _watched}


def seed(services) -> set[str]:
    """Watch `services` (the items chats shared before a restart); return the new ones."""
    return {s for s in services if watch(s)}


def _read(service: str):
    from . import secret_share
    value, missing = secret_share.lookup(service)
    return MISSING if missing else value


def refresh(services=None, reader: Callable[[str], object] | None = None,
            now: float | None = None) -> None:
    """Read the watched items (or just `services`) again. Blocking: run it in a thread.

    `reader` returns the value, MISSING for an item the keychain does not
    have, or None for one it could not read; only the last is not asked for
    again for FAIL_BACKOFF_S. A value already known is kept when its item is
    gone or unreadable, and a changed one is kept beside the new one (up to
    MAX_FORMER of them): it may still be printed somewhere."""
    global _last_refresh
    reader = reader or _read
    t = time.time() if now is None else now
    with _lock:
        todo = [s for s in (services if services is not None else _watched)
                if s in _watched and t - _failed.get(s, -FAIL_BACKOFF_S) >= FAIL_BACKOFF_S]
        if services is None:
            _last_refresh = t
    for service in todo:
        try:
            value = reader(service)
        except Exception:
            value = None
        with _lock:
            if value is MISSING:
                _failed.pop(service, None)
                continue
            if not isinstance(value, str):
                # Could not be read without asking: not asked again soon.
                _failed[service] = t
                continue
            _failed.pop(service, None)
            before = _values.get(service)
            if before != value:
                if before:
                    former = [f for f in _former.get(service, []) if f != value]
                    _former[service] = [before, *former][:MAX_FORMER]
                _values[service] = value
                _rebuild()


def due(now: float | None = None) -> bool:
    """Whether a periodic refresh is due."""
    return (time.time() if now is None else now) - _last_refresh >= REFRESH_S and bool(_watched)


def scrub(text: str) -> str:
    """`text` with every known value blanked."""
    p = _pattern
    if p is None or not text or not isinstance(text, str):
        return text
    return p.sub(BLANK, text)


def scrub_obj(obj):
    """`obj` (a payload: dicts, lists, strings) with every known value blanked
    in its strings. The same object when there is nothing to blank."""
    if _pattern is None:
        return obj
    if isinstance(obj, str):
        return scrub(obj)
    if isinstance(obj, dict):
        return {k: scrub_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub_obj(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(scrub_obj(v) for v in obj)
    return obj


def _held(text: str, needles: tuple[str, ...]) -> int:
    """How many characters at the end of `text` could be the start of a
    known value: the longest end of it that some value begins with."""
    best = 0
    n = len(text)
    for needle in needles:
        if len(needle) - 1 <= best:
            continue
        # Only starts that would make a longer hold than the one found.
        i = text.find(needle[0], max(0, n - len(needle) + 1))
        while i != -1 and n - i > best:
            if needle.startswith(text[i:]):
                best = n - i
                break
            i = text.find(needle[0], i + 1)
    return best


def split(text: str) -> tuple[str, str]:
    """`text`, streamed so far and not sent, as (what can be sent now,
    blanked; what to hold until more comes). What is held is the end that
    could still grow into a known value; a value found whole across the cut
    is held whole."""
    needles, pattern = _needles, _pattern
    if not needles or pattern is None or not text:
        return scrub(text), ""
    cut = len(text) - _held(text, needles)
    for m in pattern.finditer(text):
        if m.start() >= cut:
            break
        if m.end() > cut:
            cut = m.start()
            break
    return scrub(text[:cut]), text[cut:]


class Stream:
    """The streamed text of one provider, held back where it could be the
    start of a known value (`split`). One per provider: a client puts each
    kind of piece together on its own, the answer by its `segment`."""

    def __init__(self):
        # kind -> (the last piece's payload, the raw text held back)
        self._held: dict[str, tuple[dict, str]] = {}

    def pending(self, kind: str, data: dict) -> str:
        """The text held for `kind` with this piece added: what to look for
        item names in before the piece goes through `feed`."""
        if data.get("reset"):
            self._held.pop(kind, None)
            return str(data.get("text") or "")
        held = self._held.get(kind)
        same = held is not None and held[0].get("segment") == data.get("segment")
        return (held[1] if same else "") + str(data.get("text") or "")

    def feed(self, kind: str, data: dict) -> tuple[list[tuple[str, dict]], dict | None]:
        """(pieces to send first, this piece to send or None). The first are
        what was held for an earlier segment, which has ended."""
        first: list[tuple[str, dict]] = []
        reset = bool(data.get("reset"))
        if reset:
            self._held.pop(kind, None)
            held = None
        else:
            held = self._held.get(kind)
            if held is not None and held[0].get("segment") != data.get("segment"):
                first = self.flush(kind)
                held = None
        raw = (held[1] if held else "") + str(data.get("text") or "")
        self._held.pop(kind, None)
        send, keep = split(raw)
        if keep:
            held_data = {k: v for k, v in data.items() if k != "reset"} if reset else data
            self._held[kind] = (held_data, keep)
        return first, ({**data, "text": send} if (send or reset) else None)

    def flush(self, kind: str | None = None) -> list[tuple[str, dict]]:
        """What is held (of `kind`, or of every kind), to send now: the stream
        it belongs to has ended."""
        out = []
        for k in [k for k in self._held if kind is None or k == kind]:
            data, raw = self._held.pop(k)
            text = scrub(raw)
            if text:
                out.append((k, {**data, "text": text}))
        return out
