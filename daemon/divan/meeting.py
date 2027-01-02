"""Meetings: a room recorded in the panel and written down while it talks.

The panel records and sends a piece of about two minutes at a time, cut where
somebody pauses, as the audio whisper wants (16 kHz mono s16le PCM). A piece is
on disk the moment it lands, and the panel keeps its own copy until this side
has it, so a dropped connection or a closed lid loses nothing: the pieces come
when the line is back, in order, and the work picks up where it stopped.

Each piece, in order, on this computer:

  * who spoke when: NVIDIA's Nemotron diarizer, fed the meeting as one stream,
    so a voice keeps its number from the first piece to the last;
  * what was said: whisper with a time on every word, each word handed to
    whoever was speaking at its middle;
  * a few lines of notes on what was new, and any name the talk makes certain,
    by the small model a chat's title is written with (`naming.call`).

So when the meeting ends only its last piece is left, and the summary and the
list of decisions are written from the notes in seconds. They are posted into
a chat of its own, which pushes like a routine's report, each as a PDF too
(`meeting_pdf`), and that chat's agent is told where the whole transcript is
for whatever is asked next.

The people of this Divan in the room are picked when it starts
(`participants`); their names help tell the voices apart. A meeting that is
over can be shared with any of them (`minutes`): its summary and decisions
reach their own Divan through the company board and arrive there as a meeting
of theirs that is already written (`receive`), with no audio or transcript.

On disk, under `~/.divan/meetings/<id>/`: `meeting.json`, `audio/<seq>.pcm`,
`parts/<seq>.json` (a piece's lines and notes) and, once it is over,
`transcript.md`. Nothing deletes them.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Awaitable, Callable

from . import transcribe
from .config import language_name

log = logging.getLogger("rac.meeting")

RATE = 16000
BYTES_PER_S = RATE * 2
#: A piece is about two minutes; five is a browser that held on to one.
MAX_PIECE_BYTES = BYTES_PER_S * 300
MAX_PIECES = 5000
MAX_TITLE = 120
MAX_NAME = 40
ID = re.compile(r"[A-Za-z0-9-]{8,64}")
#: A person's key, as the company board has them, and how many a meeting holds.
PERSON = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
MAX_PEOPLE = 32
#: A summary or a list of decisions that arrives from somebody else, at most.
MAX_SHARED_TEXT = 20_000
DIARIZER = os.environ.get("DIVAN_DIARIZER_MODEL", "").strip() or "mlx-community/Nemotron-3-Diarization"
#: A word this close to somebody's speech is theirs; further from anybody's,
#: it is whisper writing something into a quiet stretch.
NEAR_S = 1.0
#: How much of the last piece's words whisper is shown before the next one.
PROMPT_CHARS = 200
PIECE_TRIES = 3
SUMMARY_TRIES = 3
RETRY_S = 20.0
#: A meeting nothing has come in for this long is over: its browser is not
#: coming back with the rest (`expire`).
ABANDONED_S = 24 * 3600
#: What the summary is written from, at most: a few hours of notes fit.
BRIEF_CHARS = 60_000

Ask = Callable[[str, str], Awaitable[str | None]]
Deliver = Callable[[dict, str, Path], Awaitable[str | None]]

NOTES_SYSTEM = """You take the notes of a meeting while it goes on, a few minutes at a time.

You are given the notes so far and what was said in the latest part, a line per \
turn: "S1: words". S1, S2 and so on are voices a machine told apart; a name in \
brackets is one already known. The words are machine-transcribed: expect mishearings.

Answer in exactly this shape and with nothing else:
- <one new point>
- <another>
NAMES: S1=<name>, S2=<name>

Rules:
- Write the points in {language}.
- Only what is new in this part and worth keeping: a decision, a task (who, what, \
by when), a number or a date, a problem, a question left open, the topic moving on. \
Not small talk.
- At most six points, each under twenty words. Call people by their name where it \
is known, otherwise S1, S2.
- NAMES only for a speaker whose name this part makes certain: they say it, or are \
answered to by it. Leave out anyone in doubt, and the whole line if that is everyone.
- If nothing worth a note was said, answer exactly NOTHING."""

SUMMARY_SYSTEM = """You write the summary of a meeting for the person who recorded \
it, to read on a phone.

You are given its notes, taken part by part while it went on, and for a part that \
has no notes, what was said in it. S1, S2 and so on are voices a machine told \
apart; the names known for them are given.

Write in {language}, in Markdown, in this order, leaving out a section that would \
be empty:
- One or two sentences: what the meeting was about and where it ended up.
- The decisions, as a bulleted list under a bold heading.
- The action items, as a bulleted list under a bold heading, each as "who: what (by when)".
- The questions left open, as a bulleted list under a bold heading.

