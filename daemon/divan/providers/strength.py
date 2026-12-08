"""Which of a tool's models a picker shows first, worked out once for every client.

Each tool lists its models in an order of its own: Claude's opens on the alias a
new chat starts on, Codex puts its default first, and agy lists one row per
thinking level. Drawn as they came, every tool's every model was one long wall
of a menu (owner, 8 Dec 2026). The pickers now draw each tool as a group: the
newest model of each of its strongest families, strongest first, and a More
row that opens the whole list in the same order. "Strongest" is decided here
and sent with the catalog (`ranked`, `top`), so the panel and the phone cannot
come to two different answers.

A provider places one of its rows (`Provider.strength`) as its family's rank,
0 the strongest, and how new it is, larger newer. A row it cannot place (a
family nobody has ranked yet, an id of a shape it does not know) is in neither
list: the clients draw it under More, after the ranked ones, and never in the
first rows.
"""
from __future__ import annotations

import re
from typing import Callable

# The families a group shows before its More row.
TOP = 4


def version(text: str) -> tuple[int, ...]:
    """`6.2`, `5-5` → (6, 2), (5, 5): the numbers in order, compared as numbers,
    so 6.10 is newer than 6.9 and 5.5 newer than 5."""
    return tuple(int(n) for n in re.findall(r"\d+", text))


def rank(models: list[dict], place: Callable[[dict], tuple | None]) -> dict:
    """`{"ranked": ids, "top": ids}` for one tool's model rows.

    `ranked` is every row `place` could place: strongest family first, and in
    each family the newest first. `top` is the first of each of the TOP
    strongest families — the one a group shows for that family."""
    placed = []
    for m in models:
        try:
            at = place(m)
        except Exception:
            at = None
        if at is not None:
            placed.append((at, m["id"]))
    # Two stable sorts: newest first, then strongest family first, which keeps
    # each family's newest-first order inside it.
    placed.sort(key=lambda p: p[0][1], reverse=True)
    placed.sort(key=lambda p: p[0][0])
    top, seen = [], set()
    for (family, _), model_id in placed:
        if family not in seen:
            seen.add(family)
            top.append(model_id)
    return {"ranked": [model_id for _, model_id in placed], "top": top[:TOP]}
