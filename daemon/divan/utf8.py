"""Text that UTF-8 can hold.

A Python string can carry half of a surrogate pair: a JSON line cut in the
middle of an emoji, `"\\ud83d"`, is read back as one. SQLite and the socket
both write text as strict UTF-8, and that half has no UTF-8 spelling, so one
such character anywhere in a value is an error where the value is written.

`text` is for a plain value that is stored or shown as it is (a chat's title,
a card's label): the half is replaced by U+FFFD, and a pair that arrived as
two separate halves is joined into the one character it spells. `dumps` is
for JSON: the value is kept whole, and a value that holds such a half is
written with ASCII escapes, which any JSON reader turns back into the same
characters; every other value is written as `ensure_ascii=False` writes it.
`loads` is for what a client sends: there the half is replaced, as `text`
does, because nothing a person types is half a character.
"""
from __future__ import annotations

import json
import re
from typing import Any

# The only way a JSON text read as UTF-8 can carry half a pair: an escape.
_ESCAPED_HALF = re.compile(r"\\u[dD][89a-fA-F]")


def text(value: str) -> str:
    """`value`, with every lone surrogate replaced by U+FFFD."""
    try:
        value.encode("utf-8")
        return value
    except UnicodeEncodeError:
        return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def clean(value: Any) -> Any:
    """`text` over every string in a JSON-shaped value, keys included."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {clean(k) if isinstance(k, str) else k: clean(v) for k, v in value.items()}
    return value


def loads(raw: str | bytes) -> Any:
    """`json.loads`, then `clean` when the text has an escape that could be
    half a pair; a request without one is handed back as it was parsed."""
    obj = json.loads(raw)
    probe = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
    if not _ESCAPED_HALF.search(probe):
        return obj
    try:
        return clean(obj)
    except RecursionError:
        return obj


def dumps(obj: Any, **kw: Any) -> str:
    """`json.dumps(obj, ensure_ascii=False)` when UTF-8 can hold the result,
    else with ASCII escapes, which hold anything."""
    out = json.dumps(obj, ensure_ascii=False, **kw)
    try:
        out.encode("utf-8")
    except UnicodeEncodeError:
        out = json.dumps(obj, **kw)
    return out