Call people by name where it is known, otherwise "Speaker 1", "Speaker 2" in that \
language. Nothing before the summary and nothing after it; under 250 words. If \
any part of the recording could not be transcribed, name its time range \
(HH:MM:SS-HH:MM:SS) in a final sentence instead of calling it silent. If \
nothing was said at all, write one sentence saying the recording held no speech."""

DECISIONS_SYSTEM = """You write down the decisions taken in a meeting, for its record.

You are given its notes, taken part by part while it went on, and for a part that \
has no notes, what was said in it. S1, S2 and so on are voices a machine told \
apart; the names known for them are given.

Write in {language}, in Markdown: a numbered list, one decision a line, each a plain \
sentence. Where the meeting said who carries it out or by when, put that in its line. \
Only what was decided: agreed, settled, chosen or ruled out; not what was only \
discussed, proposed or left open.

Call people by name where it is known, otherwise "Speaker 1", "Speaker 2" in that \
language. Nothing before the list and nothing after it. If nothing was decided, \
answer exactly NONE."""


_supported: bool | None = None


def supported() -> bool:
    """Whether this computer can write a meeting down: whisper's timed words
    are mlx's (Apple silicon). Asked on a thread, once."""
    global _supported
    if _supported is None:
        _supported = transcribe.available() and transcribe.backend() == "mlx"
    return _supported


def _fetch_diarizer() -> None:
    try:
        from huggingface_hub import snapshot_download
        snapshot_download(DIARIZER)
    except Exception as exc:
        log.warning("the diarizer could not be fetched: %s", exc)


def _language(code: str) -> str:
    return language_name(code) or "the language the meeting is held in"


def _write(path: Path, data: bytes) -> None:
    """Whole or not at all, and two writers of one file never share a temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _write_json(path: Path, data) -> None:
    _write(path, json.dumps(data, ensure_ascii=False).encode())


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _in_room(m: dict) -> str:
    """The line that says who was in the room, for the models: a name it
    hears is likelier one of these."""
    names = [p["name"] for p in m.get("participants") or []]
    return f"People in the room: {', '.join(names)}\n" if names else ""


def clock(seconds: float) -> str:
    s = int(max(0, seconds))
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def people(raw) -> list[dict]:
    """`[{key, name}]` as sent: each key once, a name cut to size, at most
    `MAX_PEOPLE`. Anything else is left out rather than refused: a meeting
    the panel recorded must never be turned away over who was in it."""
    out: dict[str, dict] = {}
    for p in raw if isinstance(raw, list) else []:
        key = str(p.get("key") or "") if isinstance(p, dict) else ""
        if PERSON.fullmatch(key) and len(out) < MAX_PEOPLE:
            out.setdefault(key, {"key": key, "name": _plain(p.get("name"), MAX_NAME) or key})
    return list(out.values())


def _clean(v) -> str:
    """Text as text: what cannot be written as UTF-8 (a lone surrogate) is a `?`."""
    return str(v or "").encode("utf-8", "replace").decode()


def _plain(v, cap: int) -> str:
    """One line of somebody else's text: no quotes or angle brackets to pass
    for this computer's own words where an agent reads it."""
    return " ".join(re.sub(r"[\"<>`]", " ", _clean(v)).split())[:cap]


def _number(v, top: float) -> float | None:
    """A finite number from 0 to `top`, or None."""
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= top else None


_NOTE_TAG = re.compile(r"<\s*+(?:/\s*+)?since-your-last-turn[^<>]*+(?:>|$)", re.I)


def _text(v) -> str:
    """Somebody else's summary or decisions, cut to size. Where the note an
    agent reads ends is this computer's to say, never the text's."""
    # Cut first: what is left to search stays small.
    text, was = _clean(v)[:MAX_SHARED_TEXT * 2], None
    # Until nothing is left to take out: a tag hidden inside another comes
    # back whole once the inner one goes.
    while text != was:
        was, text = text, _NOTE_TAG.sub("", text)
    return text.strip()[:MAX_SHARED_TEXT]


def minutes_shape(raw) -> dict:
    """Minutes as they travel between Divans (`Meetings.minutes`): every field
    checked and cut to size, whoever sent them. ValueError for anything that
    is not the minutes of a meeting."""
    if not isinstance(raw, dict) or not ID.fullmatch(str(raw.get("id") or "")):
        raise ValueError("minutes carry the id of a meeting")
    now = time.time()
    out = {"id": raw["id"], "title": _plain(raw.get("title"), MAX_TITLE),
           # A time a computer can write down: from 1970 to a day ahead.
           "started_at": _number(raw.get("started_at"), now + 86400) or now,
           "seconds": _number(raw.get("seconds"), 7 * 86400) or 0,
           "language": lang if isinstance(lang := raw.get("language"), str) and re.fullmatch(r"[A-Za-z_-]{2,16}", lang)
           else "",
           "participants": people(raw.get("participants")),
           "summary": _text(raw.get("summary")),
           "decisions": None if raw.get("decisions") is None else _text(raw["decisions"])}
    if not out["summary"]:
        raise ValueError("minutes carry a summary")
    return out


