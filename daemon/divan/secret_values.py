"""The values of Divan's own keychain items, blanked wherever they turn up.

`security.redact` finds a secret by its shape (`secrets.FAMILIES`). A plain
password has none: on the incident that started this, an agent piped a sudo
password and a value into `sudo -S … secret put`, sudo had its credentials
cached and never read the first line, the password was stored as part of the
value, and a later check printed it in a tool result — into the events table
and onto the phone.

So the daemon also keeps, in memory only, the current values of the
`rac-secret-` items it may hand out or hand to sudo:

- the item `sudo_secret` names (askpass.py), and
- every `rac-secret-` item a chat mentions: a `[secret-share …]` token, the
  token `divan secret put` prints, a command that reads one.

Every exact occurrence of such a value, six characters or longer, is blanked
before an event is stored (`DB.append_event`), before anything is broadcast to
a client (`Server.broadcast`), in push text, and by `security.redact`, which
the providers run over tool results and assistant text. Shorter values are
left alone: they would blank ordinary words.

Reading never asks the person anything. The values are read the way
`secret.copy` reads one (`secret_share.read`: `/usr/bin/security -g`), and only
`rac-secret-` items are read; those are written by `security` itself (`divan
secret put`, `secrets.Keychain`), which trusts `security` to read them back
without a dialog. An item that cannot be read is not asked for again for an
hour, so an item that does want a dialog does not raise one every few minutes.
They are read again every few minutes (`REFRESH_S`) so a changed value is
followed.

What this does not cover: the provider CLI's own transcript (Claude Code's
`~/.claude/projects/*.jsonl`, Codex's sessions) is written by the CLI, outside
the daemon, and still holds whatever the tool printed; and a value split
across two streamed `text.delta` chunks is not caught in the chunks (the
finished `message.assistant`, which is what is stored, is).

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

_SERVICE = re.compile(r"rac-secret-[a-z0-9][a-z0-9-]{1,80}")

_lock = threading.Lock()
_watched: set[str] = set()
_values: dict[str, str] = {}
_failed: dict[str, float] = {}
_pattern: re.Pattern | None = None
_last_refresh = 0.0


def _rebuild() -> None:
    global _pattern
    needles: set[str] = set()
    for v in _values.values():
        if len(v) < MIN_LEN:
            continue
        needles.add(v)
        # The same value inside JSON text: a tool result that is a JSON document.
        escaped = json.dumps(v, ensure_ascii=False)[1:-1]
        if escaped != v:
            needles.add(escaped)
    _pattern = (re.compile("|".join(re.escape(n) for n in sorted(needles, key=len, reverse=True)))
                if needles else None)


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


def refresh(services=None, reader: Callable[[str], str | None] | None = None,
            now: float | None = None) -> None:
    """Read the watched items (or just `services`) again. Blocking: run it in a thread."""
    global _last_refresh
    if reader is None:
        from . import secret_share
        reader = secret_share.read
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
            if value is None:
                # Gone, or unreadable without asking: kept as it was, not asked again soon.
                _failed[service] = t
                continue
            _failed.pop(service, None)
            if _values.get(service) != value:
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
