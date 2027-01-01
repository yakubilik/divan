"""Keys already sitting in chat history: found, put in the keychain, masked.

`secrets.capture` stops a key on its way into a chat. This is the same thing
for everything written before that existed, and for what the CLIs keep writing
on their own: the daemon's events table, and the transcripts and logs Claude
Code and Codex leave on disk. Anywhere else this machine keeps such records —
a folder of session notes, say — is listed in config.toml:

    scrub_extra_paths = ["~/notes/sessions"]

    python -m divan.scrub            # dry run: report only
    python -m divan.scrub --apply    # keychain first, then rewrite

A file is rewritten only after every key in it is in the keychain, through a
temp file and a rename, so a reader sees the old file or the new one and never
half of each; a JSONL line that changes is parsed and dumped again, so it is
still one JSON object. A `.log` is the exception: it is written over in place,
because the process that writes it keeps it open and would go on writing to
the old file after a rename. A file touched in the last ten minutes belongs to
a live session and is left for the next run. In a chat's scratch folder, its
TMPDIR, only the transcript handed to another tool is read: the rest is the
agent's own work. The database is changed in one
transaction with secure_delete on, then checkpointed, so the old payloads are
not left in free pages or the WAL.

What comes out is `secret-report.md`: per key its kind, fingerprint, keychain
service, how many files held it and when it was first and last seen — the list
of keys to rotate. No value is ever printed, logged or written outside the
keychain; `secret-scrub.json` beside it remembers what was found and which
files are already clean, by service name and size only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import secrets, utf8
from .keychain import hint as keychain_hint

LIVE_SECONDS = 600
REPORT = "secret-report.md"
STATE = "secret-scrub.json"


# ── where to look ─────────────────────────────────────────────────────────────

def _rac(home: Path) -> Path:
    return home / ".divan"


def _transcript(path: Path) -> bool:
    """A file a CLI or the daemon wrote as a record of what was said or done."""
    if path.suffix in (".jsonl", ".log"):
        return True
    return path.suffix == ".txt" and path.parent.name == "tool-results"


def _handoff(path: Path) -> bool:
    """In a chat's scratch folder, only the transcript the daemon copied there
    for the tool the chat moved to (`handoff-<provider>-<name>`): the rest is
    the agent's own work in progress (a clone, a data set), which is not a
    record of anything and is never rewritten."""
    return path.name.startswith("handoff-") and _transcript(path)


def _notes(path: Path) -> bool:
    """A file in a directory somebody listed: a transcript, or notes kept as Markdown."""
    return _transcript(path) or path.suffix == ".md"


def extra_paths(home: Path) -> list[Path]:
    """`scrub_extra_paths` from config.toml: directories this machine keeps logs in.

    Read straight from the file rather than through `Config.load`, which
    belongs to the running daemon and writes the file when it is missing. A
    `~` is the home being scrubbed. Nothing is listed by default — where
    somebody keeps their own session notes is theirs to say.
    """
    try:
        raw = tomllib.loads((_rac(home) / "config.toml").read_text()).get("scrub_extra_paths", [])
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[Path] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            continue
        item = item.strip()
        if item == "~":
            out.append(home)
        elif item.startswith(("~/", "~\\")):
            out.append(home / item[2:])
        elif Path(item).is_absolute():
            out.append(Path(item))
    return out


def targets(home: Path) -> list[Path]:
    """Every transcript and log, once each, symlinks not followed."""
    # (root, which files, folders right under it left out, how deep: None is all the way)
    roots: list[tuple[Path, object, set[str], int | None]] = [
        (_rac(home), _transcript, {"uploads", "agent-store", "scratch"}, None),
        # A chat's own folder and nothing below it: that is where a handoff lies.
        (_rac(home) / "scratch", _handoff, set(), 1),
        (home / ".claude" / "projects", _transcript, set(), None),
        (home / ".codex" / "sessions", lambda p: p.suffix == ".jsonl", set(), None),
    ]
    roots += [(p, _notes, set(), None) for p in extra_paths(home)]
    seen: set[str] = set()
    out: list[Path] = []
    for root, wanted, skip_dirs, depth in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if Path(dirpath) == root:
                dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            if depth is not None and len(Path(dirpath).relative_to(root).parts) >= depth:
                dirnames[:] = []
            for name in sorted(filenames):
                p = Path(dirpath) / name
                if name.startswith(".") or not wanted(p):
                    continue
                # A folder can be readable but not searchable (a device dump
                # in a chat's scratch): its names list, but none can be stat'ed.
                # os.lstat, not Path.is_symlink: from Python 3.14 the latter
                # answers False instead of raising when it cannot stat.
                try:
                    if stat.S_ISLNK(os.lstat(p).st_mode):
                        continue
                except OSError:
                    continue
                real = os.path.realpath(p)
                if real not in seen:
                    seen.add(real)
                    out.append(p)
    return out


# ── finding, fast ─────────────────────────────────────────────────────────────
#
# `secrets.find` runs fourteen regexes, most of them starting with a lookbehind
# that keeps re from skipping ahead: about a microsecond a byte, too slow for
# gigabytes of transcripts. Each family has a fixed piece of text it cannot
# match without, and `in` finds those at memory speed, so `find` only runs on
# a string that has one of them, and a long string is handed to it a line at
# a time — every family but a PEM block fits on one line.

_LITERALS = ("sk-", "_live_", "_test_", "AKIA", "ASIA", "ghp_", "gho_", "ghu_", "ghs_", "ghr_",
             "github_pat_", "AIza", "re_", "phc_", "phx_", "sntry", "xox", "eyJ", "PRIVATE KEY")
_NAMES = ("apikey", "api_key", "api-key", "secret", "token", "passw", "pwd", "gmail",
          "accesskey", "access_key", "access-key", "sudo", "unlock-keychain") + secrets.SAID_STEMS
# `pw=…`, `pass: …`, `"pass": "…"`: two words too short to look for alone.
_SHORT_NAMES = re.compile(r"(?i)(?<![a-z0-9])(?:pw|pass)['\"]?\s*[:=]")
# What the detector is; when it changes, everything already marked clean is read again.
_RULES = hashlib.sha256(repr(([f.pattern.pattern for f in secrets.FAMILIES], _LITERALS, _NAMES,
                              _SHORT_NAMES.pattern))
                        .encode()).hexdigest()[:16]
_TELEGRAM = re.compile(r":[A-Za-z0-9_\-]{35}")
_LONG = 512
_BLOB = re.compile(r"[A-Za-z0-9+/=_\-]+")     # base64 with no data: in front: a screenshot, a file
# Values that are long and random by nature and never a key in plain text.
_OPAQUE_KEYS = {"encrypted_content", "signature"}
# The ids that hold a transcript together. A tool_use id is random enough to
# look like a key (`toolu_01CWK4PWD…` reads as "PWD" and a value), and one
# rewritten fails the API's `^[a-zA-Z0-9_-]+$` and bricks the chat, so these
# are never touched — except inside a tool's own arguments, where an `id` is
# whatever the tool was given and is read like any other value.
_ID_KEYS = {"id", "tool_use_id", "uuid", "parentUuid", "leafUuid", "logicalParentUuid",
            "session_id", "sessionId", "requestId", "request_id", "call_id", "message_id",
            "messageId", "chat_id", "turn_id", "agentId"}
_ARG_KEYS = {"input", "arguments", "tool_input"}


def _maybe(s: str) -> bool:
    """False only when no family can match anywhere in `s`."""
    if any(x in s for x in _LITERALS):
        return True
    low = s.lower()
    if any(x in low for x in _NAMES):
        return True
    if ("pw" in low or "pass" in low) and _SHORT_NAMES.search(s):
        return True
    return ":" in s and _TELEGRAM.search(s) is not None


def _find(s: str) -> list[secrets.Hit]:
    if not _maybe(s) or (s.startswith("data:") and secrets._DATA_URL.fullmatch(s)):
        return []
    if len(s) <= _LONG or "PRIVATE KEY" in s:
        return secrets.find(s)
    hits, pos = [], 0
    for line in s.splitlines(keepends=True):
        if _maybe(line):
            hits += [secrets.Hit(h.kind, h.start + pos, h.end + pos, h.value) for h in secrets.find(line)]
        pos += len(line)
    return hits


# ── what was found ────────────────────────────────────────────────────────────

@dataclass
class Found:
    kind: str
    fingerprint: str
    files: set[str] = field(default_factory=set)
    first: float = 0.0
    last: float = 0.0
    status: str = "found"   # found (dry run) · stored · refused

    def saw(self, where: str, at: float) -> None:
        self.files.add(where)
        self.first = min(self.first, at) if self.first else at
        self.last = max(self.last, at)


@dataclass
class Run:
    apply: bool
    keychain: object = None
    found: dict[str, Found] = field(default_factory=dict)
    stored: set[str] = field(default_factory=set)
    refused: set[str] = field(default_factory=set)
    skipped: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    scanned: int = 0
    db_seq: int = 0           # the last event read; events are never rewritten by the daemon
    wal_pending: bool = False   # masked rows whose old pages may still be in the WAL
    errors: list[str] = field(default_factory=list)

    def hit(self, h: secrets.Hit, where: str, at: float) -> str | None:
        """The placeholder that replaces `h`, or None to leave it where it is."""
        service = h.service
        f = self.found.setdefault(service, Found(h.kind, secrets.fingerprint(h.value)))
        f.saw(where, at)
        if not self.apply:
            return None
        if service not in self.stored and service not in self.refused:
            try:
                self.keychain.store(service, h.value)
                self.stored.add(service)
            except Exception as exc:
                self.refused.add(service)
                self.errors.append(f"keychain refused {service}: "
                                   f"{exc if isinstance(exc, secrets.KeychainError) else type(exc).__name__}")
        if service in self.refused:
            f.status = "refused"
            return None
        f.status = "stored"
        return secrets.placeholder(h.kind, service, value=h.value)


class _Cursor:
    """One file or row being read: where it is and how recent this part is."""

    def __init__(self, run: Run, where: str, at: float):
        self.run, self.where, self.at = run, where, at
        self.changed = False

    def text(self, s: str, skip: int = 0) -> str:
        hits = [h for h in _find(s) if h.start >= skip]
        if not hits:
            return s[skip:]
        out, pos = [], skip
        for h in hits:
            out.append(s[pos:h.start])
            r = self.run.hit(h, self.where, self.at)
            if r is None:
                out.append(h.value)
            else:
                out.append(r)
                self.changed = True
            pos = h.end
        out.append(s[pos:])
        return "".join(out)

    def json(self, v, key: str | None = None, args: bool = False):
        if isinstance(v, str):
            if (v.startswith("data:") and secrets._DATA_URL.fullmatch(v)) or (
                    len(v) > 1024 and _BLOB.fullmatch(v)):
                return v
            if key is None:
                return self.text(v)
            # `"api_key": "…"` is two strings once parsed; put the name back in
            # front so the key=value family still sees it, then take it off.
            prefix = f"{key}: "
            return self.text(prefix + v, len(prefix))
        if isinstance(v, list):
            return [self.json(x, args=args) for x in v]
        if isinstance(v, dict):
            # An inline image or document is long and random, and not a key;
            # neither is a reasoning block the provider encrypted, nor an id.
            raw = v.get("type") == "base64"
            return {k: x if (raw and k == "data") or k in _OPAQUE_KEYS or (k in _ID_KEYS and not args)
                    else self.json(x, k, args or k in _ARG_KEYS)
                    for k, x in v.items()}
        return v


def _ids(v, args: bool = False):
    """The ids the API checks, in order: tool_use.id, tool_result.tool_use_id,
    message.id, a Codex call_id, and the uuids that chain the lines."""
    if isinstance(v, list):
        for x in v:
            yield from _ids(x, args)
    elif isinstance(v, dict):
        if not args:
            if v.get("type") in ("tool_use", "server_tool_use"):
                yield v.get("id")
            if isinstance(v.get("message"), dict):
                yield v["message"].get("id")
            for k in ("tool_use_id", "call_id", "uuid", "parentUuid", "sessionId", "session_id", "requestId"):
                if k in v:
                    yield v[k]
        for k, x in v.items():
            yield from _ids(x, args or k in _ARG_KEYS)


def _ids_kept(before, after) -> bool:
    """False when masking changed an id, which could leave one the API refuses
    (`^[A-Za-z0-9_-]+$`): the line is then kept as it was rather than written broken."""
    return list(_ids(before)) == list(_ids(after))


def _when(obj, fallback: float) -> float:
    if isinstance(obj, dict):
        ts = obj.get("timestamp") or obj.get("ts")
        if isinstance(ts, (int, float)):
            return float(ts) / (1000 if ts > 1e11 else 1)
        if isinstance(ts, str):
            try:
                return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
    return fallback


# ── files ─────────────────────────────────────────────────────────────────────

def _scrub_jsonl(run: Run, where: str, text: str, mtime: float) -> tuple[str, bool]:
    lines = text.split("\n")
    changed = False
    for i, line in enumerate(lines):
        if not line.strip() or not _maybe(line):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            # A torn last line, or not JSON after all: mask it as text.
            c = _Cursor(run, where, mtime)
            new = c.text(line)
        else:
            c = _Cursor(run, where, _when(obj, mtime))
            masked = c.json(obj)
            if c.changed and not _ids_kept(obj, masked):
                run.errors.append(f"{where}:{i + 1}: masking would break an id; line left as it was")
                continue
            new = _dumps(masked, separators=(",", ":")) if c.changed else line
        if c.changed:
            lines[i] = new
            changed = True
    return "\n".join(lines), changed


def _write(path: Path, data: bytes, before: os.stat_result) -> bool:
    """Replace `path` with `data` atomically, unless it changed since `before`."""
    tmp = path.with_name(f".{path.name}.scrub-{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, before.st_mode & 0o777)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        now = os.stat(path)
        if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            tmp.unlink()
            return False
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # Keep the time it was last written: session lists sort by it.
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    return True


def _write_in_place(path: Path, data: bytes, before: os.stat_result) -> bool:
    """`_write` for a log: the same file written over, unless it changed
    since `before`.

    A log is kept open by the process writing it — the daemon's own, the
    ones launchd or a holder gives a child as its stdout and stderr — and
    that process goes on writing to the file it opened. A new file put in
    its place by a rename would get none of those lines, and they would go
    with the old one. Written over, the path and the open file stay one
    file, and what is appended next lands after the masked text.
    """
    fd = os.open(path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    try:
        now = os.fstat(fd)
        if (now.st_ino, now.st_size, now.st_mtime_ns) != (before.st_ino, before.st_size, before.st_mtime_ns):
            return False
        os.lseek(fd, 0, os.SEEK_SET)
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.ftruncate(fd, len(data))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    return True


def scrub_file(run: Run, path: Path, now: float) -> os.stat_result | None:
    """Scan (and with --apply, rewrite) one file. Its stat after, or None if left."""
    st = path.stat()
    if now - st.st_mtime < LIVE_SECONDS:
        run.skipped.append(str(path))
        return None
    run.scanned += 1
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="surrogateescape")
    where = str(path)
    if path.suffix == ".jsonl":
        new, changed = _scrub_jsonl(run, where, text, st.st_mtime)
    else:
        c = _Cursor(run, where, st.st_mtime)
        new = c.text(text)
        changed = c.changed
    if not changed:
        return st
    write = _write_in_place if path.suffix == ".log" else _write
    if not write(path, new.encode("utf-8", errors="surrogateescape"), st):
        run.skipped.append(str(path))
        return None
    run.changed.append(where)
    return path.stat()


# ── the database ──────────────────────────────────────────────────────────────

def _dumps(obj, **kw) -> str:
    """JSON as the CLIs write it; a lone surrogate, which UTF-8 cannot hold, escaped.

    For a file, which keeps the bytes that were not UTF-8 as they were (read
    and written with `surrogateescape`). A row of the database is written
    with `utf8.dumps`: SQLite takes no such byte either."""
    out = json.dumps(obj, ensure_ascii=False, **kw)
    try:
        out.encode("utf-8", errors="surrogateescape")
    except UnicodeEncodeError:
        out = json.dumps(obj, **kw)
    return out


def scrub_db(run: Run, path: Path, after_seq: int = 0, wal_pending: bool = False) -> None:
    """The daemon's events and chat previews.

    Read without a lock, written in one short transaction: the daemon's own
    connection waits five seconds for a lock before it gives up, so the
    minutes a full read takes must not be spent holding one.
    """
    run.db_seq = after_seq
    if not path.exists():
        return
    where = str(path)
    if run.apply:
        con = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    else:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30, isolation_level=None)
    try:
        updates: list[tuple[str, str, str, str, object]] = []   # table, column, old, new, key
        refused = set(run.refused)
        if con.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0] < after_seq:
            after_seq = run.db_seq = 0      # a new database: start over
        for seq, payload, ts in con.execute(
                "SELECT seq, payload, ts FROM events WHERE seq > ? ORDER BY seq", (after_seq,)):
            run.scanned += 1
            run.db_seq = seq
            if not _maybe(payload):
                continue
            c = _Cursor(run, where, ts)
            try:
                obj = json.loads(payload)
            except ValueError:
                new = c.text(payload)
            else:
                masked = c.json(obj)
                if c.changed and not _ids_kept(obj, masked):
                    run.errors.append(f"{where}: event {seq}: masking would break an id; left as it was")
                    continue
                new = utf8.dumps(masked) if c.changed else payload
            if c.changed:
                updates.append(("events", "payload", payload, new, seq))
        for cid, title, preview, at in con.execute(
                "SELECT id, title, last_preview, updated_at FROM chats").fetchall():
            for column, value in (("title", title), ("last_preview", preview)):
                c = _Cursor(run, where, at or 0.0)
                new = c.text(value or "")
                if c.changed:
                    updates.append(("chats", column, value, new, cid))
        if not run.apply:
            return
        if updates:
            key = {"events": "seq", "chats": "id"}
            # Overwritten payloads are zeroed, not left in free space.
            con.execute("PRAGMA secure_delete=ON")
            con.execute("BEGIN IMMEDIATE")
            for table, column, old, new, k in updates:
                # Only if it is still what was read; a preview the daemon has
                # moved on from is read again next time.
                con.execute(f"UPDATE {table} SET {column} = ? WHERE {key[table]} = ? AND {column} IS ?",
                            (new, k, old))
            con.execute("COMMIT")
            run.changed.append(where)
        if run.refused - refused:
            run.db_seq = after_seq      # a key still in there: read it all again next time
        # Move the new pages into the file and empty the WAL that still holds
        # the old ones. Each try waits a second at most, so the daemon is never
        # kept from writing for long; one it cannot finish, the next run does.
        if not (updates or wal_pending):
            return
        con.execute("PRAGMA busy_timeout=1000")
        for _ in range(10):
            busy, _log, _done = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if not busy:
                break
            time.sleep(2)
        else:
            run.wal_pending = True
            run.errors.append(f"{where}: the WAL could not be emptied yet; the next run retries")
    except sqlite3.Error as exc:
        run.db_seq = after_seq
        run.wal_pending = wal_pending
        if con.in_transaction:
            con.execute("ROLLBACK")
        run.errors.append(f"{where}: {type(exc).__name__}")
    finally:
        con.close()


# ── state and report ──────────────────────────────────────────────────────────

def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {"files": {}, "secrets": {}}


def _merge(state: dict, found: dict[str, Found]) -> dict[str, Found]:
    """What earlier runs kept, joined with what this one saw."""
    out: dict[str, Found] = {}
    for service, s in state.get("secrets", {}).items():
        out[service] = Found(s["kind"], s["fingerprint"], set(s["files"]), s["first"], s["last"], s["status"])
    for service, f in found.items():
        old = out.get(service)
        if old is None:
            out[service] = Found(f.kind, f.fingerprint, set(f.files), f.first, f.last, f.status)
            continue
        old.files |= f.files
        old.first = min(old.first, f.first)
        old.last = max(old.last, f.last)
        if f.status != "found" and old.status != "stored":
            old.status = f.status
    return out


def _day(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M") if t else "?"


def render(all_found: dict[str, Found], run: Run) -> str:
    status = {"stored": "in keychain", "refused": "keychain refused — still in the files",
              "found": "dry run — not stored yet"}
    lines = [
        "# Keys found in chat history",
        "",
        f"Last run {_day(time.time())} ({'apply' if run.apply else 'dry run'}). "
        "Every key below was in a transcript, log or the chat database. Rotate it at its "
        "provider. The old value, until you delete it, is in the login keychain: "
        f"`security find-generic-password -s <service> -w{keychain_hint()}`.",
        "",
        "| kind | fingerprint | keychain service | files | first seen | last seen | keychain |",
        "|---|---|---|---|---|---|---|",
    ]
    for service, f in sorted(all_found.items(), key=lambda kv: (kv[1].kind, -kv[1].last)):
        lines.append(f"| {f.kind} | {f.fingerprint} | {service} | {len(f.files)} | "
                     f"{_day(f.first)} | {_day(f.last)} | {status[f.status]} |")
    if not all_found:
        lines.append("| — | — | — | 0 | — | — | — |")
    lines += ["", f"Scanned {run.scanned} files and rows, changed {len(run.changed)} files."]
    if run.skipped:
        lines += ["", f"## Skipped ({len(run.skipped)}) — written in the last {LIVE_SECONDS // 60} minutes, "
                  "next run takes them", ""]
        lines += [f"- {p}" for p in run.skipped]
    if run.errors:
        lines += ["", "## Problems", ""] + [f"- {e}" for e in run.errors]
    return "\n".join(lines) + "\n"


# ── the run ───────────────────────────────────────────────────────────────────

def run(home: Path, apply: bool, keychain=None, now: float | None = None) -> Run:
    rac = _rac(home)
    state_path = rac / STATE
    state = _load(state_path)
    fresh = state.get("rules") == _RULES
    done: dict[str, list[int]] = state.get("files", {}) if fresh else {}
    r = Run(apply, keychain or (secrets.default_keychain() if apply else None))
    now = time.time() if now is None else now

    scrub_db(r, rac / "db.sqlite", state.get("db_seq", 0) if fresh else 0,
             state.get("wal_pending", False))
    for path in targets(home):
        key = str(path)
        try:
            st = path.stat()
            if done.get(key) == [st.st_size, st.st_mtime_ns]:
                continue
            after = scrub_file(r, path, now)
        except Exception as exc:
            r.errors.append(f"{key}: {type(exc).__name__}")
            continue
        # A file is clean once every key in it is masked; one the keychain
        # refused is read again next time.
        if apply and after is not None and not any(
                key in r.found[s].files for s in r.refused):
            done[key] = [after.st_size, after.st_mtime_ns]

    all_found = _merge(state, r.found)
    rac.mkdir(parents=True, exist_ok=True)
    report = rac / REPORT
    report.write_text(render(all_found, r))
    os.chmod(report, 0o600)
    if apply:
        state = {
            "rules": _RULES,
            "files": done,
            "db_seq": r.db_seq,
            "wal_pending": r.wal_pending,
            "secrets": {s: {"kind": f.kind, "fingerprint": f.fingerprint, "files": sorted(f.files),
                            "first": f.first, "last": f.last, "status": f.status}
                        for s, f in all_found.items()},
        }
        tmp = state_path.with_name(f".{STATE}.tmp")
        tmp.write_text(json.dumps(state, indent=1))
        os.chmod(tmp, 0o600)
        os.replace(tmp, state_path)
    return r


def main(argv: list[str] | None = None, keychain=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m divan.scrub",
                                 description="Find keys in chat history; with --apply, keep them "
                                             "in the keychain and mask them.")
    ap.add_argument("--apply", action="store_true", help="store and rewrite (default: dry run)")
    ap.add_argument("--home", type=Path, default=Path.home(), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    r = run(a.home, a.apply, keychain)
    kinds: dict[str, int] = {}
    for f in r.found.values():
        kinds[f.kind] = kinds.get(f.kind, 0) + 1
    print(f"{'apply' if a.apply else 'dry run'}: scanned {r.scanned}, keys {len(r.found)} "
          f"({', '.join(f'{k} {n}' for k, n in sorted(kinds.items())) or 'none'}), "
          f"changed {len(r.changed)} files, skipped {len(r.skipped)} live, "
          f"keychain refused {len(r.refused)}")
    for e in r.errors:
        print("  " + e, file=sys.stderr)
    print(f"report: {_rac(a.home) / REPORT}")
    return 1 if r.refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