def named(text: str, speakers: dict) -> str:
    """S1, or "S1 (Ayse)", by the name the voice has now, as the panel shows
    them (`withNames`): what somebody reading it outside the panel sees."""
    def one(m: re.Match) -> str:
        return ((speakers or {}).get(str(int(m.group(1)) - 1)) or {}).get("name") or m.group(0)
    return re.sub(r"\bS(\d+)(?: \([^)]*\))?", one, text or "")


def label(speaker: int, speakers: dict) -> str:
    """S1, or S1 (Ayse) where the name is known: how the models read a voice."""
    name = ((speakers or {}).get(str(speaker)) or {}).get("name")
    return f"S{speaker + 1} ({name})" if name else f"S{speaker + 1}"


# ── who said which word ──────────────────────────────────────────────────────

def attribute(segments: list[dict], turns: list[tuple[float, float, int]],
              offset: float, end: float) -> list[dict]:
    """Whisper's timed words as lines, each the run of words one voice said.

    `segments` are one piece's, timed from its start; `turns` are the
    diarizer's for the whole meeting so far, timed from the meeting's, and the
    piece runs from `offset` to `end` on that clock. A word belongs to the
    voice heard at its middle (the one already speaking, where two were);
    between turns, to the nearest within `NEAR_S`. A word nobody was heard
    near is dropped as made up, unless nobody was heard in the whole piece,
    which is a diarizer that did not run: then every word is kept, as one voice's."""
    words: list[tuple[float, float, str]] = []
    for seg in segments:
        if not transcribe.said(seg.get("text") or ""):
            continue
        timed = seg.get("words") or [{"start": seg.get("start", 0.0), "end": seg.get("end", 0.0),
                                      "word": seg.get("text") or ""}]
        words += [(offset + float(w["start"]), offset + float(w["end"]), str(w["word"])) for w in timed]
    near = [t for t in turns if t[1] >= offset - NEAR_S and t[0] <= end + NEAR_S]
    lines: list[dict] = []
    for start, stop, word in words:
        mid = (start + stop) / 2
        if near:
            heard = [t[2] for t in near if t[0] <= mid <= t[1]]
            if not heard:
                gap, who = min((min(abs(mid - t[0]), abs(mid - t[1])), t[2]) for t in near)
                if gap > NEAR_S:
                    continue
                heard = [who]
            last = lines[-1]["speaker"] if lines else None
            speaker = last if last in heard else heard[0]
        else:
            speaker = 0
        if lines and lines[-1]["speaker"] == speaker:
            lines[-1]["text"] += word
            lines[-1]["end"] = round(stop, 2)
        else:
            lines.append({"speaker": speaker, "start": round(start, 2), "end": round(stop, 2), "text": word})
    for line in lines:
        line["text"] = " ".join(line["text"].split())
    return [line for line in lines if line["text"]]


def parse_notes(answer: str | None) -> tuple[list[str], dict[int, str]]:
    """The points and the names in a notes answer. Anything else is ignored."""
    points: list[str] = []
    names: dict[int, str] = {}
    for raw in (answer or "").splitlines():
        line = raw.strip()
        if line.upper().startswith("NAMES:"):
            for m in re.finditer(r"S(\d+)\s*=\s*([^,;]+)", line[6:]):
                name = " ".join(m.group(2).strip(" .\"'").split())[:MAX_NAME]
                n = int(m.group(1)) - 1
                if 0 <= n < 32 and name and name.lower() not in ("unknown", "none", "?", "-"):
                    names[n] = name
        elif line[:2] in ("- ", "* ", "• "):
            if point := line[2:].strip():
                points.append(point[:300])
    return points[:8], names


# ── on disk ──────────────────────────────────────────────────────────────────

class Store:
    def __init__(self, root: Path):
        self.root = root

    def dir(self, mid: str) -> Path:
        return self.root / mid

    def get(self, mid: str) -> dict | None:
        m = _read_json(self.dir(mid) / "meeting.json")
        return m if isinstance(m, dict) else None

    def save(self, m: dict) -> dict:
        m["updated_at"] = time.time()
        _write_json(self.dir(m["id"]) / "meeting.json", m)
        return m

    def all(self) -> list[dict]:
        if not self.root.is_dir():
            return []
        found = (self.get(p.name) for p in self.root.iterdir() if p.is_dir())
        return sorted((m for m in found if m), key=lambda m: -(m.get("started_at") or 0))

    def piece_path(self, mid: str, seq: int) -> Path:
        return self.dir(mid) / "audio" / f"{seq:06d}.pcm"

    def put_piece(self, mid: str, seq: int, data: bytes) -> bool:
        """Keep a piece; False when it was already here. A piece is written
        whole or not at all, so one that is here is the one that was sent:
        a retried upload is the same bytes again."""
        path = self.piece_path(mid, seq)
        if path.exists():
            return False
        _write(path, data)
        return True

    def received(self, mid: str) -> int:
        """How many pieces are here from the first on, without a gap."""
        n = 0
        while self.piece_path(mid, n).exists():
            n += 1
        return n

    def offset(self, mid: str, seq: int) -> float:
        """Where piece `seq` starts on the meeting's clock, in seconds."""
        return sum(self.piece_path(mid, k).stat().st_size for k in range(seq)) / BYTES_PER_S

    def written(self, mid: str) -> int:
        """How many pieces are written down from the first on, without a gap."""
        n = 0
        while (self.dir(mid) / "parts" / f"{n:06d}.json").exists():
            n += 1
        return n

    def part(self, mid: str, seq: int) -> dict | None:
        return _read_json(self.dir(mid) / "parts" / f"{seq:06d}.json")

    def put_part(self, mid: str, seq: int, part: dict) -> None:
        _write_json(self.dir(mid) / "parts" / f"{seq:06d}.json", part)

    def parts(self, mid: str) -> list[dict]:
        out = []
        while (p := self.part(mid, len(out))) is not None:
            out.append(p)
        return out


