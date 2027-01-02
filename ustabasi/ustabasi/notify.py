"""Deliver messages to the owner, over every path there is, and remember having tried.

Silence is still the default; only exceptions notify. What changed is what "notify"
means: one fire-and-forget write into a chat nobody is watching is not a notification.

The push into Divan is the path that matters — it is the one the owner can answer
from, ticket by ticket, on the panel. Telegram stays as the backup, because it is one
stream for every ticket at once and answering it means finding out which message was
about what. Both go out on every send, neither gates the other, every attempt is written
to the database so `ustabasi ls`/`show` can prove the owner was told, and a path that fails
says so in supervisor.log instead of into a discarded stderr.

The push itself carries no detail: the daemon's sender is content-free by design (the
text leaves this Mac and goes through Expo's servers), so it says a ticket id, its title
and what happened to it, and the panel — or `ustabasi show N` — has the rest.

Everything that leaves here is written for a human on a phone: a ticket id, a title, and
the question itself on one line. `one_line` is that rule, and `escalation_message` applies
it again on the way out — the reasoning, the background and the transcript stay on this
Mac in the report, the verdict and the notes, where the next agent still reads them.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import time

from . import config, db, words

# bin/divan_push.py exit codes that mean "this Mac has no such path", not "the send failed":
# the daemon is not installed/importable (3) or no paired device has a push token (4).
# Neither is a problem to wake anybody about — the message still goes out over Telegram.
PUSH_ABSENT = frozenset({3, 4})

ICONS = {"blocked": "⛔", "failed": "✖", "reminder": "⏰", "done": "✅",
         "limit": "⏸", "auth": "🔑", "deadline": "⏰", "deadman": "🚨",
         "delivered": "📦", "delivery_failed": "✖", "disk": "💾", "ci": "🔴",
         "leftover": "🧟", "leftover_cleared": "✅", "load": "🐢", "battery": "🔋"}

# What a push may say about a ticket, beyond its id and title: the English table
# (words.PUSH) with the owner's language laid over it (`push_line`).
PUSH_LINE = words.PUSH


def push_line(kind: str) -> str:
    """The words a push ends with for `kind`, in the owner's language where his pack has them."""
    said = words.pack("push", words.owner_language()).get(kind)
    return said if isinstance(said, str) else PUSH_LINE.get(kind, kind)


