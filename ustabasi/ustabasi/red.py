"""What a check says about its own red, and what is remembered of it.

A repository's check may end its output with one line for every test file it saw fail:

    RED own|main|unknown <kind> <name>     it fails; `main`: also without the ticket's change
    FLAKY <kind> <name>                    it failed and then passed alone

and, while it waits for its turn on this machine, keep `<from> <until>` (epoch seconds) in a
file `turn-<pid>` of `$USTABASI_RUN_DIR`. Both are optional: a check that prints neither is
judged by its exit code alone, as before.

The memory is the events table: a `flaky` event for each flaky file, a `red-main` event for
each red that was put down to the base.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import db

LINE = re.compile(r"^(RED (own|main|unknown)|FLAKY) (\S+ \S.*?)\s*$", re.M)

#: how long a red put down to the base is taken for the base's without asking again
MAIN_FOR = 6 * 3600
#: a file this often flaky, over this many tickets and days, needs somebody to repair it
FLAKY_TIMES, FLAKY_TICKETS, FLAKY_DAYS = 3, 2, 14


def read(output: str) -> tuple[dict[str, str], list[str]]:
    """The red files with whose they are, and the flaky ones, of one check's output."""
    red, flaky = {}, []
    for word, whose, what in LINE.findall(output or ""):
        if whose:
            red[what] = whose
        elif what not in flaky:
            flaky.append(what)
    return red, flaky


def key(t, what: str) -> str:
    """The file in its repository and on its base: every repository has a tests/test_layout.py."""
    return f"{what} ({t['base_branch']} of {t['repo']})"


def of_the_base(conn, t, what: str) -> bool:
    """Was this file's red put down to this ticket's base in the last hours?"""
    return conn.execute("SELECT 1 FROM events WHERE kind='red-main' AND msg=? AND ts>?",
                        (key(t, what), db.now() - MAIN_FOR)).fetchone() is not None


def needs_repair(conn, what: str) -> bool:
    """Has this file been flaky often enough to be repaired, and has nobody been told yet?"""
    since = db.now() - FLAKY_DAYS * 86400
    if float(db.meta_get(conn, f"flaky_told:{what}") or 0) > since:
        return False
    times, tickets = conn.execute("SELECT COUNT(*), COUNT(DISTINCT ticket_id) FROM events"
                                  " WHERE kind='flaky' AND msg=? AND ts>?", (what, since)).fetchone()
    return times >= FLAKY_TIMES and tickets >= FLAKY_TICKETS


def waited(run_dir: Path | None, since: float = 0) -> float:
    """Seconds since `since` this run spent waiting for its turn; waits side by side count once."""
    spans = []
    for f in run_dir.glob("turn-*") if run_dir else ():
        try:
            a, b = map(float, f.read_text().split())
        except (OSError, ValueError):
            continue
        spans.append((max(a, since), b))
    total, end = 0.0, since
    for a, b in sorted(spans):
        total += max(0.0, b - max(a, end))
        end = max(end, b)
    return total