# ── the work ─────────────────────────────────────────────────────────────────

class Meetings:
    """`ask(text, system)` is one question to a small model, None when it
    could not be asked; `deliver(meeting, summary, transcript)` posts the
    summary and answers with the chat it is in. `language()` is the code the
    owner reads in, or "" for the meeting's own."""

    def __init__(self, root: Path, *, ask: Ask, deliver: Deliver,
                 language: Callable[[], str] = lambda: ""):
        self.store = Store(root)
        self._ask = ask
        self._deliver = deliver
        self._language = language
        self._tasks: dict[str, asyncio.Task] = {}
        self._again: set[str] = set()
        self._failed: set[str] = set()
        # One diarizer stream a meeting: [state, pieces fed, turns heard].
        self._streams: dict[str, list] = {}
        self._model = None

    # what the routes ask
    def view(self, m: dict) -> dict:
        mid = m["id"]
        received = self.store.received(mid)
        return {
            "id": mid, "title": m.get("title") or "", "started_at": m.get("started_at"),
            "ended_at": m.get("ended_at"), "status": m.get("status") or "recording",
            "pieces": m.get("pieces"), "received": received,
            "written": self.store.written(mid),
            # A shared meeting has no audio here: its length came with it.
            "seconds": round(self.store.offset(mid, received), 1) or m.get("seconds") or 0,
            "speakers": m.get("speakers") or {}, "summary": m.get("summary") or "",
            # None: written before meetings had a list of decisions.
            "decisions": m.get("decisions"), "participants": m.get("participants") or [],
            "shared_with": m.get("shared_with") or [], "shared_by": m.get("shared_by"),
            "failed": bool(m.get("failed")) or mid in self._failed, "chat_id": m.get("chat_id"),
        }

    def list(self) -> list[dict]:
        return [self.view(m) for m in self.store.all()]

    def full(self, mid: str) -> dict:
        m = self._get(mid)
        parts = self.store.parts(mid)
        return {**self.view(m), "lines": [line for p in parts for line in p.get("lines") or []],
                "notes": [n for p in parts for n in p.get("notes") or []]}

    def _get(self, mid: str) -> dict:
        m = self.store.get(mid) if isinstance(mid, str) and ID.fullmatch(mid) else None
        if m is None:
            raise KeyError(mid)
        return m

    def _own(self, mid: str) -> dict:
        """A meeting recorded here: one shared with this Divan is read only."""
        m = self._get(mid)
        if m.get("shared_by"):
            raise ValueError("a meeting shared with you cannot be changed")
        return m

    def start(self, mid: str, title: str = "", started_at: float | None = None,
              participants: list | None = None) -> dict:
        """Open a meeting, or name one already open: the panel sends this
        first, and again whenever it is not sure it arrived. `participants`,
        when sent, are the people of this Divan in the room (`people`)."""
        if not isinstance(mid, str) or not ID.fullmatch(mid):
            raise ValueError("bad meeting id")
        title = " ".join(str(title or "").split())[:MAX_TITLE]
        participants = None if participants is None else people(participants)
        m = self.store.get(mid)
        if m is not None and m.get("shared_by"):
            raise ValueError("a meeting shared with you cannot be changed")
        if m is None:
            now = time.time()
            # The panel's clock: a meeting recorded offline arrives late, and a
            # browser's clock can be a little ahead of this one.
            at = started_at if isinstance(started_at, (int, float)) and \
                -300 < now - started_at < 30 * 86400 else now
            m = {"id": mid, "title": title, "started_at": at, "ended_at": None, "pieces": None,
                 "status": "recording", "speakers": {}, "created_at": now}
        elif title:
            m["title"] = title
        if participants is not None:
            m["participants"] = participants
        return self.view(self.store.save(m))

    async def piece(self, mid: str, seq: int, data: bytes) -> dict:
        if not isinstance(seq, int) or not 0 <= seq < MAX_PIECES:
            raise ValueError("bad piece number")
        if len(data) % 2 or len(data) > MAX_PIECE_BYTES:
            raise ValueError("bad piece")
        if self.store.get(mid) is None:
            self.start(mid)
        m = self._own(mid)
        if m.get("pieces") is not None and seq >= m["pieces"]:
            if not m.get("expired"):
                raise ValueError("the meeting ended before that piece")
            # Ended for want of news, and here is the news: open again, and
            # write the summary again, into the same chat, once it ends.
            self._failed.discard(mid)
            m.update(pieces=None, ended_at=None, status="recording", expired=False, summary="", decisions=None,
                     failed=False)
            self.store.save(m)
        if await asyncio.to_thread(self.store.put_piece, mid, seq, data):
            self.kick(mid)
        return {"id": mid, "seq": seq}

    def end(self, mid: str, pieces: int | None = None, ended_at: float | None = None) -> dict:
        """The meeting is over at `pieces` pieces (None: at the ones here).
        Sent again, it is a retry of whatever is left: a summary that failed."""
        m = self._own(mid)
        if m.get("pieces") is None:
            have = self.store.received(mid)
            if pieces is None:
                pieces = have
            if not isinstance(pieces, int) or not have <= pieces <= MAX_PIECES:
                raise ValueError("bad piece count")
            now = time.time()
            m["pieces"] = pieces
            m["ended_at"] = ended_at if isinstance(ended_at, (int, float)) and \
                (m.get("started_at") or 0) <= ended_at <= now else now
            m["status"] = "writing"
        elif m.get("status") == "done" and any(
                (self.store.part(mid, k) or {}).get("failed") for k in range(self.store.written(mid))):
            m.update(status="writing", summary="", decisions=None)
        self._failed.discard(mid)
        m["failed"] = False
        self.store.save(m)
        self._again_failed(mid)
        self.kick(mid)
        return self.view(m)

    def _again_failed(self, mid: str) -> None:
        """Pieces that could not be heard are heard again: what failed was most
        likely passing (a model still downloading, a computer under load)."""
        if (self.store.get(mid) or {}).get("status") == "done":
            return
        for k in range(self.store.written(mid)):
            if (self.store.part(mid, k) or {}).get("failed"):
                (self.store.dir(mid) / "parts" / f"{k:06d}.json").unlink(missing_ok=True)

    def chat_opened(self, mid: str, chat_id: str) -> None:
        """The summary's chat, kept the moment it exists: a delivery that fails
        after it was opened goes to the same chat when it is tried again."""
        m = self.store.get(mid)
        if m is not None:
            m["chat_id"] = chat_id
            self.store.save(m)

    # sharing
    def language_of(self, m: dict) -> str:
        """The language a meeting's PDFs speak: the owner's, else the one most
        of it was said in."""
        if code := self._language():
            return code
        if m.get("language"):
            return str(m["language"])
        said = [p.get("language") for p in self.store.parts(m["id"]) if p.get("language")]
        return max(set(said), key=said.count) if said else ""

    def document(self, mid: str) -> dict:
        """A meeting whose summary is written, as its PDFs and its minutes say
        it: each voice by the name it has now."""
        m = self._get(mid)
        if not m.get("summary"):
            raise ValueError("this meeting is not written up yet")
        speakers = m.get("speakers") or {}
        return {"id": mid, "title": m.get("title") or "", "started_at": m.get("started_at"),
                "seconds": self.view(m)["seconds"], "language": self.language_of(m),
                "participants": m.get("participants") or [],
                "shared_by": (m.get("shared_by") or {}).get("name") or "",
                "summary": named(m["summary"], speakers),
                "decisions": None if m.get("decisions") is None else named(m["decisions"], speakers)}

    def minutes(self, mid: str) -> dict:
        """What goes to the people a meeting is shared with: what it is, who
        was in it, its summary and its decisions. Never its audio or its
        transcript, and only a meeting recorded here."""
        if self._own(mid).get("status") != "done":
            raise ValueError("a meeting is shared once it is written up")
        doc = self.document(mid)
        doc.pop("shared_by")
        return doc

    def shared(self, mid: str, keys: list[str]) -> dict:
        """Who it was shared with, kept to show; the board has the rest."""
        m = self._own(mid)
        m["shared_with"] = list(dict.fromkeys([*(m.get("shared_with") or []), *keys]))
        return self.view(self.store.save(m))

    def receive(self, item: dict, sender: dict) -> dict | None:
        """Minutes somebody shared with this Divan, kept as a meeting of its
        own that is already over (`shared_by`). The same meeting shared again
        replaces the one here. None for anything that is not minutes."""
        key = str((sender if isinstance(sender, dict) else {}).get("key") or "")
        try:
            shape = minutes_shape(item)
        except ValueError:
            return None
        if not PERSON.fullmatch(key):
            return None
        # Under an id of its own: another Divan's meeting ids are not to be
        # trusted to miss this one's.
        mid = "shared-" + hashlib.sha256(f"{key}:{shape.pop('id')}".encode()).hexdigest()[:32]
        m = self.store.get(mid) or {"id": mid, "created_at": time.time()}
        m.update({**shape, "ended_at": None, "pieces": 0, "status": "done", "speakers": {},
                  "shared_by": {"key": key, "name": _plain(sender.get("name"), MAX_NAME) or key},
                  "shared_at": time.time(), "failed": False, "posted": False})
        return self.store.save(m)

    def posted(self, mid: str, chat_id: str) -> None:
        """Minutes from somebody else are in their chat here."""
        m = self.store.get(mid)
        if m is not None:
            m["chat_id"], m["posted"] = chat_id, True
            self.store.save(m)

    def unposted(self) -> list[dict]:
        """Minutes from somebody else that are not in a chat yet. Reads every
        meeting: a thread's work."""
        return [m for m in self.store.all() if m.get("shared_by") and m.get("posted") is False]

    def name(self, mid: str, speaker: int, name: str) -> dict:
        m = self._own(mid)
        if not isinstance(speaker, int) or not 0 <= speaker < 32:
            raise ValueError("bad speaker")
        name = " ".join(str(name or "").split())[:MAX_NAME]
        speakers = m.setdefault("speakers", {})
        # Cleared by the person is still the person's: no guess writes over it.
        speakers[str(speaker)] = {"name": name, "by": "person"}
        self.store.save(m)
        if m.get("status") == "done":
            self._transcript(m)
        return self.view(m)

    # the worker
    def kick(self, mid: str) -> None:
        task = self._tasks.get(mid)
        if task and not task.done():
            self._again.add(mid)
            return
        self._tasks[mid] = asyncio.create_task(self._run(mid))

    def abandoned(self) -> list[str]:
        """Meetings nothing has come in for a day. Reads every meeting: a thread's work."""
        now = time.time()
        return [m["id"] for m in self.store.all()
                if m.get("pieces") is None and now - (m.get("updated_at") or 0) > ABANDONED_S]

    def expire(self, ids: list[str]) -> None:
        """End them at the pieces they have: the browser that held the rest
        is likely gone, and what did arrive is worth its summary. Should the
        rest come after all, the meeting opens again (`piece`)."""
        for mid in ids:
            m = self.store.get(mid)
            if m is None or m.get("pieces") is not None:
                continue
            log.info("meeting %s: nothing for a day, ended as it stands", mid)
            m["expired"] = True
            self.store.save(m)
            self.end(mid)

    async def recover(self) -> None:
        """After a restart: carry on with every meeting not finished."""
        self.expire(await asyncio.to_thread(self.abandoned))
        for m in await asyncio.to_thread(self.store.all):
            if m.get("status") != "done":
                self._failed.discard(m["id"])
                if m.get("failed"):
                    m["failed"] = False
                    self.store.save(m)
                self._again_failed(m["id"])
                self.kick(m["id"])

    async def close(self) -> None:
        tasks = [t for t in self._tasks.values() if not t.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, mid: str) -> None:
        try:
            while True:
                self._again.discard(mid)
                await self._work(mid)
                if mid not in self._again:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("meeting %s: the work stopped", mid)
            m = self.store.get(mid)
            if m is not None and m.get("status") != "done" and m.get("pieces") is not None:
                self._failed.add(mid)
                m["failed"] = True
                try:
                    self.store.save(m)
                except OSError:
                    pass

    async def _work(self, mid: str) -> None:
        while True:
            m = self.store.get(mid)
            if m is None or m.get("status") == "done":
                return
            seq = self.store.written(mid)
            if self.store.piece_path(mid, seq).exists():
                await self._write_piece(m, seq)
                continue
            if m.get("pieces") is not None and seq >= m["pieces"] and not m.get("failed"):
                await self._finish(m)
            return

    async def _write_piece(self, m: dict, seq: int) -> None:
        mid = m["id"]
        data = await asyncio.to_thread(self.store.piece_path(mid, seq).read_bytes)
        offset = await asyncio.to_thread(self.store.offset, mid, seq)
        last = m.get("pieces") == seq + 1
        before = self.store.part(mid, seq - 1) if seq else None
        prompt = " ".join(line["text"] for line in (before or {}).get("lines") or [])[-PROMPT_CHARS:] or None
        # An empty piece is one the panel lost and sent as silence, to go on.
        heard = {"lines": [], "language": None} if not data else None
        if data and self._model is None:
            # Fetched (once, ~200 MB) before the model lock is taken: dictation
            # and the other audio must not wait on a download.
            await asyncio.to_thread(_fetch_diarizer)
        for attempt in range(PIECE_TRIES if data else 0):
            try:
                heard = await transcribe.exclusive(self._hear, mid, seq, data, offset, prompt, last)
                break
            except Exception as exc:
                log.warning("meeting %s piece %d: %s (attempt %d)", mid, seq, exc, attempt + 1)
                self._streams.pop(mid, None)
                if attempt + 1 < PIECE_TRIES:
                    await asyncio.sleep(RETRY_S * (attempt + 1))
        lines = (heard or {}).get("lines") or []
        notes, names = await self._notes(mid, lines) if lines else ([], {})
        self.store.put_part(mid, seq, {
            "seq": seq, "offset": round(offset, 2), "seconds": round(len(data) / BYTES_PER_S, 2),
            "language": (heard or {}).get("language"), "lines": lines, "notes": notes,
            **({} if heard is not None else {"failed": True})})
        # Read again: a name typed while the piece was written is the person's.
        m = self.store.get(mid) or m
        speakers = m.setdefault("speakers", {})
        for line in lines:
            speakers.setdefault(str(line["speaker"]), {"name": "", "by": ""})
        for n, name in names.items():
            if str(n) in speakers and speakers[str(n)].get("by") != "person":
                speakers[str(n)] = {"name": name, "by": "guess"}
        self.store.save(m)
        log.info("meeting %s piece %d: %d line(s), %s note(s)", mid, seq, len(lines),
                 "no" if notes is None else len(notes))

    def _hear(self, mid: str, seq: int, data: bytes, offset: float, prompt: str | None,
              last: bool) -> dict:
        """One piece, on a thread holding the model: who spoke when, then what was said."""
        import numpy as np
        audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
        turns = self._diarize(mid, seq, audio, last)
        out = transcribe.timed(audio, prompt)
        if out is None:
            raise RuntimeError("no whisper on this computer")
        lang = out.get("language")
        lines = attribute(out.get("segments") or [], turns, offset, offset + len(audio) / RATE)
        if lang:
            from .talk.models import own_script
            for line in lines:
                line["text"] = own_script(line["text"], lang)
        return {"lines": lines, "language": lang}

    def _diarize(self, mid: str, seq: int, audio, last: bool) -> list[tuple[float, float, int]]:
        """The meeting's turns so far, this piece's included. The stream is
        the diarizer's memory of every voice; one lost to a restart is built
        again by feeding it the pieces before this one. Empty when the model
        cannot be had (not downloaded and no network): the piece is still
        written down, as one voice."""
        import numpy as np
        try:
            if self._model is None:
                from mlx_audio.vad import load
                self._model = load(DIARIZER)
            model = self._model
            stream = self._streams.get(mid)
            if stream is None or stream[1] != seq:
                stream = [model.init_streaming_state(), 0, []]
                for k in range(seq):
                    before = np.frombuffer(self.store.piece_path(mid, k).read_bytes(), dtype=np.int16)
                    out, stream[0] = model.feed(before.astype(np.float32) / 32768.0, stream[0], RATE,
                                                merge_gap=0.3)
                    stream[2] += [(s.start, s.end, s.speaker) for s in out.segments]
            out, stream[0] = model.feed(audio, stream[0], RATE, final=last, merge_gap=0.3)
            stream[2] += [(s.start, s.end, s.speaker) for s in out.segments]
            stream[1] = seq + 1
            if last:
                self._streams.pop(mid, None)
                return stream[2]
            self._streams[mid] = stream
            # The diarizer answers a window at a time (27 seconds, and 3 of
            # what follows to be sure), so the end of a piece waits on the next
            # one. Flushed on a copy of the stream it is answered now, and the
            # stream itself goes on as though it had not been: its own answer
            # for those seconds comes with the next piece.
            tail, _ = model.feed(np.zeros(0, dtype=np.float32), copy.copy(stream[0]), RATE,
                                 final=True, merge_gap=0.3)
            return stream[2] + [(s.start, s.end, s.speaker) for s in tail.segments]
        except Exception as exc:
            log.warning("meeting %s piece %d: no diarizer (%s)", mid, seq, exc)
            self._streams.pop(mid, None)
            return []

    async def _notes(self, mid: str, lines: list[dict]) -> tuple[list[str] | None, dict[int, str]]:
        """The new points in a piece, and the names it makes certain. None
        for points that could not be asked: the summary reads that piece's
        words instead."""
        m = self.store.get(mid) or {}
        speakers = m.get("speakers") or {}
        parts = await asyncio.to_thread(self.store.parts, mid)
        so_far = [n for p in parts for n in p.get("notes") or []][-40:]
        text = (_in_room(m) + "Notes so far:\n" + ("\n".join(f"- {n}" for n in so_far) or "(none)")
                + "\n\nThe latest part:\n"
                + "\n".join(f"{label(line['speaker'], speakers)}: {line['text']}" for line in lines))
        for attempt in range(2):
            try:
                answer = await self._ask(text, NOTES_SYSTEM.format(language=_language(self._language())))
            except Exception as exc:
                log.warning("meeting %s: notes failed: %s", mid, exc)
                answer = None
            if answer is not None:
                return parse_notes(answer)
            if attempt == 0:
                await asyncio.sleep(RETRY_S)
        return None, {}

    @staticmethod
    def _unheard_spans(parts: list[dict]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for p in parts:
            if p.get("failed"):
                start = float(p.get("offset") or 0)
                stop = start + float(p.get("seconds") or 0)
                out.append((clock(start), clock(stop)))
        return out

    def _brief(self, m: dict, parts: list[dict]) -> str:
        speakers = m.get("speakers") or {}
        seconds = sum(p.get("seconds") or 0 for p in parts)
        out = [f"Meeting: {m.get('title') or '(untitled)'}", f"Length: {round(seconds / 60)} minutes",
               "Voices: " + (", ".join(label(int(k), speakers) for k in sorted(speakers, key=int)) or "none"),
               _in_room(m)]
        for p in parts:
            start = float(p.get("offset") or 0)
            out.append(f"[{clock(start)}]")
            if p.get("failed"):
                stop = start + float(p.get("seconds") or 0)
                out.append(f"(recording from {clock(start)} to {clock(stop)} could not be transcribed)")
            elif p.get("notes") is not None:
                out += [f"- {n}" for n in p["notes"]] or ["(nothing worth a note)"]
            else:
                out += [f"{label(line['speaker'], speakers)}: {line['text']}" for line in p.get("lines") or []]
        brief = "\n".join(out)
        return brief if len(brief) <= BRIEF_CHARS else brief[:BRIEF_CHARS // 4] + "\n...\n" + brief[-BRIEF_CHARS * 3 // 4:]

    def _transcript(self, m: dict) -> Path:
        speakers = m.get("speakers") or {}
        lines = [f"# {m.get('title') or 'Meeting'}",
                 time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("started_at") or time.time())), ""]
        for p in self.store.parts(m["id"]):
            if p.get("failed"):
                start = float(p.get("offset") or 0)
                stop = start + float(p.get("seconds") or 0)
                lines.append(f"[{clock(start)} - {clock(stop)}] (this part of the recording could not be transcribed)")
                continue
            lines += [f"[{clock(line['start'])}] {label(line['speaker'], speakers)}: {line['text']}"
                      for line in p.get("lines") or []]
        path = self.store.dir(m["id"]) / "transcript.md"
        path.write_text("\n".join(lines) + "\n")
        return path

    async def _write(self, brief: str, system: str) -> str | None:
        """The summary or the decisions, tried a few times; None when every
        try came back empty."""
        for attempt in range(SUMMARY_TRIES):
            try:
                answer = await self._ask(brief, system.format(language=_language(self._language())))
            except Exception as exc:
                log.warning("meeting write failed: %s", exc)
                answer = None
            if answer and answer.strip():
                return answer.strip()
            if attempt + 1 < SUMMARY_TRIES:
                await asyncio.sleep(RETRY_S * (attempt + 1))
        return None

    async def _finish(self, m: dict) -> None:
        mid = m["id"]
        parts = self.store.parts(mid)
        if not parts:
            # Opened and never recorded into (a microphone that was refused
            # after the meeting reached here): nothing to sum up or to post.
            self._failed.discard(mid)
            m["status"] = "done"
            self.store.save(m)
            return
        transcript = self._transcript(m)
        spans = self._unheard_spans(parts)
        all_failed = all(p.get("failed") for p in parts)
        brief = self._brief(m, parts)
        if all_failed:
            joined = ", ".join(f"{a}-{b}" for a, b in spans)
            summary = m.get("summary") or f"The recording could not be transcribed ({joined})."
        else:
            summary = m.get("summary") or await self._write(brief, SUMMARY_SYSTEM)
            if summary is not None and spans and not all(a in summary for a, _ in spans):
                joined = ", ".join(f"{a}-{b}" for a, b in spans)
                summary = f"{summary.rstrip()}\n\nNote: {joined} of the recording could not be transcribed."
        if summary is not None:
            m = self.store.get(mid) or m
            m["summary"] = summary
            self.store.save(m)
        decisions = m.get("decisions")
        if summary is not None and decisions is None:
            decisions = "" if all_failed else await self._write(brief, DECISIONS_SYSTEM)
            if decisions is not None:
                m = self.store.get(mid) or m
                m["decisions"] = "" if decisions.strip(" .").upper() == "NONE" else decisions
                self.store.save(m)
        if summary is None or decisions is None:
            # Left for a retry from the panel (`end` again) or the next start.
            m = self.store.get(mid) or m
            m["failed"] = True
            self.store.save(m)
            log.warning("meeting %s: no %s could be written", mid, "summary" if summary is None else "decisions")
            return
        title = m.get("title") or time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("started_at")))
        try:
            chat_id = await self._deliver({**m, "title": title}, f"**{title}**\n\n{summary}", transcript)
        except Exception:
            log.exception("meeting %s: the summary was not delivered", mid)
            chat_id = None
        m = self.store.get(mid) or m
        if chat_id is None:
            m["failed"] = True
            self.store.save(m)
            return
        self._failed.discard(mid)
        m["chat_id"], m["status"] = chat_id, "done"
        self.store.save(m)
        self._streams.pop(mid, None)
        log.info("meeting %s: summary delivered to %s", mid, m.get("chat_id"))