def _warn(msg: str) -> None:
    """A delivery problem belongs in the supervisor's log, next to the tick that caused it."""
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} WARN notify: {msg}"
    print(line, file=sys.stderr)
    try:
        config.ensure_dirs()
        fd = os.open(config.paths()["log"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _run(cmd: list[str], payload: str, path: str, absent: frozenset[int] = frozenset()) -> dict:
    """Feed `payload` to `cmd` on stdin. Returns {ok, detail}.

    ok is True when the path took the message, False when it tried and failed (which is
    worth a WARN), and None when there was nothing to try: the path is not configured, or
    it answered with one of `absent` — this Mac simply does not have it. A missing path is
    not an incident; the other one carries the message and nobody is woken about it.
    """
    if not cmd:
        return {"ok": None, "detail": "not configured"}
    try:
        r = subprocess.run(cmd, input=payload.encode(), capture_output=True, timeout=30)
    except FileNotFoundError as e:
        # A path with `absent` codes is an optional one; its command missing altogether
        # (no daemon venv on this Mac) means the same thing those codes mean.
        if absent:
            return {"ok": None, "detail": f"not installed: {e.filename}"}
        _warn(f"{path} error: {e!r}")
        return {"ok": False, "detail": repr(e)[:200]}
    except Exception as e:  # noqa: BLE001
        _warn(f"{path} error: {e!r}")
        return {"ok": False, "detail": repr(e)[:200]}
    if r.returncode in absent:
        detail = (r.stderr.decode(errors="replace") or "unavailable").strip()
        return {"ok": None, "detail": detail[:200]}
    if r.returncode != 0:
        detail = (r.stderr.decode(errors="replace") or r.stdout.decode(errors="replace")).strip()
        _warn(f"{path} failed ({r.returncode}): {detail[:200]}")
        return {"ok": False, "detail": f"exit {r.returncode}: {detail[:200]}"}
    return {"ok": True, "detail": r.stdout.decode(errors="replace").strip()[:200]}


#: The longest push body: what fits a lock-screen banner.
PUSH_BODY_MAX = 140


def push_body(subject: str, line: str, limit: int = PUSH_BODY_MAX) -> str:
    """`subject — line` in at most `limit` characters, the subject shortened (with
    an ellipsis) so the line stays whole. A line longer than the limit is cut."""
    if not line:
        return subject[:limit]
    body = f"{subject} — {line}" if subject else line
    if len(body) <= limit:
        return body
    room = limit - len(line) - len(" — ") - 1
    return f"{subject[:room].rstrip()}… — {line}" if room > 0 else line[:limit]


def _rac_payload(ticket_id: int | None, title: str | None, kind: str, handed: bool = False) -> str:
    """The push, built from the ticket id, its title and what happened — and nothing else.

    Deliberately not from the message text: an escalation quotes the worker, the worker
    quotes the repository, and none of that belongs in a banner that travels through
    Expo's servers. `data` is what the app routes on; the panel opens the ticket and
    `ustabasi show N` has the detail.

    `handed` marks a question handed to the owner (`ustabasi escalate`): the daemon holds
    back the banner of a fresh question while Hermes has it, and must not hold back this one.
    """
    head = f"ustabasi #{ticket_id}" if ticket_id else "ustabasi"
    first_line = ((title or "").strip().splitlines() or [""])[0].strip()
    line = push_line(kind)
    # `line` is the words for `kind` the body ends with, so the push script can put a
    # phone's own language in their place (divan_push.py).
    # A long title is shortened rather than the line cut off: the line is what
    # a phone in another language reads in its own words.
    data = {"source": "ustabasi", "ticket": ticket_id, "kind": kind, "screen": "ustabasi"}
    if handed:
        data["handed"] = True
    return json.dumps({"title": f"{ICONS.get(kind, '•')} {head}", "body": push_body(first_line, line),
                       "line": line, "data": data},
                      ensure_ascii=False)


def _deliver(text: str, ticket_id: int | None, title: str | None, kind: str,
             handed: bool = False) -> tuple[bool, dict, bool]:
    """Every configured path, once. Returns (ok, per-path outcomes, whether any was tried)."""
    cfg = config.load()
    paths = {
        "rac": _run(list(cfg.get("divan_push_cmd") or []), _rac_payload(ticket_id, title, kind, handed),
                    "rac", absent=PUSH_ABSENT),
        "telegram": _run(list(cfg.get("notify_cmd") or []), text, "telegram"),
    }
    tried = [p for p in paths.values() if p["ok"] is not None]
    return any(p["ok"] for p in tried), paths, bool(tried)


def _mark_offline(conn) -> None:
    """Every path refused and the network is gone: open an outage, so the tick that sees it
    come back sends this again (supervisor.network_gate). Night watch A7 (10 Oct 2026): a
    message written while the Wi-Fi was down was recorded ok=0 and never went anywhere."""
    from . import net
    if not db.meta_get(conn, "net_down_since") and not net.up():
        db.meta_set(conn, "net_down_since", db.now())


#: What a chat-first question records instead of the external paths: the Divan daemon
#: reads the notifications row and posts it into the chat the ticket came from.
CHAT_ONLY = {"chat": {"ok": True}}


def origin_chat(conn, ticket_id: int | None) -> str | None:
    """The chat a ticket was filed from (`card.origin_chat`), or None."""
    if not ticket_id:
        return None
    t = db.get(conn, ticket_id)
    try:
        card = json.loads(t["card"] or "{}") if t else {}
    except ValueError:
        return None
    return (card.get("origin_chat") or None) if isinstance(card, dict) else None


def chat_first(conn, ticket_id: int | None, kind: str) -> bool:
    """Whether this message goes to the ticket's chat only, not to the phone.

    The owner, 25 Oct 2026: a question asked from a chat goes to that chat first; only when the
    chat cannot answer it does it come to him. So the first `blocked` of a ticket with an
    `origin_chat` is recorded (the daemon puts it in a Hermes queue chat from that row) and
    sent nowhere else; the reminder ladder (`chat_first_minutes`) or `ustabasi escalate`
    reaches him. Every other kind — done, failed, leftover, reminder — goes out as it always
    has. A ticket without one sends its push, whose banner the daemon holds back the same way
    while Hermes has the question.
    """
    return kind == "blocked" and bool(origin_chat(conn, ticket_id))


def send(text: str, *, conn=None, ticket_id: int | None = None, kind: str = "notify",
         title: str | None = None, phone: bool | None = None, handed: bool = False) -> bool:
    """Push `text` down every configured path. True when at least one of them took it.

    `text` is the full message and goes to Telegram; the Divan push is built
    from `ticket_id`/`title`/`kind` alone, so forgetting `title` costs a push its subject
    line but can never leak the body of an escalation into a banner.

    `conn` is the caller's open connection: the supervisor sends from inside a write
    transaction, and a second connection would sit on the lock until it timed out.

    `phone` forces the external paths on (True) or leaves the choice to `chat_first`
    (None): `ustabasi escalate` is the chat handing a question over, and must reach him.
    `handed` says so on the push too (`_rac_payload`), so the daemon lets that banner through.
    """
    if phone is None and ticket_id and kind == "blocked":
        try:
            if conn is not None:
                phone = not chat_first(conn, ticket_id, kind)
            else:
                with db.tx() as c:
                    phone = not chat_first(c, ticket_id, kind)
        except Exception as e:  # noqa: BLE001  — when in doubt, the phone gets it
            _warn(f"could not read #{ticket_id}'s origin chat: {e!r}")
            phone = True
    if phone is False:
        paths = dict(CHAT_ONLY)
        try:
            if conn is not None:
                db.record_notification(conn, ticket_id, kind, text, paths)
            else:
                with db.tx() as c:
                    db.record_notification(c, ticket_id, kind, text, paths)
        except Exception as e:  # noqa: BLE001  — without the row the chat never hears of it
            _warn(f"could not record the chat-first {kind} for #{ticket_id}: {e!r}; sending it out")
            return send(text, conn=conn, ticket_id=ticket_id, kind=kind, title=title, phone=True)
        return True
    had_ticket = False
    if ticket_id is not None:
        with contextlib.suppress(Exception):
            if conn is not None:
                had_ticket = db.get(conn, ticket_id) is not None
            else:
                with db.tx() as c:
                    had_ticket = db.get(c, ticket_id) is not None
    was_in_tx = bool(conn is not None and conn.in_transaction)
    if was_in_tx:
        conn.commit()
    ok, paths, tried = _deliver(text, ticket_id, title, kind, handed)
    if not tried:                      # nothing configured (tests, a bare checkout)
        print(f"[notify] {text}")
    elif not ok:
        _warn(f"no path delivered {kind} for #{ticket_id}; message follows\n{text}")
    try:
        if conn is not None:
            if not conn.in_transaction:
                conn.execute("PRAGMA busy_timeout=120000")
                conn.execute("BEGIN IMMEDIATE")
            if tried and not ok:
                _mark_offline(conn)
            if not (had_ticket and db.get(conn, ticket_id) is None):
                db.record_notification(conn, ticket_id, kind, text, paths)
            if not was_in_tx:
                conn.commit()
        else:
            with db.tx() as c:
                if tried and not ok:
                    _mark_offline(c)
                if not (had_ticket and db.get(c, ticket_id) is None):
                    db.record_notification(c, ticket_id, kind, text, paths)
    except Exception as e:  # noqa: BLE001  — a bookkeeping failure must not swallow the alert
        _warn(f"could not record the attempt: {e!r}")
    return ok


def resend(conn, row) -> bool:
    """Try an undelivered notification once more, saying when it was first written.

    The row itself is updated, not a new one added: it is the same message, `ls`/`show`
    should count it as delivered once it is, and `retried_at` is what keeps it from being
    tried a third time whatever this attempt does."""
    t = db.get(conn, row["ticket_id"]) if row["ticket_id"] else None
    text = f"⏳ {words.say('notify.delayed', when=when(row['ts']))}\n{row['text']}"
    was_in_tx = bool(conn.in_transaction)
    if was_in_tx:
        conn.commit()
    ok, paths, tried = _deliver(text, row["ticket_id"], t["title"] if t else None, row["kind"])
    if tried and not ok:
        _warn(f"retry of notification {row['id']} ({row['kind']} for #{row['ticket_id']}) failed too")
    merged = {**json.loads(row["paths"] or "{}"), **{f"{k} retry": v for k, v in paths.items()}}
    if not conn.in_transaction:
        conn.execute("PRAGMA busy_timeout=120000")
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE notifications SET ok=?, paths=?, retried_at=? WHERE id=?",
                 (1 if ok else 0, json.dumps(merged, ensure_ascii=False), db.now(), row["id"]))
    if not was_in_tx:
        conn.commit()
    return ok


def when(ts: float, now: float | None = None) -> str:
    """A clock time a person can act on: "10:02" today, "02.10 10:02" any other day.

    Every limit the queue reports used to be a bare %H:%M, which is fine for the five-hour
    window it was written for and a lie for the weekly one. On 29 Sep 2026 a seven_day
    rejection parked an account until 1 October and `ls` said "limited until 15:02" — read
    off a phone that is this afternoon, not the day after tomorrow.
    """
    now = time.time() if now is None else now
    lt, today = time.localtime(ts), time.localtime(now)
    if (lt.tm_year, lt.tm_yday) == (today.tm_year, today.tm_yday):
        return time.strftime("%H:%M", lt)
    return time.strftime("%d.%m %H:%M", lt)


# ---------------------------------------------------------------- message shape

# End of a sentence followed by more text. Turkish "ustabasi note 7" style commands and
# version numbers are not sentences, so a period has to be followed by whitespace to count;
# nor is a period after a digit, which in some languages makes an ordinal ("round 2" is "2. ...").
_SENTENCE_END = re.compile(r"(?:(?<!\d)\.|[!?…])(?=\s)")


def one_line(text: str, width: int = 160) -> str:
    """One line, one sentence — the shape of everything the owner reads off this queue.

    The agents may write each other essays and they keep doing it: the report, the verdict
    and the notes carry the whole story to the next worker. This is the other surface, the
    one read on a phone between two other things, and there a question is a question and
    the reasoning behind it is noise. Whatever is dropped is marked with '…', because a
    message that silently ends early reads like the whole of what was said.
    """
    s = " ".join(str(text or "").split())
    if not s:
        return ""
    m = _SENTENCE_END.search(s)
    if m and m.end() < len(s):
        s = s[: m.end()] + "…"
    if len(s) > width:
        head = s[: width - 1]
        cut = head.rfind(" ")
        s = (head[:cut] if cut > width // 3 else head).rstrip(" ,;:-") + "…"
    return s


#: Where the context in front of a question may be dropped: after a sentence, a colon, a
#: semicolon or a dash. Never at a comma, which is where a question's own choices part
#: ("shall we close it, or … instead?").
_CONTEXT_END = re.compile(r"(?:[.!…:;]|\s[—–-])\s+")


def asks(text: str) -> bool:
    """Whether a line puts a question to him."""
    return "?" in str(text or "")


def one_question(text: str, width: int = 160) -> str:
    """`one_line` for a question: what goes when it is too long is the context in front of it.

    24 Oct 2026, #507: "…left: shall we accept this order difference and close it, or rewrite
    the history and run every round…" — the width cut took the end, which is the second
    choice and the question mark, and the owner was asked half a question. Here the question runs
    to its last '?' and is never cut: context before it is dropped (marked '…') at a sentence
    or clause boundary until it fits, and a question that still does not fit is sent whole.
    Anything after the last '?' is dropped first. Text that asks nothing is `one_line`'s.
    """
    s = " ".join(str(text or "").split())
    if not asks(s):
        return one_line(s, width)
    if len(s) <= width:
        return s
    core = s[: s.rfind("?") + 1]
    if len(core) <= width:
        return core
    first_q = core.find("?")
    starts = [m.end() for m in _CONTEXT_END.finditer(core, 0, first_q)]
    for start in starts:
        if len(core) - start + 1 <= width:
            return "…" + core[start:]
    return "…" + core[starts[-1]:] if starts else core


def bullets(items, width: int = 160) -> str:
    """A list the way a phone gets it: one line per item, each cut to `width` by `one_question`."""
    lines = [ln for ln in (one_question(i, width) for i in (items or [])) if ln]
    return "\n".join(f"- {ln}" for ln in lines)


def listed(items) -> str:
    """A list of questions the way the record keeps them: one line per question, each whole.

    `bullets` is the phone's version and drops the context in front of a long question.
    The record is not a phone: the board, the panel's question window, the ticket pages and
    the chat a question is handed to all read it, and there the context is what says what
    the question is about. 23 Dec 2026, #276: the record held "…will you leave the lid open
    until the tests end, plug in headphones or a speaker, or shall we install a virtual sound
    output?" and the owner, reading it in an almost empty window, could not tell what it was
    asking: the closed lid and the app closing at the first tap were the part cut off.

    A question written over several lines is joined into one, so each question stays one
    line of the list. The phone's shortening happens on the way out (`_tidy`).
    """
    lines = [" ".join(str(i or "").split()) for i in (items or [])]
    return "\n".join(f"- {ln}" for ln in lines if ln)


#: How many lines of *why* a phone gets. Three plus the head is four sentences, which is
#: the length the owner will actually read; at six he stops reading and the ticket sits red
#: for hours with the answer already in the first line (#57, 30 Sep 2026 — he said he did
#: not even open it). The rest is never lost: the escalation column keeps every finding
#: and the tail of the message points at `ustabasi show N`.
MAX_BODY_LINES = 3

#: A line with no letter or digit in it says nothing. The verifier's finding list has
#: produced bare `4.…` — a numbering fragment that survived truncation — and a bullet like
#: that costs a line of a four-line message to say nothing at all.
_HAS_CONTENT = re.compile(r"[^\W\d_]{2,}", re.UNICODE)


def _tidy(why: str) -> str:
    """Last-moment enforcement on the human surface: no paragraphs reach a notification.

    Callers are supposed to hand over short text already; a crash tail or a stray worker
    paragraph is not a reason to send the owner a wall to scroll past."""
    out = []
    for raw in (why or "").splitlines():
        stripped = raw.strip()
        bullet = stripped[:2] in ("- ", "* ", "• ")
        line = one_question(stripped[2:] if bullet else stripped)
        if line and _HAS_CONTENT.search(line):
            out.append(f"- {line}" if bullet else line)
    return "\n".join(out)


def questions_cut(record: str) -> str:
    """A record with each question line cut the way `bullets` cuts it for a phone; every
    other line exactly as it is.

    The record keeps every question whole (`listed`), and `escalation_message` shortens it
    on its way out through `_tidy`. The last call is the other phone message that quotes the
    record, and it has its own width (`one_line`, 220), so it takes only this half of the
    phone's shape: a long question loses the context in front of it, never its choices
    (#507), and a line that asks nothing is left for `one_line`, which ends it at its first
    sentence. Running such a line through `_tidy` first cut it at 160 and `one_line` then
    marked that cut again: a merge that never reached main lost the file it conflicted in
    and ended in two ellipses.
    """
    out = []
    for raw in (record or "").splitlines():
        stripped = raw.strip()
        if stripped[:2] in ("- ", "* ", "• ") and asks(stripped):
            out.append(f"{stripped[:2]}{one_question(stripped[2:])}")
        else:
            out.append(raw)
    return "\n".join(out)


def _first_lines(body: str, keep: int = MAX_BODY_LINES) -> str:
    """The first `keep` lines, saying so when there were more.

    Cutting by characters alone gives a message that ends mid-question; cutting by line
    keeps every line that survives answerable on its own."""
    lines = [ln for ln in body.splitlines() if ln.strip()]
    if len(lines) <= keep:
        return "\n".join(lines)
    # the marker is one of the `keep`, not an extra: it is the budget that was asked for,
    # and a line saying what was cut is worth more than the line it replaces
    return "\n".join(lines[: keep - 1] + [f"- {words.say('notify.more', n=len(lines) - keep + 1)}"])


def _cut_at_sentence(text: str, room: int) -> str:
    """Trim `text` to at most `room` characters, preferring the last sentence that fits."""
    if len(text) <= room:
        return text
    head = text[: max(room - 1, 1)]
    cut = max(head.rfind(". "), head.rfind(".\n"), head.rfind("!"), head.rfind("?"),
              head.rfind("\n"), head.rstrip().rfind("."))
    if cut < room // 3:                # no sentence boundary worth using: fall back to a word
        cut = head.rfind(" ")
    return (head[: cut + 1] if cut > 0 else head).rstrip() + "…"


def _fit_body(body: str, room: int) -> str:
    """`_cut_at_sentence`, except that a question line is never cut or dropped by it.

    The cut takes the end, and in a block the end is where the question is. When it would
    reach one, every line up to that question is kept whole, the context lines in front of
    it go first, and a question that still does not fit is sent whole over the budget: a
    long message can be read, half a question cannot be answered (#507, 24 Oct 2026).
    """
    if len(body) <= room:
        return body
    lines = body.splitlines()
    kept = _cut_at_sentence(body, room).splitlines()
    hit = next((i for i, ln in enumerate(lines) if asks(ln) and (i >= len(kept) or kept[i] != ln)), None)
    if hit is None:
        return "\n".join(kept)
    out = lines[: hit + 1]
    while len("\n".join(out)) > room and any(not asks(ln) for ln in out):
        out.remove(next(ln for ln in out if not asks(ln)))
    if hit + 1 < len(lines):
        out.append(f"- {words.say('notify.more', n=len(lines) - hit - 1)}")
    return "\n".join(out)


def escalation_message(tid: int, title: str, status: str, why: str, *, reminder: int = 0,
                       reminder_max: int = 0, waiting: str = "", max_chars: int | None = None) -> str:
    """The block message as it lands on a phone: what, which questions, how to answer.

    It opens with the ticket id and carries the note command with that id written out, so
    a phone full of these says at a glance which one is being answered — the Telegram
    stream carries every ticket at once, and "reply to the message" is not a thing there.

    Everything needed to reply is above the fold and the whole thing stays under
    `notify_max_chars`; a longer escalation is cut at a sentence boundary and points at
    `ustabasi show N` for the rest — but never through a question (`_fit_body`).
    """
    limit = max_chars or config.load()["notify_max_chars"]
    icon = ICONS.get(status, "⛔")
    head = f"#{tid} {icon} {title[:70]} — {status.upper()}"
    if reminder:
        head += " · " + (words.say("notify.reminder", n=reminder, max=reminder_max) if reminder_max
                         else words.say("notify.reminder_open", n=reminder))
    if waiting:
        head += " · " + words.say("notify.unanswered", waiting=waiting)
    tail = f"\n\n{answer_line(tid)}\n{detail_line(tid)}"
    body = _first_lines(_tidy(why)) or words.say("notify.no_detail")
    body = _fit_body(body, max(limit - len(head) - len(tail) - 2, 40))
    return f"{head}\n{body}{tail}"


def answer_line(tid: int) -> str:
    """How to answer a ticket from a phone, with its number written out."""
    return words.say("notify.answer", id=tid)


def detail_line(tid: int) -> str:
    """The pointer to the rest. The daemon drops this line from a chat's copy of a
    notification (`ustabasi.followed`)."""
    return words.say("notify.detail", id=tid)


# ---------------------------------------------------------------- cli (deadman uses this)

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ustabasi.notify", description="Send stdin over every notify path.")
    ap.add_argument("--kind", default="alert")
    ap.add_argument("--ticket", type=int)
    ap.add_argument("--title", default=None, help="subject line for the push (never the body)")
    a = ap.parse_args(argv)
    text = sys.stdin.read().strip()
    if not text:
        return 2
    return 0 if send(text, ticket_id=a.ticket, kind=a.kind, title=a.title) else 1


if __name__ == "__main__":
    sys.exit(main())
