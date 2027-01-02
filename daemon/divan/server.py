"""FastAPI + WebSocket server. One JSON protocol, see docs/PROTOCOL.md."""
from __future__ import annotations

import asyncio
import inspect
import ipaddress
import json
import logging
import mimetypes
import platform
import base64
import hashlib
import hmac
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import tempfile
import unicodedata
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import wraps
from weakref import WeakValueDictionary
from urllib.parse import unquote, urlsplit
from pathlib import Path
from weakref import WeakValueDictionary

from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.datastructures import UploadFile as StarletteUploadFile

from . import __version__
from .supervisor import supervisor
from .updater import Updater
from .config import CONFIG_DIR, Config, DB_PATH, SEEN_ADDRS_MAX, UPLOAD_DIR, Device, chat_scratch
from .db import DB
from . import agent_memory, askpass, hermes, secret_share, secret_values, secrets, utf8, vault as vaultmod, vault_lock
from .talk.service import TalkService, can_run as talk_can_run
from . import lang as langmod
from . import brand as brandmod
from . import plane_gateway as plane_gw
from . import accounts as acct
from . import pool as poolmod
from . import usage as usagemod
from .errors import Err
from . import agent_art, agents, projectmarks, tools
from . import fleet as fleetmod
from . import link as linkmod
from . import link_peer
from . import preview as previewmod
from .push import send_push
from .transcribe import (
    Busy as TranscriberBusy, available as transcribe_available, busy as transcribe_busy,
    dictate, disable as transcribe_disable, known as transcribe_known, transcribe,
    warm as transcribe_warm,
)
from . import attachments, config
from .attachments import FILES_CSP, KINDS, discard_views, media_type_of, normalize_image, peaks, served_inert, sniff
from .security import (ACCESS_EMAIL, SOCKET_PEER, ForgedTunnel, PathPolicy, TunnelAccess, TunnelGate,
                       TunnelLock, tunnel_via)
from . import workers
from . import screen as screenmod
from .office import DivanOffice, OfficeTap
from . import captcha as captchamod
from . import term as termmod
from . import ustabasi as ustabasimod
from . import residents as residentsmod
from . import meeting as meetingmod
from . import meeting_pdf
from . import naming
from . import divan as divanmod
from . import golive as golivemod
from . import boarddoor
from .session import (MAX_QUEUED, NEW_CHAT_TITLE, PROVIDER_FIELDS, PROVIDERS, TITLE_MAX, TITLE_SEP, SessionManager,
                      approval_gone, handoff_note, plain,
                      with_project)
from .providers.claude_models import live_models as claude_live_models
from .providers.codex import live_models as codex_live_models
from .providers import gemini as geminimod, strength
from .providers.demo import DemoProvider
from .providers.settings import model_effort, validate_limits

log = logging.getLogger("rac.server")

# How many archived chats `chat.list` sends when it is not told (see h_chat_list).
ARCHIVED_IN_LIST = 100

# How long a provider's model list is trusted before it is read again. The CLIs
# on this machine update themselves overnight, and a daemon that runs for weeks
# would otherwise offer the models of the week it started.
MODELS_TTL_S = 900.0
# `_auth`'s word for a socket that carried CF-Connecting-IP from a peer that is
# not loopback (security.tunnel_via): closed 1008, never told it was a token.
FORGED = "forged_tunnel"
# Two limit readings further apart than this do not measure one report-step.
STEP_PAIR_S = 600.0

# The upload is handed to the agent as a path, so there is no allowlist: a
# .pptx, a .zip or a .docx the agent could read perfectly well is just "file".
# The media kinds live in attachments.py, next to the other direction.

# Notification bodies, keyed by the UI language a device reported at `hello`.
# Only English is written here; a device that asks for a language this table
# does not carry is answered in English rather than refused.
# A banner is the chat's title over the start of its reply; iOS shows about
# two lines of it, and the rest is one tap away.
PUSH_TITLE_MAX = 80
PUSH_BODY_MAX = 180
PUSH_TEXT = {
    "en": {"approval": "Approval pending", "done": "Task finished", "report": "New message"},
}

# What the tunnel has to say for itself, in the same languages `hello` accepts.
# These are the one kind of push that is about the door rather than a chat, and
# the person reading it is deciding whether that was them — so it is written in
# the language they read fastest, and falls back to English the same way.
# A captcha an agent stopped at (captcha.py). Said in the reader's language
# because it is the one push that asks for their hands, not their attention.
CAPTCHA_PUSH_TEXT = {
    "en": "A captcha is waiting for you: {where}",
}
# The other two handovers (`divan handover`): a site's sign-in page, and a page
# asking for a one-time code. Pack key `handover_push`, by reason.
HANDOVER_PUSH_TEXT = {
    "en": {"login": "A sign-in is waiting for you: {where}",
           "code": "A code is waiting for you: {where}"},
}

# A phone paired through the link door (link.py). Sent to every phone that was
# already paired: a pairing nobody here made is the one thing about that door
# worth being woken for.
LINK_PUSH_TEXT = {
    "en": "A new device was paired with this computer: {name}",
}

# The chat a computer opens by itself, once, when its link door is open and no
# phone is paired with it (`offer_phone`): how to put it on a phone, for
# somebody who has only ever reached it from a browser. Step 3's button is the
# panel's, drawn under the message for its `origin` (docs/PROTOCOL.md): a QR
# code in the chat would be a code spent or stale ten minutes later. The phone
# app shows an origin it does not know as the words alone, which is all a
# phone that is reading this needs. Words in `phone_chat` of the pack.
PHONE_CHAT_TEXT = {
    "en": {
        "title": "Connect your phone",
        "text": (
            "1. On your iPhone, download [Divan AI](https://apps.apple.com/app/id6815430115) from the App Store.\n"
            "2. Open the app and tap **Pair now** at the bottom of the first screen (or **Add computer**, "
            "if the app already has one).\n"
            "3. Press **Show QR code** below and point the phone's camera at the code.\n"
            "4. Once connected, all your chats are on your phone too."),
    },
}
#: meta: the chat `offer_phone` opened, so that it is opened once, ever.
PHONE_CHAT_KEY = "phone_chat"

TUNNEL_PUSH_TEXT = {
    "en": {"new_address": "Tunnel: {name} connected from a new address, {addr}",
           "locked": "Tunnel: {addr} is locked out for 10 minutes after {n} wrong tokens."
                     " To lift it now, on the computer: divan unlock {addr}"},
}

# A sign-in about to end, and no Claude sign-in left at all (25 Dec 2026: the
# last one ran out at 11:16 and nothing ran on Claude for ten hours, though its
# end date was known). Pack key `signin_push`. `{label}` is the account's name
# on the accounts screen, never its e-mail (`_push_label`).
SIGNIN_PUSH_TEXT = {
    "en": {"days": "{label}: this sign-in ends within 3 days ({when}). Sign in again on this computer.",
           "day": "{label}: this sign-in ends within a day ({when}). Sign in again on this computer.",
           "none": "No Claude account is signed in: Claude chats cannot run ({label} was the last tried)."
                   " Sign in again on this computer."},
}
#: The countdown pushes, in days left: one when this little is left of a sign-in.
SIGNIN_WARN_DAYS = (3, 1)
#: meta: `<prefix><account id>` -> {"end": the end date told about, "days": the
#: last countdown sent for it}. A new sign-in has a new end and starts fresh.
SIGNIN_TOLD_KEY = "signin_end_push:"
#: meta: true while the phones were told no Claude account is signed in.
CLAUDE_OUT_KEY = "claude_signed_out_told"

# An update that could not be applied for hours (27 Dec 2026: three merges nobody
# pushed held every update for 65 hours, in a log line only). Pack key
# `update_push`. The other keys are `Updater.blockers()`'s own words, so that a
# pack can say them in its language.
UPDATE_PUSH_TEXT = {
    "en": {"held": "Divan has not been able to update itself for {hours} hours: {why}.",
           "uncommitted changes": "uncommitted changes", "unpushed commits": "unpushed commits",
           "a turn is running": "a turn is running"},
}
#: How long an update waits before the phones hear of it.
UPDATE_HELD_S = 6 * 3600
#: meta: {"since": when the update began to wait, "told": whether the phones were}.
UPDATE_HELD_KEY = "update_held"

# The Turkish texts come from the language pack (tr/daemon/server.json).
_TR = langmod.load("tr", "daemon/server")
if isinstance(_TR.get("push_text"), dict):
    PUSH_TEXT["tr"] = {**PUSH_TEXT["en"], **_TR["push_text"]}
if isinstance(_TR.get("captcha_push"), str):
    CAPTCHA_PUSH_TEXT["tr"] = _TR["captcha_push"]
if isinstance(_TR.get("handover_push"), dict):
    HANDOVER_PUSH_TEXT["tr"] = {**HANDOVER_PUSH_TEXT["en"], **_TR["handover_push"]}
if isinstance(_TR.get("tunnel_push"), dict):
    TUNNEL_PUSH_TEXT["tr"] = {**TUNNEL_PUSH_TEXT["en"], **_TR["tunnel_push"]}
if isinstance(_TR.get("signin_push"), dict):
    SIGNIN_PUSH_TEXT["tr"] = {**SIGNIN_PUSH_TEXT["en"], **_TR["signin_push"]}
if isinstance(_TR.get("link_push"), str):
    LINK_PUSH_TEXT["tr"] = _TR["link_push"]

# The languages a device may ask its notifications to be worded in (`hello`,
# `device.prefs`). English is the tables above; any other is its pack.
DEVICE_LANGS = ("en", "tr")


def _scripted(conns: dict, ws: WebSocket | None) -> bool:
    """Whether this socket is a script's, by its own `hello`: a name that is
    not the app's (`h_hello`). An agent here or on another computer."""
    conn = conns.get(ws) if ws is not None else None
    return conn is not None and conn.surface == ""


def _silent_reply(text: str | None) -> bool:
    """A hidden queue chat's turn that left nothing for the owner: its last
    reply is `[SILENT]` and nothing else (server.py, `_surface_notices`)."""
    return (text or "").strip().strip("`").strip().upper() == "[SILENT]"


def _bare_url(url: str) -> str:
    """An address without its query and fragment: a sign-in page's address can
    carry a one-time token, and the chat's log and a push have no use for it."""
    return re.split(r"[?#]", url or "", maxsplit=1)[0]


def _push_label(a) -> str:
    """An account's name for a push: its label, with anything that looks like
    an e-mail address taken out (a label is free text), else "Claude"."""
    label = " ".join(re.sub(r"\S+@\S+", "", str(getattr(a, "label", "") or "")).split())
    return label[:PUSH_TITLE_MAX] or "Claude"


def push_words(table: dict, pack_key: str, lang: str | None):
    """A push text in a device's language: the pack's words for `lang`
    (`<lang>/daemon/server.json`, key `pack_key`) as they are when the push
    goes out, else the table's own row for it, else English. A dict merges
    over English key by key, so a pack that lacks one message still sends it."""
    en = table["en"]
    lang = str(lang or "")
    if lang in ("", "en"):
        return en
    got = langmod.load(lang, "daemon/server").get(pack_key) if langmod.valid(lang, "daemon/server") else None
    if isinstance(en, dict):
        row = {**en, **table.get(lang, {})}
        if isinstance(got, dict):
            row.update({k: v for k, v in got.items() if k in en and isinstance(v, str) and v})
        return row
    return got if isinstance(got, str) and got else table.get(lang, en)


# How far a client may fall behind before it is cut loose, and how long one
# write may take before the socket counts as gone.
#
# A phone in a pocket, a laptop that slept, a NAT that dropped an idle flow:
# the socket still reads OPEN on both ends and a write into it blocks until the
# OS gives up, which is minutes. Broadcasting straight onto the sockets meant
# one such client stopped the whole house — every other device stopped
# receiving, and because the turn itself awaits its own events, the running
# turn stopped with it. That is the stream that "cuts off" in the middle of a
# long turn. So every client gets a queue and a writer of its own, and a client
# that cannot keep up is closed rather than waited for: it reconnects and asks
# for what it missed, which is a round trip, not a dead chat.
OUTBOX_MAX = 1024
REQUESTS_MAX = 32
#: How often a read of the company board (`board.*`) runs the queue mirror. The
#: board is polled every few seconds by every screen that shows it, and a
#: ticket's status does not need reading more often than this to move its card.
BOARD_MIRROR_EVERY_S = 5.0
#: How many writes to the company board one person may send in a minute, the
#: admin included. Nobody's hands are this fast; a loop in somebody's agent is,
#: and what it writes is everybody's board.
BOARD_WRITES_PER_MIN = 60
#: How often a person's daemon on a shared Mac asks its board socket for the
#: company's products (`sync_company`). With the revision it last had, so a
#: board nobody changed costs a few bytes; a new clone is seen within this.
COMPANY_EVERY_S = 30.0
#: How long the account list believes the answer to whether this daemon may
#: share a sign-in with the people of its Mac (`Server._mac_people`).
SHARE_RECHECK_S = 10 * 60
#: Every method a dev server may be asked with through /preview/<port>/.
PREVIEW_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]

# The largest attachment /upload takes, and the size it is read in.
UPLOAD_MAX = 100 * 1024 * 1024
UPLOAD_CHUNK = 1024 * 1024
UPLOAD_OVERHEAD = 1024 * 1024
UPLOAD_SLOTS = 4
UPLOAD_WAITERS = 4
UPLOAD_IDLE_SECONDS = 60
SEND_TIMEOUT_S = 20.0
# The longest message sent to a client that asked for parts (`?parts=1`) in
# one frame. Anything longer goes as consecutive `part` frames of at most this
# many characters, with a heartbeat's answer let through between them.
#
# Why (ticket #726, 28 Nov 2026): the reply to the phone's `chat.list` on
# connect was 1.3 MB in a single frame (999 chats). The server's WebSocket
# writes a frame whole and only makes the *next* send wait for the buffer to
# drain, so everything after it — the answer to the phone's own heartbeat
# included — waited for 1.3 MB to cross a link the phone was draining at
# ~50 KB/s. The phone saw no answer to its pings and redialled; the daemon saw a
# send take over SEND_TIMEOUT_S and dropped it; the new socket asked for the
# list again. In parts, each send waits for one part, not for the whole list,
# and the heartbeat is answered within one part's time.
PART_CHARS = 32 * 1024
# Answers that say "this socket is alive" and nothing else. They go out ahead of
# whatever is queued for the client (see Outbox).
URGENT_TYPES = {"ping"}
#: Answers that carry a secret on purpose, so the keychain masker leaves them alone.
UNSCRUBBED_TYPES = {"secret.copy", "vault.reveal"}


async def _body_chunks(request: Request, limit: int):
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, "request body too large")
        yield chunk


class Outbox:
    """One client's queue, with a lane in front of it.

    Replies and events share one queue so they keep their order (see
    `send_to`). A heartbeat's answer is the exception: it carries no state, so
    it cannot be overtaken or overtake anything that matters, and the phone
    buries a socket whose pings go unanswered for long enough. Behind a history
    replay, a long streamed turn or a large tool result, an answer queued in
    order waits for all of it to be written first — on a slow link that is the
    phone giving up on a socket that was working. So pings are answered from
    the front.

    Every message carries a label — what it is, "chat.list ok" or "event
    turn.delta" — so that a send that never finishes can be named in the log.
    """

    def __init__(self) -> None:
        self._urgent: deque[tuple[str, str]] = deque()
        self._normal: deque[tuple[str, str]] = deque()
        self._ready = asyncio.Event()

    def qsize(self) -> int:
        return len(self._normal) + len(self._urgent)

    def count(self, label: str) -> int:
        return sum(1 for _, lbl in self._normal if lbl == label)

    def put_nowait(self, msg: str, urgent: bool = False, label: str = "?") -> None:
        (self._urgent if urgent else self._normal).append((msg, label))
        self._ready.set()

    def urgent_now(self) -> tuple[str, str] | None:
        """An urgent message if one is waiting, without waiting for one: what
        goes out between the parts of a long message."""
        return self._urgent.popleft() if self._urgent else None

    async def get(self) -> tuple[str, str]:
        while not (self._urgent or self._normal):
            self._ready.clear()
            await self._ready.wait()
        return self._urgent.popleft() if self._urgent else self._normal.popleft()

# Where a socket came from, for the line written when it goes. The tailnet is
# Tailscale's CGNAT range and its IPv6 prefix; anything else that is not
# loopback is somebody on the same network.
_TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def _network(addr: str) -> str:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return "unknown"
    if ip.is_loopback:
        return "loopback"
    return "tailnet" if any(ip in n for n in _TAILNET) else "lan"


class Conn:
    """What is known about one socket, for the line written when it closes.

    A phone that reconnects ten times an hour can be told apart only by these:
    who closed it and with what code, how long it lived, which way it came in,
    and how long since its last `ping` was answered — a socket the phone gave up
    on mid-heartbeat looks nothing like one iOS took away in the background.
    """
    __slots__ = ("opened", "transport", "peer", "last_ping", "dropped", "parts",
                 "stuck", "surface", "via", "email")

    def __init__(self, via: str | None, peer: str, parts: bool = False,
                 email: str | None = None) -> None:
        self.opened = time.monotonic()
        self.transport = "tunnel" if via else "direct"
        self.peer = via if via else f"{peer} ({_network(peer)})"
        self.via: str | None = via
        self.email: str | None = email
        self.last_ping: float | None = None
        # Why the daemon closed it, when it was the daemon.
        self.dropped: str | None = None
        # The client takes a long message in `part` frames (see PART_CHARS).
        self.parts = parts
        # For a slow_send drop: the message whose send did not finish, its
        # size, and what had been sent before it (see Server._writer).
        self.stuck: str | None = None
        # Where this socket's person writes from, learned at `hello`: "phone",
        # "web", "" (a script naming itself something else), or None before
        # `hello`. Per-socket so scripts sharing a peer gateway credential
        # cannot mark browsers on that credential as a phone.
        self.surface: str | None = None

    def describe(self, code, reason: str) -> str:
        since = (f"{time.monotonic() - self.last_ping:.1f}s" if self.last_ping is not None
                 else "never")
        return (f"code={code} reason={reason!r} lifetime={time.monotonic() - self.opened:.1f}s "
                f"transport={self.transport} peer={self.peer} since_ping={since}"
                + (f" dropped_by_daemon={self.dropped}" if self.dropped else "")
                + (f" {self.stuck}" if self.stuck else ""))

# ── git status (for the panel) ───────────────────────────────────────────────
# The panel's project grid shows a branch, a dirty count and a last commit for
# every folder. `host.projects` does not carry that: the phone's folder picker
# would have to wait on 60 git calls for 19 folders. It is a separate request
# instead, answered from a thread pool behind a short-lived cache.
_GIT_TTL = 20.0
_git_cache: dict[str, tuple[float, dict]] = {}


def _git_info(path: str) -> dict:
    now = time.time()
    hit = _git_cache.get(path)
    if hit and now - hit[0] < _GIT_TTL:
        return hit[1]

    def run(*args: str) -> str | None:
        try:
            r = subprocess.run(("git", "-C", path, *args), capture_output=True,
                               text=True, timeout=3)
        except Exception:
            return None
        return r.stdout.strip() if r.returncode == 0 else None

    inside = run("rev-parse", "--is-inside-work-tree")
    if inside != "true":
        info = {"is_git": False}
    else:
        status = run("status", "--porcelain") or ""
        dirty = [ln for ln in status.splitlines() if ln.strip()]
        last = run("log", "-1", "--format=%s%x1f%an%x1f%ct")
        subject = author = None
        committed = None
        if last:
            bits = last.split("\x1f")
            subject = bits[0] if bits else None
            author = bits[1] if len(bits) > 1 else None
            try:
                committed = float(bits[2]) if len(bits) > 2 else None
            except ValueError:
                committed = None
        info = {
            "is_git": True,
            "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": len(dirty),
            "staged": sum(1 for ln in dirty if ln[:1] not in (" ", "?")),
            "untracked": sum(1 for ln in dirty if ln.startswith("??")),
            "subject": subject,
            "author": author,
            "committed_at": committed,
        }
    _git_cache[path] = (now, info)
    return info


def _common_git_dir(git: Path) -> Path | None:
    commondir = git / "commondir"
    if not commondir.is_file():
        return None
    try:
        rel = commondir.read_text(encoding="utf-8", errors="replace").strip()
        return (git / rel).resolve() if rel else None
    except OSError:
        return None


def _head_sha(root: Path | None) -> str | None:
    """The commit SHA `root` currently sits on, read directly off `.git`."""
    if root is None:
        return None
    try:
        git = root / ".git"
        if git.is_file():
            first = git.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
            if not first.startswith("gitdir:"):
                return None
            git = (root / first[7:].strip()).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if not head.startswith("ref:"):
            return head if re.fullmatch(r"[0-9a-f]{40,64}", head) else None
        ref = head[4:].strip()
        for base in (git, _common_git_dir(git)):
            if base is None:
                continue
            ref_file = base / ref
            if ref_file.is_file():
                val = ref_file.read_text(encoding="utf-8", errors="replace").strip()
                return val if re.fullmatch(r"[0-9a-f]{40,64}", val) else None
            packed = base / "packed-refs"
            if packed.is_file():
                for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line or line.startswith(("#", "^")):
                        continue
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40,64}", parts[0]):
                        return parts[0]
    except OSError:
        return None
    return None


#: Requests refused on a demo machine (`cfg.demo`), keyed by normalized handler
#: name (`typ.replace(".", "_")`).
_DEMO_DENIED: dict[str, tuple[str, str]] = {
    "screen_input": ("control_disabled", "remote control is not available in demo mode"),
    "screen_clipboard_get": ("control_disabled", "remote control is not available in demo mode"),
    "screen_clipboard_set": ("control_disabled", "remote control is not available in demo mode"),
    "term_open": ("terminal_disabled", "the terminal is turned off on this computer"),
    "term_write": ("terminal_disabled", "the terminal is turned off on this computer"),
    "term_resize": ("terminal_disabled", "the terminal is turned off on this computer"),
    "term_attach": ("terminal_disabled", "the terminal is turned off on this computer"),
    "term_close": ("terminal_disabled", "the terminal is turned off on this computer"),
    "term_list": ("terminal_disabled", "the terminal is turned off on this computer"),
    "account_export": ("forbidden", "sign-ins cannot be exported in demo mode"),
    "account_import": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_transfer_cleanup": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_login": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_login_submit": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_login_cancel": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_logout": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_delete": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_create": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_rename": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "account_share": ("forbidden", "sign-ins cannot be shared in demo mode"),
    "account_unshare": ("forbidden", "sign-ins cannot be shared in demo mode"),
    "account_forget": ("forbidden", "sign-ins cannot be changed in demo mode"),
    "tool_install": ("forbidden", "tools cannot be installed in demo mode"),
    "update_apply": ("forbidden", "updates cannot be applied in demo mode"),
    "ustabasi_add": ("forbidden", "the ticket queue is not available in demo mode"),
    "ustabasi_edit": ("forbidden", "the ticket queue is not available in demo mode"),
    "ustabasi_cancel": ("forbidden", "the ticket queue is not available in demo mode"),
    "ustabasi_restart": ("forbidden", "the ticket queue is not available in demo mode"),
    "ustabasi_priority": ("forbidden", "the ticket queue is not available in demo mode"),
    "ustabasi_delete": ("forbidden", "the ticket queue is not available in demo mode"),
    "ustabasi_note": ("forbidden", "the ticket queue is not available in demo mode"),
    "board_answer": ("forbidden", "the ticket queue is not available in demo mode"),
    "board_request_decide": ("forbidden", "production requests cannot be decided in demo mode"),
    "vault_reveal": ("forbidden", "the vault is not available in demo mode"),
    "vault_save": ("forbidden", "the vault is not available in demo mode"),
    "vault_delete": ("forbidden", "the vault is not available in demo mode"),
    "vault_code": ("forbidden", "the vault is not available in demo mode"),
    "vault_unlock": ("forbidden", "the vault is not available in demo mode"),
    "fleet_add": ("forbidden", "computers cannot be paired in demo mode"),
    "fleet_remove": ("forbidden", "computers cannot be unpaired in demo mode"),
    "agent_install": ("forbidden", "agents cannot be installed in demo mode"),
    "agent_remove": ("forbidden", "agents cannot be removed in demo mode"),
    "secret_put": ("forbidden", "secrets cannot be stored in demo mode"),
    "secret_copy": ("forbidden", "secrets are not available in demo mode"),
}

_CODEX_PERM = {"ask": "suggest", "plan": "suggest", "accept-edits": "auto-edit",
               "bypass": "bypass"}
_CLAUDE_PERM = {"suggest": "ask", "auto-edit": "accept-edits",
                "full-auto": "accept-edits", "bypass": "bypass"}
_PERM_RANK = {
    "plan": 0,
    "ask": 1, "suggest": 1,
    "accept-edits": 2, "auto-edit": 2,
    "full-auto": 3,
    "bypass": 4,
}


def _is_demo(srv: object) -> bool:
    return bool(getattr(getattr(srv, "cfg", None), "demo", False))


def _demo_refusal(norm: str, data: dict) -> tuple[str, str] | None:
    if norm in _DEMO_DENIED:
        return _DEMO_DENIED[norm]
    if norm == "screen_enable" and bool(data.get("enabled")):
        return ("forbidden", "remote control is not available in demo mode")
    if norm in ("routine_add", "routine_update") and bool(str(data.get("gate") or "").strip()):
        return ("forbidden", "gate commands are not available in demo mode")
    return None


def _own_task(srv: object, coro) -> asyncio.Task:
    """Start a task owned by the daemon rather than by one client socket."""
    task = asyncio.create_task(coro)
    state = getattr(srv, "__dict__", None)
    if isinstance(state, dict):
        owned = state.setdefault("_owned_tasks", set())
        owned.add(task)

        def done(t: asyncio.Task) -> None:
            owned.discard(t)
            if not t.cancelled():
                t.exception()

        task.add_done_callback(done)
    return task


def _perm_modes_for(srv: object, provider: str) -> list[str]:
    catalog_fn = getattr(srv, "catalog", None)
    custom_catalog = "catalog" in (getattr(srv, "__dict__", None) or {})
    if callable(catalog_fn) and (
        not isinstance(srv, Server) or custom_catalog or (hasattr(srv, "cfg") and hasattr(srv, "_models"))
    ):
        cat = catalog_fn().get("demo" if _is_demo(srv) else provider) or {}
        if cat.get("perm_modes"):
            return list(cat["perm_modes"])
    if _is_demo(srv):
        return list(DemoProvider.catalog().get("perm_modes") or ())
    cls = PROVIDERS.get(provider)
    return list((cls.catalog().get("perm_modes") if cls is not None else None) or ())


def _mapped_perm_mode(srv: object, provider: str, mode: str | None,
                      perm_modes: list[str] | None = None) -> str:
    """`mode` mapped onto `provider` without granting wider permissions."""
    if perm_modes is None:
        perm_modes = _perm_modes_for(srv, provider) or [
            "suggest" if provider == "codex" else "ask"
        ]
    if provider == "codex":
        mapped = _CODEX_PERM.get(mode or "", mode)
        if mapped in perm_modes:
            return mapped
        return "suggest" if "suggest" in perm_modes else perm_modes[0]
    mapped = _CLAUDE_PERM.get(mode or "", mode)
    if mapped in perm_modes:
        return mapped
    return "ask" if "ask" in perm_modes else perm_modes[0]


def _stricter_perm_mode(srv: object, provider: str, *modes: str | None) -> str | None:
    """The strictest non-empty mode among `modes`, mapped onto `provider`."""
    perm_modes = _perm_modes_for(srv, provider)
    candidates = [_mapped_perm_mode(srv, provider, m, perm_modes or None)
                  for m in modes if isinstance(m, str) and m]
    if not candidates:
        return None
    return min(candidates, key=lambda m: _PERM_RANK.get(m, 1))


async def _pace_outbox(srv: object) -> None:
    """Let connected writers drain between bulk broadcasts so a burst over
    many chats does not trip `OUTBOX_MAX`."""
    outbox = getattr(srv, "outbox", None)
    if not outbox:
        return
    await asyncio.sleep(0)
    for _ in range(5):
        if not any(q.qsize() >= OUTBOX_MAX // 2 for q in outbox.values()):
            return
        await asyncio.sleep(0.002)


def _latch_started_sha(srv: object) -> str | None:
    """Remember the initial commit of `updater.root` so a later pull on disk
    can be distinguished from the code this process started with."""
    up = getattr(srv, "updater", None)
    root = getattr(up, "root", None) if up is not None else None
    if root is None:
        return None
    resolved = root.resolve()
    held = getattr(srv, "_started_repo", None)
    if held is not None and held[0] == resolved:
        return held[1]
    sha = (((getattr(up, "state", None) or {}).get("local") or {}).get("sha")
           or _head_sha(resolved))
    if sha and isinstance(getattr(srv, "__dict__", None), dict):
        srv._started_repo = (resolved, sha)  # type: ignore[attr-defined]
    return sha


def _running_commit(srv: object) -> str | None:
    sha = _latch_started_sha(srv)
    return sha[:7] if sha else None


def _update_restart_owed(srv: object) -> bool:
    """Whether staged code or dependencies on disk await a daemon restart."""
    req = getattr(srv, "restart_requested", None)
    if req is not None and req.is_set():
        return False
    if getattr(srv, "_restart_owed", False):
        return True
    up = getattr(srv, "updater", None)
    if up is not None and (
        getattr(up, "_environment_lock", None) is not None
        or getattr(up, "_restart_owed", False)
    ):
        return True
    started = _latch_started_sha(srv)
    if not started or up is None:
        return False
    local = (((getattr(up, "state", None) or {}).get("local") or {}).get("sha")
             or _head_sha(getattr(up, "root", None)))
    return bool(local and local != started)


def _arm_owed_restart(srv: Any) -> None:
    """Schedule an owed update restart to run once chats and audio are free."""
    req = getattr(srv, "restart_requested", None)
    if getattr(srv, "stopping", False) or (req is not None and req.is_set()):
        return
    cur = getattr(srv, "_owed_restart_task", None)
    if cur is not None and not cur.done():
        return

    async def watch() -> None:
        poll_s = getattr(srv, "DRAIN_POLL_S", 1.0)
        while not getattr(srv, "stopping", False) and not (req is not None and req.is_set()):
            await asyncio.sleep(poll_s)
            if not _update_restart_owed(srv):
                return
            if getattr(srv, "draining", None):
                continue
            if not srv.sessions.pending() and not transcribe_busy():
                log.info("retrying owed update restart now that the daemon is idle")
                srv.begin_restart("update")
                return

    srv._owed_restart_task = _own_task(srv, watch())


def _tunnel_admitted(srv: object, via: str, email: str | None) -> bool:
    """Whether `via` and `email` (verified at the handshake when Access is on)
    still pass the current tunnel lists and lock."""
    cfg = getattr(srv, "cfg", None)
    if cfg is None:
        return True
    lock = getattr(srv, "tunnel_lock", None)
    if lock is not None and lock.locked_until(cfg.tunnel_key(via)) is not None:
        return False
    listed = cfg.tunnel_allows(via)
    want = cfg.tunnel_access()
    if want is None:
        return listed
    doors, emails = want
    if email is None or not any(a and TunnelAccess.TEAM.fullmatch(t) for t, a in doors):
        return False
    signs_in = bool(emails) and all(t and a for t, a in doors)
    if not listed and not signs_in:
        return False
    return not emails or email in emails


def _door_admitted(srv: object, dev: Device, via: str | None,
                   email: str | None = None) -> bool:
    """Whether `dev` is still paired and still allowed through its door."""
    cfg = getattr(srv, "cfg", None)
    if cfg is None:
        return True
    still_paired = getattr(srv, "_still_paired", None)
    if callable(still_paired):
        if not still_paired(dev.id):
            return False
    else:
        cfg.reload_devices()
        if dev.id not in cfg.devices:
            return False
    tunnel = bool(getattr(dev, "tunnel", False))
    if via is None:
        return not tunnel
    cfg.refresh_tunnel()
    return bool(tunnel and _tunnel_admitted(srv, via, email))


def account_operation(handler):
    """Serialize credential requests through thread completion and persistence."""
    @wraps(handler)
    async def serialized(self, dev, d, *args, **kwargs):
        account_id = d.get("account_id", "")
        if not isinstance(account_id, str):
            raise Err("account_gone", "that account was removed")
        if account_id not in self.accounts:
            return await handler(self, dev, d, *args, **kwargs)
        # A waiter keeps a strong reference, but arbitrary/deleted IDs must not
        # leave permanent entries in this request-controlled map.
        locks = self.__dict__.setdefault("_account_locks", WeakValueDictionary())
        lock = locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            return await acct.complete_on_cancel(handler(self, dev, d, *args, **kwargs))
    return serialized


def _pending_voice(files) -> bool:
    return any(isinstance(a, dict) and a.get("transcribing") is True for a in files or ())


class Server:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.db = DB(DB_PATH)
        # when Hermes's upkeep was last asked for, and the asking (`hermes_upkeep`)
        self._hermes_upkeep_at = self._hermes_curator_at = float("-inf")
        self._hermes_upkeep: asyncio.Task | None = None
        # Whether the items chats shared before this start are watched again
        # (`_keep_secret_values`).
        self._shares_seeded = False
        # The person's passwords, on the Vaultwarden account `[vault]` names.
        self.vault = vaultmod.Vault(lambda: self.cfg.vault)
        self.vault_lock = vault_lock.VaultLock(lambda: self.cfg.vault)
        self._vault_shown: dict[str, str] = {}  # item id -> the password last revealed, to mask
        self.policy = PathPolicy(cfg.allowed_roots, cfg.denied_paths)
        self.sessions = SessionManager(self.db, cfg, self.broadcast, self.notify,
                                       resolve_account=self._resolve_account_home,
                                       agent_prompt=self._agent_prompt,
                                       agent_installed=self._agent_installed,
                                       pool_pick=self._pool_pick,
                                       pool_next=self._pool_next_for,
                                       pool_on=self._pool_on,
                                       naming_env=self._naming_env,
                                       live_account=self._live_account)
        self.clients: dict[WebSocket, Device] = {}
        # The browsers relayed to a peer (`peer_ws`), and whose device each is:
        # a revoke closes these too.
        self.peer_socks: dict[WebSocket, Device] = {}
        self.peer_conns: dict[WebSocket, tuple[str | None, str | None]] = {}
        self.peer_streams: set[tuple[str, str | None, str | None, asyncio.Event]] = set()
        # The local-network addresses this daemon listens on (`bind = ["lan"]`),
        # set by whoever starts it. Told to the phone in `host.status`, which
        # tries them before the tailnet address it was paired with.
        self.lan_addrs: list[str] = []
        # One queue per connected client, drained by that client's own writer.
        self.outbox: dict[WebSocket, Outbox] = {}
        self.writers: dict[WebSocket, asyncio.Task] = {}
        self._dispatches: set[asyncio.Task] = set()   # requests being answered
        self._owned_tasks: set[asyncio.Task] = set()  # work that outlives a closed client socket
        self._send_dispatches: dict[str, set[asyncio.Task]] = {}  # survives socket reconnects
        self.conns: dict[WebSocket, Conn] = {}
        # device id -> when each of its recent `client.note`s arrived (monotonic).
        self._notes: dict[str, list[float]] = {}
        # (chat id, client id) -> the answer `chat.send` gave, or will give, for
        # that message: a resend of one the phone never heard the answer to is
        # answered from here instead of being run again (#292). Oldest first,
        # bounded; the delivery ledger is asked past that (see h_chat_send).
        self._sent: dict[tuple[str, str], asyncio.Future] = {}
        self._recovery: asyncio.Task | None = None
        self._recovery_chats: dict[str, asyncio.Task] = {}
        self._send_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._voicing: dict[str, asyncio.Task] = {}
        self.accounts: dict[str, acct.Account] = {}
        self._notice_state: dict | None = None
        #: The newest queue notification the follower has gone past (`follow_tickets`).
        self._followed_upto: int | None = None
        self._notice_lock = asyncio.Lock()
        self.logins: dict[str, acct.LoginSession] = {}
        self._installing: str | None = None
        # account id -> window -> last reported usage of the plan's limits,
        # reloaded from disk so a restart does not blank the ring out.
        self.limits: dict[str, dict[str, dict]] = self.db.load_limits()
        # Retired generations only protect providers that are still running.
        self._retired_limits: dict[tuple[str, int], dict[str, dict]] = {}
        self._quota_aliases: dict[tuple[str, int], dict[str, dict]] = {}
        # account id -> when the service was last asked about its plan.
        self._usage_asked: dict[str, float] = {}
        # Several sign-ins of one tool, driven as one. It reads the two
        # dictionaries above rather than keeping copies: an account is added or
        # a window fills, and the pool is already looking at the new answer.
        self.pool = poolmod.Pool(poolmod.Settings.from_dict(cfg.pool),
                                 lambda: self.accounts, self._limit_rows)
        # Sweeps in flight. Held onto because a task nobody references can be
        # collected mid-await, and this one is moving chats between accounts.
        self._sweeps: set[asyncio.Task] = set()
        # Every computer follows origin/main on its own. Set when an update has
        # been staged and the supervisor should take it from here.
        self.restart_requested = asyncio.Event()
        # Set while the daemon is waiting for its turns to finish so it can
        # stop without killing them. New turns are refused for as long as it
        # is: a restart that keeps accepting work never arrives.
        self.draining: dict | None = None
        self._drain: asyncio.Task | None = None
        self._restart_owed = False
        self._owed_restart_task: asyncio.Task | None = None
        # A restart is the one event this daemon cannot watch itself have: the
        # process that would report it is the process that ended. So it is
        # counted on the way back in, and the count outlives every one of them.
        self.started = time.time()
        self.restarts = int(self.db.meta_get("restarts", 0) or 0) + 1
        self.db.meta_set("restarts", self.restarts)
        self.db.meta_set("started_at", self.started)
        self.updater = Updater(
            cfg,
            # Queued messages and active transcription count: stopping drops
            # queued messages and disconnects clients while audio finishes.
            is_idle=lambda: self.sessions.pending_count() == 0 and not transcribe_busy(),
            announce=self._announce_update,
            request_restart=lambda: self.begin_restart("update"),
            record=lambda entry: self.db.meta_set("last_update", entry),
            last_update=self.db.meta_get("last_update"),
            held=self._update_held,
        )
        self._started_repo: tuple[Path, str] | None = None
        _latch_started_sha(self)
        self._load_accounts()
        # The other computers this one speaks for, and their credentials:
        # see fleet.py. Read from disk, never sent to a client.
        self.peers = fleetmod.Directory(CONFIG_DIR / "peers.json")
        # A port on loopback for every peer reached through its link door.
        self.link_peers = link_peer.Forwarder(self.peers)
        # Which peers are not answering, and sockets to them a browser left:
        # see fleet.Backoff and fleet.Spares.
        self.peer_backoff = fleetmod.Backoff()
        self.peer_spares = fleetmod.Spares()
        self.tunnel_lock = TunnelLock()
        self.tunnel_access = TunnelAccess()
        #: The link door and its tunnel's carrier, once `divan serve` has
        #: opened them (`link_opened`): what `pair.phone` and `offer_phone` ask
        #: about, not `link` in the file, which a restart may not have acted on.
        self.link_door = None
        self.link_carrier = None
        self.stopping = False
        self.plane_key = plane_gw.load_key(CONFIG_DIR / "plane-gate.key")
        # What a tunnel sign-in's browser token is derived from (`tunnel_pair`).
        self.pair_key = plane_gw.load_key(CONFIG_DIR / "tunnel-pair.key")
        from .plane_sync import PlaneSync
        self.plane_sync = PlaneSync(
            self.cfg, repos_for=lambda slug: list((self.db.divan.find_project(slug) or {}).get("repos") or []),
            is_allowed=lambda path: self.policy.is_allowed_cwd(path),
            state_path=CONFIG_DIR / "plane-sync.json")
        # Pushes about the tunnel, in flight. Not awaited where they are raised:
        # a handshake must not wait on Expo to be told it was refused.
        self._alerts: set[asyncio.Task] = set()
        self.app = FastAPI(title="divan")
        self._allow_cross_origin()
        # Added after CORS and therefore outermost: an address that is not
        # allowed in gets its 403 before anything here looks at the request.
        # Inside the tunnel's gate, outside CORS: previews on their own host
        # only, and nothing else on it (preview.HostGate, docs/PREVIEW.md).
        self.app.add_middleware(previewmod.HostGate, cfg=self.cfg)
        self.app.add_middleware(TunnelGate, cfg=self.cfg, access=self.tunnel_access)
        self.app.websocket("/ws")(self.ws_endpoint)
        # The realtime call: its own socket, behind the same doors (talk/service.py).
        self.talk = TalkService(self, CONFIG_DIR)
        self.app.websocket("/talk")(self.talk.endpoint)
        self.app.get("/health")(lambda: {"ok": True, "version": __version__})
        self.app.get("/lan/proof")(self.lan_proof)
        self.app.post("/tunnel/pair")(self.tunnel_pair)
        self._pairing = asyncio.Lock()
        # One notice at a time: its key is looked for and written in one step.
        self._noticing = asyncio.Lock()
        self._uploads = asyncio.Semaphore(UPLOAD_SLOTS)
        self._upload_admission = asyncio.Semaphore(UPLOAD_SLOTS + UPLOAD_WAITERS)
        self.app.post("/upload")(self.upload_request)
        self._note_lock = asyncio.Lock()
        self.app.post("/voice-note")(self.voice_note)
        # Dictation, which is an upload with nothing to upload: see `dictate`.
        self.app.post("/dictate")(self.dictate)
        self.app.post("/dictate/warm")(self.dictate_warm)
        # Meetings recorded in the panel, written down piece by piece (meeting.py).
        self.meetings = meetingmod.Meetings(CONFIG_DIR / "meetings", ask=self._meeting_ask,
                                            deliver=self._meeting_deliver, language=lambda: self.cfg.language)
        self.app.post("/meeting/start")(self.meeting_start)
        self.app.post("/meeting/chunk")(self.meeting_chunk)
        self.app.post("/meeting/end")(self.meeting_end)
        self.app.post("/meeting/speaker")(self.meeting_speaker)
        self.app.get("/meeting/list")(self.meeting_list)
        self.app.get("/meeting/get")(self.meeting_get)
        self.app.get("/meeting/people")(self.meeting_people)
        # Minutes from somebody else kept here but not yet in a chat (`sync_minutes`).
        self._unposted: set[str] | None = None
        self.app.post("/meeting/share")(self.meeting_share)
        self.app.get("/meeting/pdf")(self.meeting_pdf)
        self.app.get("/files")(self.files)
        # An agent's pictures (agent_art.py), behind the same header as /files.
        self.app.get("/agent-art")(self.agent_art_file)
        # The board's face: a pass for the Plane gateway on port + 1
        # (plane_gateway.py), and where that gateway answers for this page.
        self.app.get("/plane/pass")(self.plane_pass)
        from .peer_plane import Endpoint
        self.app.mount("/plane/forward", Endpoint(self))
        # Frames go over HTTP rather than the socket: a phone draws one with
        # <Image> and a browser with <img>, and neither wants base64 in a
        # websocket frame five times a second.
        self.app.get("/screen.jpg")(self.screen_jpg)
        # The office (office.py): every agent on this computer as a pixel
        # character. The page and its wasm are static and hold nothing; the
        # lines that fill it come from /office/stream, behind the token.
        self.office = OfficeTap()
        self.office_feed = DivanOffice(self.office, lambda: self.db.list_chats(include_archived=True),
                                       marks=self._office_logos)
        self._office_task: asyncio.Task | None = None
        self.app.get("/office/stream")(self.office_stream)
        self.app.get("/office/poll")(self.office_poll)
        self.app.post("/office/report")(self.office_report)
        self.app.get("/office/chat")(self.office_chat)
        self.app.post("/office/send")(self.office_send)
        self.app.post("/office/archive")(self.office_archive)
        self.app.get("/office/status")(self.office_status)
        self._mount_office()
        # Every other registered computer, on this page's own origin: a socket
        # and the HTTP routes above, relayed with this daemon's credential on
        # that computer (fleet.py). Before the panel, which would take any path.
        self.app.websocket("/peer/{peer_id}/ws")(self.peer_ws)
        self.app.websocket("/peer/{peer_id}/talk")(self.peer_talk)
        self.app.api_route("/peer/{peer_id}/{rest:path}", methods=["GET", "POST"])(self.peer_http)
        # A dev server on this computer's loopback, through this door
        # (preview.py, docs/PREVIEW.md). Before the panel, which would take any path.
        self.preview_key = previewmod.load_key(previewmod.key_path(CONFIG_DIR))
        self.preview_used = previewmod.Used()
        self.preview_clock = time.time
        self._preview_client: tuple[asyncio.AbstractEventLoop, object] | None = None
        self.app.api_route("/preview/{port}", methods=PREVIEW_METHODS)(self.preview_bare)
        self.app.api_route("/preview/{port}/{rest:path}", methods=PREVIEW_METHODS)(self.preview_http)
        self.app.websocket("/preview/{port}/{rest:path}")(self.preview_ws)
        self._mount_panel()
        # The board mirror runs one at a time (`_mirrored_queue`): two of them
        # over one database connection is what left the board a poll behind
        # with a card in the wrong column.
        self._mirror_lock = asyncio.Lock()
        # The company board (`board.*`): a board read runs the mirror at most
        # every `BOARD_MIRROR_EVERY_S` on this clock, and reads the production
        # requests at most every `golive.READ_EVERY_S`.
        self._board_clock = time.monotonic
        self._board_mirrored_at: float | None = None
        self._board_said: str | None = None
        # who -> the products the board last told them of, so a change in it
        # is one line in the log (`h_board_snapshot`).
        self._board_told: dict[str, tuple[str, ...]] = {}
        # person's key -> when each of their recent writes arrived, same clock.
        self._board_writes: dict[str, list[float]] = {}
        # The people who reach this board through a socket of their own
        # (`boarddoor.BoardDoor.sync` keeps it), by their key: they can be
        # handed an item as much as config.people can.
        self.door_people: list[str] = []
        self.golive = golivemod.GoLive(self.db.divan)
        # A person's daemon: the company board's revision and products as its
        # socket last said them (`sync_company`), and the last refusal logged.
        self._company: tuple[object, list[dict]] | None = None
        self._company_said = ""
        self._versions: dict | None = None
        # Whether transcription is installed, worked out on a thread: see
        # transcribe.available and learn_transcription.
        self._learning: asyncio.Future | None = None
        if not cfg.voice:
            transcribe_disable()
        # Live model lists per provider, the fetch in flight for each, and when
        # each list last arrived. Both fetches are local — Codex answers over its
        # app-server, Claude's comes out of the CLI binary — so they are cheap
        # enough to repeat, and neither is allowed to hold up a hello.
        self._models: dict[str, list[dict]] = {}
        self._model_tasks: dict[str, asyncio.Task] = {}
        self._models_at: dict[str, float] = {}
        # account id -> when the CLI last said it was signed in (`_signed_in`)
        self._live_checked: dict[str, float] = {}
        # Resident agents: their routines, the runs, and what each is doing now.
        self.residents = residentsmod.Scheduler(self.db.residents, ResidentHost(self),
                                                settles=not self.cfg.demo)
        self._presence: dict[str, dict] = {}
        self._presence_task: asyncio.Task | None = None
        self._presence_again = False
        self._creating = asyncio.Lock()
        # Shells on a pty (term.py), whose output goes only to the sockets
        # attached to each one rather than to every client.
        self.terms = termmod.Terms(
            self.send_to,
            lambda ws: q.count("event term.output") if (q := self.outbox.get(ws)) else 0,
        )
        # Captchas an agent handed to the phone (captcha.py).
        self.captchas = captchamod.Desk(self._captcha_told)

    def _allow_cross_origin(self) -> None:
        """Let a browser talk to a daemon that did not serve the page.

        The socket never needed this — WebSocket is not subject to the same
        origin rule — so everything the panel does over `/ws` worked, and the
        one thing it does over HTTP did not: dragging a file onto a chat sends
        `Authorization` with the POST, which makes the browser ask permission
        first, and nothing here answered the question. The answer is "failed to
        fetch", with no status code and nothing in the daemon's log, because the
        upload was never sent. That is every drop from `npm run dev`, and every
        drop onto a chat belonging to a second paired computer — the panel is
        served by one of them and talks to all of them.

        Any origin may ask, because asking is not the same as being answered:
        every route is guarded by a device token carried in a header, never by a
        cookie, so a page that does not have one gets the 401 it deserves.
        `allow_credentials` stays off for the same reason — there is no ambient
        credential here to attach, and leaving it on would forbid the wildcard.
        """
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
            # A file fetched for a download carries the name to save it under.
            expose_headers=["Content-Disposition"],
            max_age=600,
        )

    def _mount_panel(self) -> None:
        """Serve the desktop panel, when it has been built.

        Mounted last and at "/", so /ws, /health, /upload and /files still win —
        FastAPI matches routes in registration order. The bundle itself holds no
        secret: it asks for a token like any other client, so handing it to
        anyone who can reach the port costs nothing.
        """
        panel = Path(__file__).parent / "webui"
        if not (panel / "index.html").exists():
            return
        from fastapi.staticfiles import StaticFiles

        class Panel(StaticFiles):
            """The same files, with the caching said out loud.

            Starlette sends an ETag and a Last-Modified and no `Cache-Control`,
            and a browser given that is entitled to guess how long the page
            stays fresh — it guesses from the file's age, so the longer a panel
            goes unchanged the longer a new one takes to appear. That is how an
            updated daemon comes to serve a rebuilt panel to a browser quietly
            running last week's, with a hard reload as the only cure and nothing
            on screen to suggest it.

            `index.html` is the only file that has to be re-read to find the
            rest, so it is the only one that must never be cached. Everything
            under /assets/ is content-hashed by vite — a new build is a new
            filename — so those can be kept forever, which is what makes the
            uncached page cheap.
            """

            def file_response(self, full_path, stat_result, scope, status_code=200):
                r = super().file_response(full_path, stat_result, scope, status_code)
                name = Path(str(full_path)).name
                if "/assets/" in str(full_path).replace("\\", "/"):
                    r.headers["cache-control"] = "public, max-age=31536000, immutable"
                elif name in ("index.html", "build.json"):
                    r.headers["cache-control"] = "no-store, must-revalidate"
                else:
                    r.headers["cache-control"] = "no-cache"
                return r

        class Deep(Panel):
            """…and every address inside the panel is the panel.

            The panel has pages now — `/p/babysee/board`, `/machine/accounts`,
            `/chats/<id>` — and they are real paths rather than a query string,
            because a query string is not an address a person reads or a link
            anybody sends. Nothing of them is on disk: the browser routes them
            once the bundle is running.

            So a path that is not a file is the page itself. The check is
            deliberately narrow — a request for something under /assets/, or
            for anything with a file extension, is a miss and stays a 404, or a
            mistyped script tag would come back as HTML and fail three stacks
            deeper. Everything registered before this mount (/ws, /health,
            /upload, /files, /screen.jpg) wins on its own, as it always did.
            """

            async def get_response(self, path: str, scope):
                try:
                    return await super().get_response(path, scope)
                except StarletteHTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    tail = path.rsplit("/", 1)[-1]
                    if path.startswith("assets/") or "." in tail:
                        raise
                    return await super().get_response("index.html", scope)

        self.app.mount("/", Deep(directory=str(panel), html=True), name="panel")

    # ── tools (installing a CLI) ───────────────────────────────────────────────
    async def h_tool_status(self, dev: Device, d: dict) -> dict:
        tools.forget()
        return {"tools": [{"provider": p, "version": await tools.version_async(p),
                           "path": await tools.find_cli_async(p),
                           "login_methods": acct.methods_for(p)} for p in PROVIDERS],
                "npm": tools.npm_available(), "brew": tools.brew_available()}

    async def h_tool_install(self, dev: Device, d: dict, ws: WebSocket) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "tools cannot be installed in demo mode")
        provider = d.get("provider", "")
        if provider not in tools.PACKAGES and provider not in tools.CASKS:
            raise Err("unknown_tool", "unknown tool")
        if self._installing:
            raise Err("install_running", "an installation is already running")
        if await tools.find_cli_async(provider) and not d.get("force"):
            return {"provider": provider, "version": await tools.version_async(provider), "already": True}

        async def out(line: str) -> None:
            await self.send_to(ws, {"type": "event", "event": "tool.install.output",
                                    "chat_id": None, "seq": None,
                                    "data": {"provider": provider, "line": line},
                                    "ts": time.time()})

        self._installing = provider

        async def run() -> dict:
            try:
                res = await tools.install(provider, out)
            except Exception as exc:
                await out(f"\n{exc}\n")
                raise
            finally:
                self._installing = None
            self._versions = None                  # host.info reports the new version
            await self.broadcast({"seq": None, "chat_id": None, "event": "host.status",
                                  "data": await self.host_info_async(), "ts": time.time()})
            return res

        return await asyncio.shield(_own_task(self, run()))

    # ── accounts ───────────────────────────────────────────────────────────
    def _load_accounts(self) -> None:
        self.accounts = {a.id: a for a in acct.default_accounts()}
        for aid, raw in (self.cfg.accounts or {}).items():
            try:
                self.accounts[aid] = acct.Account(id=aid, **raw)
            except Exception as exc:
                log.warning("skipping stored account %s: %s", aid, exc)

    def _save_accounts(self) -> None:
        # TOML has no null: a field without a value is left out, not written.
        self.cfg.accounts = {
            a.id: {k: v for k, v in
                   {"provider": a.provider, "label": a.label, "home": a.home,
                    "created_at": a.created_at, "imported": a.imported,
                    "api_key": a.api_key, "expected_email": a.expected_email,
                    # the end of that key, which is nothing without it
                    "key_expires_at": a.key_expires_at if a.api_key else None,
                    "shared_with": a.shared_with or None}.items() if v is not None}
            # The built-in account has no folder of its own, but its key or
            # rejected login identity must outlive a restart all the same.
            for a in self.accounts.values() if a.home or a.api_key or a.expected_email
        }
        self.cfg.save()

    def _agent_prompt(self, chat: dict) -> str | None:
        aid = chat.get("agent_id")
        if not aid or self.cfg.demo:
            return None
        home = self._account(chat.get("account_id"), chat["provider"]).home
        if aid == agents.CREATOR_ID:
            return agents.builtin(home)["prompt"]
        a = agents.find(aid, home, chat.get("cwd"))
        if not a:
            return None
        prompt = agents.body(a["path"])
        res = self.db.residents.resident_by_home(chat["id"]) if chat.get("id") else None
        if res and res["agent_id"] == aid:
            prompt += "\n\n" + residentsmod.home_note(a.get("label") or a["name"], chat["provider"])
        return prompt

    def _agent_installed(self, chat: dict) -> bool:
        """Whether the chat's agent is a store pack's definition as this app
        wrote it, which is what lets the daemon change what the chat is
        started with (`hermes.py`). Not an agent of the person's own that
        carries the same name, wherever it is kept."""
        aid = chat.get("agent_id")
        if not aid or self.cfg.demo or aid == agents.CREATOR_ID:
            return False
        home = self._account(chat.get("account_id"), chat["provider"]).home
        return agents.is_store_bundle(agents.find(aid, home, chat.get("cwd")))

    async def h_lang_get(self, dev: Device, d: dict) -> dict:
        """A language pack for the phone app or the web panel (divan/lang.py):
        `{lang, names?}` -> `{lang, packs: {name: data}}`, client areas only."""
        return await asyncio.to_thread(langmod.client_packs, str(d.get("lang") or ""), d.get("names"))

    async def h_brand_get(self, dev: Device, d: dict) -> dict:
        """The computer's brand pack (divan/brand.py): `{have?}` ->
        `{version, brand, assets}`, empty when there is none or `have` is current."""
        have = d.get("have") if isinstance(d, dict) else None
        return await asyncio.to_thread(brandmod.get, have if isinstance(have, str) else None)

    async def h_agent_list(self, dev: Device, d: dict) -> dict:
        home = self._account(d.get("account_id"), d.get("provider", "claude")).home
        cwd = d.get("cwd") or None
        items = await asyncio.to_thread(agents.listing, home, cwd)
        return {"agents": items}

    async def h_agent_store(self, dev: Device, d: dict) -> dict:
        items = await asyncio.to_thread(agents.store, str(d.get("source") or ""))
        return {"sources": items}

    async def h_agent_install(self, dev: Device, d: dict) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "agents cannot be installed in demo mode")
        home = self._account(d.get("account_id"), d.get("provider", "claude")).home
        r = await asyncio.to_thread(agents.install, str(d.get("id") or ""), home)
        log.warning("agent installed: %s from %s by %s", r["name"], r["source"], dev.name)
        return r

    async def h_agent_remove(self, dev: Device, d: dict) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "agents cannot be removed in demo mode")
        # An agent on the roster goes off it whole, routines and all: a
        # definition removed under a resident left routines running for nobody.
        if self.db.residents.resident(f"user:{d.get('name')}"):
            return await self.h_agent_remove_resident(dev, {"agent_id": f"user:{d.get('name')}"})
        home = self._account(d.get("account_id"), d.get("provider", "claude")).home
        ok = await asyncio.to_thread(agents.uninstall, str(d.get("name") or ""), home)
        if not ok:
            raise Err("agent_not_removable", "that agent is not one this app installed")
        return {"removed": True}

    def _resolve_account_home(self, chat: dict) -> tuple[str | None, dict[str, str]]:
        """Where the account keeps its login, and the environment that carries
        it — an account signed in with a key has nothing on disk to point at."""
        if self.cfg.demo:
            return None, {}
        a = self._account(chat.get("account_id"), chat["provider"])
        if a.id in getattr(self, "_credential_writes", set()):
            raise Err("busy", "This sign-in is being replaced; retry the message shortly.")
        if a.expected_email and not a.logged_in:
            raise Err("no_credentials", "The sign-in identity does not match this account.")
        return a.home, a.env()

    def _naming_env(self, chat: dict) -> dict[str, str] | None:
        """Auxiliary work stays on the chat's provider and account. A blocked
        account gets no background calls and never falls back to another tool."""
        if self.cfg.demo:
            return None
        try:
            account = self._account(chat.get("account_id"), chat["provider"])
            if (account.id in getattr(self, "_credential_writes", set()) or acct.is_metered(account)
                    or self.pool.state(account.id, account.provider).blocked):
                return None
            return account.env()
        except (Err, KeyError):
            return None

    def _account(self, account_id: str | None, provider: str) -> acct.Account:
        """Resolve a chat's account. A missing id is refused rather than falling
        back to the machine login — silently using the wrong subscription is the
        exact failure this feature exists to prevent."""
        if not account_id:
            return self.accounts[acct.DEFAULT_ID + "-" + provider]
        a = self.accounts.get(account_id)
        if a is None:
            raise Err("account_gone", "that account was removed")
        if a.provider != provider:
            raise Err("account_provider", "that account belongs to a different tool")
        return a

    # ── fan-out ────────────────────────────────────────────────────────────
    def _remember_limits(self, event: dict, key: str | None = None) -> str | None:
        """Keep the last word on every plan window, on disk as well as in
        memory. A report only arrives while a turn is running, so what was
        remembered is all there is to show between turns — and after a restart
        it is all there is to show at all, until someone sends a message.

        `key` names the account outright, for a report that came from a turn no
        chat owns — the call's."""
        d = event.get("data") or {}
        if key is None:
            key = d.get("account_id")
        if key is None:
            chat = self.db.get_chat(event.get("chat_id") or "") or {}
            key = chat.get("account_id") or acct.DEFAULT_ID + "-" + (chat.get("provider") or "claude")
        rows = d.get("windows")
        # Whether this is the plan's whole answer or only the window the tool
        # singled out. Only the provider knows, so only the provider says: a
        # one-window list is indistinguishable from a complete list of one.
        complete = bool(d.get("windows_complete"))
        if not isinstance(rows, list) or not rows:
            # A provider that reports a single window, or a report from before
            # the daemon learned to read them all.
            rows = [{k: d.get(k) for k in ("window", "status", "utilization", "resets_at")}] \
                if d.get("window") else []
            complete = False
        now = time.time()
        # Overage is a property of the account, not of any one window, so every
        # row carries it and the app can read it off whichever row it shows.
        shared = {k: d.get(k) for k in
                  ("overage_status", "overage_resets_at", "overage_disabled_reason", "is_using_overage")
                  if d.get(k) is not None}
        if shared.get("is_using_overage"):
            # How long this report's word that paid usage covers sends stands.
            # Stamped now: a reading asked for later renews the row's `at` and
            # `resets_at` and keeps the flag, so neither can tell it then.
            shared["using_overage_until"] = poolmod.spending_ends(rows, now)
        kept = [{**shared, **r, "at": now} for r in rows if isinstance(r, dict) and r.get("window")]
        if not kept:
            return None
        generation = event.get("_quota_generation", self.db.quota_generation(key))
        current = generation == self.db.quota_generation(key)
        slot = (self.limits.setdefault(key, {}) if current else
                getattr(self, "_retired_limits", {}).get((key, generation)))
        if slot is None:
            return None
        self._learn_steps(slot, kept)
        for r in kept:
            slot[str(r["window"])] = r
        if complete:
            # Everything the plan has, as of now. A window that is not in it is
            # a window the tool has stopped having — an overage allowance that
            # was spent, a plan that changed — and keeping the last number
            # anybody saw for it means showing a full ring for days.
            fresh = {str(r["window"]) for r in kept}
            for gone in [w for w in slot if w not in fresh]:
                log.info("%s no longer reports %s — dropping it", key, gone)
                del slot[gone]
        try:
            if slot is self.limits.get(key):
                self.db.save_limits(key, kept, now, complete=complete)
        except Exception as e:
            log.warning("could not write down the plan's limits: %s", e)
        return key

    # How long a reading asked of the service is good for before it is asked
    # again, whoever asks: the poll, the panel, the account picker. Usage
    # tools asking every 30-60 s were held at 429 for hours; three minutes is
    # what the ones that were left alone use.
    USAGE_EVERY_S = 170.0

    async def _fresh_usage(self, key: str) -> None:
        """Ask the service where one sign-in's plan stands, and file the answer
        over what its last turn reported. Quietly does nothing for a sign-in
        that cannot be asked — a key, another tool, a token that has run out."""
        a = self.accounts.get(key)
        now = time.time()
        if a is None or now - self._usage_asked.get(key, 0.0) < self.USAGE_EVERY_S:
            return
        generation = self.db.quota_generation(key)
        self._usage_asked[key] = now
        try:
            rows = await asyncio.wait_for(asyncio.to_thread(usagemod.read, a), usagemod.wait_s(a))
        except Exception:
            return
        if (not rows or generation != self.db.quota_generation(key)
                or self.accounts.get(key) is not a):
            return
        slot = self.limits.setdefault(key, {})
        kept = []
        for r in rows:
            # Laid over the turn's own row, which also carries what only a turn
            # reports: the overage fields the pool reads off any window.
            old = slot.get(r["window"]) or {}
            row = {**old, **r, "at": now}
            # A turn that was refused is not refused for ever: the window it
            # was refused on has room again once the service says so.
            if r["utilization"] >= 1.0:
                row["status"] = "rejected"
            elif old.get("status") in (None, "rejected"):
                row["status"] = "allowed"
            kept.append(row)
        self._learn_steps(slot, kept)
        for r in kept:
            slot[r["window"]] = r
        try:
            self.db.save_limits(key, kept, now, complete=False)
        except Exception as e:
            log.warning("could not write down the plan's limits: %s", e)
        self._sweep_later(key)

    def _weekly(self, key: str) -> dict | None:
        """How much of its week one sign-in has used — the figure its own
        settings page shows. None where nothing current is known: a reading
        from before the window rolled over describes a week that has ended."""
        r = self.limits.get(key, {}).get("seven_day") or {}
        used, resets = r.get("utilization"), r.get("resets_at")
        if not isinstance(used, (int, float)):
            return None
        if isinstance(resets, (int, float)) and resets <= time.time():
            return None
        return {"account": key, "used": float(used), "resets_at": resets, "at": r.get("at")}

    @staticmethod
    def _learn_steps(previous: dict[str, dict], kept: list[dict]) -> None:
        """How far a window can move between two readings of it.

        The only thing the daemon cannot see is what happens between reports,
        and this is the measurement of it: the biggest jump one window has ever
        made on this account. A margin that size is the difference between
        stopping before the line and noticing after it. It is carried forward
        rather than recomputed, because the worst case is what matters and it
        may not happen again for days; a window rolling over is a drop, not a
        jump, and is ignored.
        """
        for r in kept:
            old = previous.get(str(r.get("window"))) or {}
            was, now_ = old.get("utilization"), r.get("utilization")
            step = old.get("step")
            if isinstance(step, (int, float)):
                step = min(float(step), poolmod.MAX_STEP)
            t0, t1 = old.get("at"), r.get("at")
            # Only two readings close together measure a step. Hours apart, the
            # jump is everything used meanwhile, here and elsewhere, not the
            # size of one report.
            close = (isinstance(t0, (int, float)) and isinstance(t1, (int, float))
                     and 0 <= t1 - t0 <= STEP_PAIR_S)
            if close and isinstance(was, (int, float)) and isinstance(now_, (int, float)) and now_ > was:
                jump = min(float(now_) - float(was), poolmod.MAX_STEP)
                step = jump if not isinstance(step, (int, float)) else max(float(step), jump)
            if isinstance(step, (int, float)):
                r["step"] = step

    def limits_for(self, account_id: str | None, provider: str = "claude") -> list[dict]:
        return self._limit_rows(account_id or acct.DEFAULT_ID + "-" + provider)

    def _limit_rows(self, key: str) -> list[dict]:
        return sorted(self.limits.get(key, {}).values(), key=lambda x: str(x.get("window")))

    #: How often the plans are asked for while anybody is looking.
    USAGE_POLL_S = 180.0

    def _limits_view(self) -> dict:
        return {k: sorted(v.values(), key=lambda x: str(x.get("window")))
                for k, v in self.limits.items()}

    async def usage_loop(self) -> None:
        """Keep every sign-in's figure current while a device is connected.

        A turn reports only the sign-in it runs on, so every other one showed
        whatever its own last turn said, hours or a day old. Each pass asks the
        service about all of them and tells the devices when anything moved."""
        def marks() -> dict:
            return {(k, w): (r.get("utilization"), r.get("status"), r.get("resets_at"))
                    for k, v in self.limits.items() for w, r in v.items()}
        while True:
            await asyncio.sleep(self.USAGE_POLL_S)
            # A restart can be called off, so draining skips a pass, never ends the loop.
            if self.draining or not self.clients:
                continue
            try:
                before = marks()
                keys = [k for k, a in self.accounts.items() if a.provider in ("claude", "gemini")]
                await asyncio.gather(*(self._fresh_usage(k) for k in keys), return_exceptions=True)
                if marks() != before:
                    await self.broadcast({"seq": None, "chat_id": None, "event": "limits.changed",
                                          "data": {"accounts": self._limits_view()}, "ts": time.time()})
            except Exception:
                log.exception("plan usage pass failed")

    async def h_limits_get(self, dev: Device, d: dict) -> dict:
        """What is known of every sign-in's plan. `fresh` asks the service
        about each of them first: the stored figure is only as new as the last
        turn that ran on that sign-in, and the account picker showed a
        five-hour window from the day before as `104% used`."""
        if d.get("fresh"):
            keys = [k for k, a in self.accounts.items() if a.provider in ("claude", "gemini")]
            await asyncio.gather(*(self._fresh_usage(k) for k in keys), return_exceptions=True)
        return {"accounts": {k: sorted(v.values(), key=lambda x: str(x.get("window")))
                             for k, v in self.limits.items()}}

    # ── the pool ───────────────────────────────────────────────────────────
    async def h_pool_get(self, dev: Device, d: dict) -> dict:
        """What the pool is set to, and where every sign-in stands under it."""
        return {"settings": self.pool.settings.to_dict(),
                "accounts": self.pool.states(d.get("provider"))}

    async def h_pool_set(self, dev: Device, d: dict) -> dict:
        """Change the pool. Only the keys that were sent move, so the phone can
        flip the switch without having to know the rest of the settings."""
        raw = {**self.pool.settings.to_dict(),
               **{k: v for k, v in d.items()
                  if k in ("enabled", "threshold", "thresholds", "use_overage",
                           "overage_by_account", "reserve", "order", "max_hops",
                           "wait_under_s")}}
        self.pool.settings = poolmod.Settings.from_dict(raw)
        self.cfg.pool = self.pool.settings.to_dict()
        self.cfg.save()
        await self.broadcast({"seq": None, "chat_id": None, "event": "pool.updated",
                              "data": {"settings": self.cfg.pool,
                                       "accounts": self.pool.states()}, "ts": time.time()})
        return {"settings": self.cfg.pool, "accounts": self.pool.states()}

    def _pool_on(self, chat: dict) -> bool:
        return self.pool.settings.enabled and not chat.get("pool_pinned")

    async def _pool_pick(self, chat: dict) -> str | poolmod.Wait | poolmod.Stop | None:
        """Which sign-in should this chat's next turn open on?

        None means "the one it is already on" — the answer for every chat while
        the pool is off, for a chat pinned to its account on purpose, and for
        one whose account still has room. Only a blocked account produces a
        move, and only to a sign-in that is actually signed in.

        The pool being on is the whole opt-in: a mode, not a per-chat setting
        anybody has to remember. `pool_pinned` is the way out of it, for the
        chat that has to stay on one sign-in.
        """
        provider = chat.get("provider") or "claude"
        current = chat.get("account_id") or acct.DEFAULT_ID + "-" + provider
        if current in getattr(self, "_credential_writes", set()):
            return poolmod.Wait(time.time() + 3600, True)
        if not self._pool_on(chat):
            return None
        if not self.pool.state(current, provider).blocked:
            return None
        # The stored reading is only as fresh as the last turn that ran here,
        # and the pool moving chats off is exactly what stops turns running
        # here. Ask the service before acting on it: a week reset early, or a
        # window that has room again, is only ever seen this way.
        await self._recheck_blocked(provider, [current])
        seen = time.time()
        if not self.pool.state(current, provider, seen).blocked:
            return None
        plan = await self._pool_plan(provider, current, blocked_at=seen)
        return await self._pool_other_tool(chat, plan)

    # A Claude permission mode, as the nearest Codex one that allows no more.
    CODEX_PERM = _CODEX_PERM
    # A Codex permission mode, back to the Claude/Gemini name.
    CLAUDE_PERM = _CLAUDE_PERM
    # Anything in the log that says the model already answered or acted here.
    SPOKEN = ("turn.done", "message.assistant", "tool.use")
    # Other tools a spent or signed-out chat can move to, in order.
    # A spoken chat skips Codex, which does not take a transcript handoff.
    FALLBACK_TOOLS = {
        ("claude", False): ("codex", "gemini"),
        ("claude", True): ("gemini",),
        ("gemini", False): ("claude", "codex"),
        ("gemini", True): ("claude",),
        ("codex", False): ("claude", "gemini"),
        ("codex", True): ("claude", "gemini"),
    }

    async def _pool_other_tool(self, chat: dict, plan, *, signed_out: bool = False):
        """`plan`, or another tool for a chat whose current tool's sign-ins are
        all spent for longer than the person waits on one (`wait_under_s`), or
        with no reset in sight: moving to another tool is for good.

        A Claude chat that has never run opens on Codex (Yakup, 4 Dec 2026). It
        has no conversation a move could lose; waiting hours for a reset is what
        lost the 3 Dec posts. "Never run" is read off the log, not off
        `turn.done` alone: a first turn that ended in an error, or was taken
        off its sign-in mid-way, has a conversation all the same.

        One that has a conversation, or finds no Codex, carries on on Gemini
        (owner, 7 Dec 2026), told to read the chat's transcript first
        (`handoff_note`), so nothing it did or read is lost. Spent or signed-out
        Gemini and Codex chats move to Claude or the remaining tool the same way.

        A chat of an agent goes only to a tool whose sign-in finds that agent,
        or it would quietly stop being it; Hermes, which every sign-in finds,
        goes on Gemini like any other chat (Yakup, 22 Dec 2026: a person's
        Hermes waited a day for Claude while Gemini was free), and the daemon's
        own memory digest attaches its prompt and memory tool on every provider.
        Only a subscription is moved to, never a key that bills per call (Yakup,
        5 Dec 2026). And only off a sign-in recorded as spent: a refusal that
        nothing on record backs ("usage limit" text and no window behind it)
        stops where it is, as it did before. A confirmed missing sign-in can
        use the same destinations without a quota reading."""
        if not signed_out and not (isinstance(plan, poolmod.Stop) or (
                isinstance(plan, poolmod.Wait) and not plan.stay
                and plan.until - time.time() > self.pool.settings.wait_under_s)):
            return plan
        provider = chat.get("provider") or "claude"
        current = chat.get("account_id") or acct.DEFAULT_ID + "-" + provider
        if not signed_out and not self.pool.state(current, provider).blocked:
            return plan
        agent_id = chat.get("agent_id")
        if agent_id == agents.CREATOR_ID:
            return plan
        spoken = bool(self.db.tail_events(chat["id"], self.SPOKEN, 1))
        for tool in Server.FALLBACK_TOOLS.get((provider, spoken), ()):
            aid = await self._pool_next(tool, set())
            if not aid:
                continue
            if agent_id and agent_id != agent_memory.DIGEST_ID \
                    and not agents.find(agent_id, self.accounts[aid].home, chat.get("cwd")):
                continue
            perm = Server.CLAUDE_PERM.get(chat.get("perm_mode"), chat.get("perm_mode"))
            if tool == "claude":
                from .providers import claude as claudemod
                cat = claudemod.ClaudeProvider.catalog()
                return {"account_id": aid, "provider": "claude", "model": cat["models"][0]["id"],
                        "effort": chat.get("effort") if chat.get("effort") in claudemod.EFFORTS else None,
                        "handoff": self._handoff_note(chat),
                        "perm_mode": perm if perm in claudemod.PERM_MODES else "ask"}
            if tool == "gemini":
                return {"account_id": aid, "provider": "gemini", "model": geminimod._default_model(),
                        "effort": None, "handoff": self._handoff_note(chat),
                        "perm_mode": perm if perm in geminimod.PERM_MODES else "ask"}
            from .providers import codex
            return {"account_id": aid, "provider": "codex", "model": codex._default_model(),
                    "effort": chat.get("effort") if chat.get("effort") in codex.EFFORTS else None,
                    "perm_mode": self.CODEX_PERM.get(chat.get("perm_mode"), "suggest")}
        return plan

    def _handoff_note(self, chat: dict) -> str | None:
        """`handoff_note` for the transcript of the session the chat is on now,
        or None where it has none on disk (the recap is used then).

        A copy in the chat's own scratch folder is what the note names: the
        transcript sits in the old account's folder, where Gemini's file tools
        cannot reach, and the scratch folder is in its workspace."""
        provider = chat.get("provider") or "claude"
        account = chat.get("account_id") or acct.DEFAULT_ID + "-" + provider
        try:
            sid = chat.get("provider_session_id") or json.loads(
                chat.get("session_ids") or "{}").get(f"{provider}:{account}")
        except ValueError:
            sid = None
        a = self.accounts.get(account)
        if provider == "gemini":
            # agy keeps a conversation as protobuf rows in SQLite, nothing a
            # model reads: the chat's own log, tool calls and results included,
            # is what is handed on instead.
            return self._log_transcript(chat) if sid else None
        path = hermes.session_file(chat, sid, a.home if a else None) if sid else None
        if path is None:
            return None
        copy = chat_scratch(chat["id"]) / f"handoff-{provider}-{path.name}"
        try:
            shutil.copyfile(path, copy)
        except OSError as exc:
            log.warning("chat %s: could not copy its %s transcript: %s", chat["id"], provider, exc)
            return None
        return handoff_note(str(copy), provider)

    #: How much of a chat's own log is written out for the tool it moves to.
    LOG_TRANSCRIPT_EVENTS = 2000

    def _log_transcript(self, chat: dict) -> str | None:
        """`handoff_note` for the chat's own log written out as a transcript in
        its scratch folder: what was said, and every tool call with its result
        as far as the log keeps it."""
        lines = []
        for e in self.db.recent_events(chat["id"], self.LOG_TRANSCRIPT_EVENTS):
            d = e.get("data") or {}
            if e["event"] == "message.user":
                lines.append(f"## User\n{d.get('text') or ''}")
            elif e["event"] == "message.assistant":
                lines.append(f"## Assistant\n{d.get('text') or ''}")
            elif e["event"] == "tool.use":
                lines.append(f"### Tool call {d.get('tool')}\n{json.dumps(d.get('input'), ensure_ascii=False)}")
            elif e["event"] == "tool.result":
                lines.append(f"### Result{' (error)' if d.get('is_error') else ''}\n{d.get('output') or ''}")
        if not lines:
            return None
        copy = chat_scratch(chat["id"]) / f"handoff-gemini-{chat['id']}.md"
        try:
            copy.write_text("\n\n".join(lines) + "\n", encoding="utf-8", errors="replace")
        except OSError as exc:
            log.warning("chat %s: could not write its transcript: %s", chat["id"], exc)
            return None
        return handoff_note(str(copy), "gemini")

    async def _recheck_blocked(self, provider: str, keys: list[str]) -> None:
        """Ask the service again about every one of these sign-ins whose stored
        reading says it is spent. A sign-in with room is not asked about at
        all, and `_fresh_usage` keeps a blocked one to one request per
        USAGE_EVERY_S; all of them are asked at once, so the wait is one
        request's timeout at most, however many there are."""
        now = time.time()
        blocked = [k for k in dict.fromkeys(keys) if self.pool.state(k, provider, now).blocked]
        if blocked:
            await asyncio.gather(*(self._fresh_usage(k) for k in blocked), return_exceptions=True)

    async def _pool_plan(self, provider: str, current: str,
                         blocked_at: float | None = None) -> "str | poolmod.Wait | poolmod.Stop":
        """What a chat on a spent sign-in does next.

        Prefer a short wait, then another sign-in, then the earliest reset.
        A limit that comes back within
        `wait_under_s` is waited out where it is — the session keeps its memory,
        which a move would throw away. Otherwise the next sign-in with room.
        With none left, the earliest moment any of them comes back, so the chat
        picks itself up then instead of stopping for good. Stop when no
        eligible account says when it will be back.

        `blocked_at` is when `_pool_pick` last read `current` as blocked by
        its stored windows. Only that caller passes it: after a provider
        refusal (`_pool_next_for`) the refusal itself is the evidence, and a
        sign-in whose windows show room must still be moved from.
        """
        now = time.time()
        st = self.pool.state(current, provider, now)
        if (blocked_at is not None and not st.blocked
                and self.pool.state(current, provider, blocked_at).blocked):
            # A known window reset between the caller's reading and this one
            # (a slow recheck in between). It has room again: stay.
            return current
        if st.until and 0 < st.until - now <= self.pool.settings.wait_under_s:
            return poolmod.Wait(st.until, True)
        nxt = await self._pool_next(provider, {current})
        if nxt:
            return nxt
        back = [s.until for s in (self.pool.state(a, provider, now) for a in self.pool.order(provider)
                                 if a == current or self.pool.allows_fallback(a))
                if s.blocked and s.until and s.until > now]
        return poolmod.Wait(min(back), False) if back else poolmod.Stop()

    # How long a "signed in" answer from the CLI is trusted before a turn asks
    # again. Asking costs a subprocess (~0.2 s), which a turn can afford once
    # in a while but not on every message of a busy chat.
    LIVE_TRUST_S = 120.0

    async def _signed_in(self, a: acct.Account, fresh: bool = False) -> bool:
        now = time.time()
        if not fresh and a.logged_in and now - self._live_checked.get(a.id, 0) < self.LIVE_TRUST_S \
                and not await asyncio.to_thread(acct.auth_broken, a, now):
            return True
        try:
            await asyncio.to_thread(acct.refresh, a)
        except Exception:
            return False
        self._live_checked[a.id] = now
        return a.logged_in

    async def _first_signed_in(self, provider: str, exclude: set[str]) -> str | None:
        """The best sign-in of this tool that is signed in: the pool's ranking
        of who has room first, then everything else in the accounts screen's
        order. None when there is none at all."""
        seen = set(exclude)
        order = self.pool.candidates(provider, exclude) + self.pool.order(provider)
        for aid in order:
            if aid in seen:
                continue
            seen.add(aid)
            a = self.accounts.get(aid)
            if (a is not None and a.provider == provider and self.pool.allows_fallback(aid)
                    and await self._signed_in(a) and self.pool.allows_fallback(aid)
                    and (not self.pool.settings.enabled or not self.pool.state(aid, provider).blocked)):
                return aid
        return None

    async def _unmetered_account(self, provider: str, exclude: set[str] = frozenset()) -> str | None:
        """The best signed-in subscription of this tool, for work nobody chose
        an account for: one with room first, a spent one rather than none (the
        pool waits for its reset), never a key that bills per call. None when
        there is none."""
        if aid := await self._first_signed_in(provider, set(exclude)):
            return aid
        for aid in self.pool.order(provider):
            a = self.accounts.get(aid)
            if (aid not in exclude and a is not None and self.pool.allows_fallback(aid)
                    and await self._signed_in(a) and self.pool.allows_fallback(aid)):
                return aid
        return None

    def _default_metered(self, provider: str) -> bool:
        a = self.accounts.get(acct.DEFAULT_ID + "-" + provider)
        return a is not None and acct.is_metered(a)

    async def _live_account(self, chat: dict, failed: bool = False) -> str | dict | None:
        """The replacement sign-in or provider for a chat, or None to stay.

        A chat never runs on a sign-in that cannot authenticate: one the CLI
        says is signed out, the computer's own when nobody signed it in, or one
        a turn was just refused on (`failed`) — that one is held as signed out
        until its stored credentials change. Pinning a chat to an account is
        about which plan pays, not about running on a dead one, so it does not
        keep a chat here either.
        """
        if self.cfg.demo:
            return None
        provider = chat.get("provider") or "claude"
        current = chat.get("account_id") or acct.DEFAULT_ID + "-" + provider
        a = self.accounts.get(current)
        if failed and a is not None:
            a.auth_failed_at = time.time()
            a.logged_in = False
            log.warning("account=%s failed to authenticate on a fresh process; held as signed out", a.id)
        elif a is not None and await self._signed_in(a):
            if provider == "claude":
                self._claude_out(False)
            return None
        nxt = await self._first_signed_in(provider, {current})
        if provider == "claude":
            self._claude_out(nxt is None, a)
        if nxt is None:
            log.warning("chat %s: account=%s is not signed in and no other %s account is",
                        chat.get("id"), current, provider)
            if chat.get("id") and self._pool_on(chat) and current not in getattr(self, "_credential_writes", set()):
                return await self._pool_other_tool(chat, None, signed_out=True)
        return nxt

    async def _pool_next_for(self, chat: dict) -> "str | poolmod.Wait | poolmod.Stop | None":
        """Where a chat whose turn has just been stopped should carry on.

        Split from `_pool_pick` because it is asked at a different moment and
        answers a different question: the decision to move has already been
        made and acted on, and all that is left is where to.
        """
        if not self._pool_on(chat):
            return None
        provider = chat.get("provider") or "claude"
        current = chat.get("account_id") or acct.DEFAULT_ID + "-" + provider
        live = self.sessions.sessions.get(chat.get("id"))
        if live and live._provider_quota_generation != self.db.quota_generation(current):
            # The refusal belongs to the provider that was stopped, not
            # necessarily to the newly verified sign-in now in its slot.
            return await self._pool_pick(chat) or current
        return await self._pool_other_tool(chat, await self._pool_plan(provider, current))

    async def _pool_next(self, provider: str, exclude: set[str]) -> str | None:
        """The next sign-in worth moving to, confirmed to still be signed in.

        The pool ranks accounts on what their plans last reported. Whether a
        sign-in is still valid is a different question and only the CLI can
        answer it, at the cost of a subprocess — so it is asked of candidates
        one at a time, best first, and only when somebody is about to be moved.
        """
        # A sign-in stored as spent may have room again by now; the ranking
        # below is only as good as the readings it ranks on.
        await self._recheck_blocked(provider, [a for a in self.pool.order(provider) if a not in exclude])
        for aid in self.pool.candidates(provider, exclude)[:self.pool.settings.max_hops]:
            a = self.accounts.get(aid)
            if a is None:
                continue
            try:
                await asyncio.to_thread(acct.refresh, a)
            except Exception:
                continue
            if (a.logged_in and self.pool.allows_fallback(aid)
                    and not self.pool.state(aid, provider).blocked):
                return aid
        return None

    def _sessions_on(self, account_key: str) -> list:
        """Every running chat on this sign-in that the pool may move."""
        out = []
        for cid, s in list(self.sessions.sessions.items()):
            if not s.is_busy():
                continue
            chat = self.db.get_chat(cid) or {}
            if chat.get("pool_pinned"):
                continue
            owner = s._provider_quota_owner
            if owner and owner.split(":", 1)[1] == account_key:
                out.append(s)
        return out

    async def _pool_sweep(self, account_key: str, generation: int | None = None) -> None:
        """A window just filled. Take every running chat off this sign-in.

        The report arrives on one chat's turn, but the limit belongs to the
        account, so every chat on it is equally out of plan. The idle ones are
        caught later, by `_pool_pick`, when their next turn opens; these are the
        ones that cannot wait, because they are mid-sentence.
        """
        try:
            a = self.accounts.get(account_key)
            current = self.db.quota_generation(account_key)
            slot = (self.limits.get(account_key, {}) if generation in (None, current) else
                    getattr(self, "_retired_limits", {}).get((account_key, generation)))
            if a is None or slot is None:
                return
            view = poolmod.Pool(self.pool.settings, lambda: self.accounts, lambda _: list(slot.values()))
            if not view.state(account_key, a.provider).blocked:
                return
            live = self._sessions_on(account_key)
            if not live:
                return
            # Stop first, choose afterwards. Working out where a chat goes next
            # means asking the CLI whether that sign-in is still signed in, and
            # that is a subprocess — half a second in which the model is still
            # generating on a plan that has already run out. When the user has
            # said not to spend past the plan, that half second is the whole
            # thing we are here to prevent. The session asks for itself, once
            # the model has actually stopped.
            for s in live:
                current = self.db.quota_generation(account_key)
                own_generation = s._provider_quota_generation
                own_slot = (self.limits.get(account_key, {}) if own_generation == current else
                            getattr(self, "_retired_limits", {}).get((account_key, own_generation)))
                same_plan = (slot is self.limits.get(account_key)
                             and getattr(self, "_quota_aliases", {}).get((account_key, own_generation)) is slot)
                if own_slot is slot or same_plan:
                    log.warning("pool: %s reads as spent, moving chat %s off it; readings %s",
                                account_key, s.chat_id, list(slot.values()))
                    await s.handover(None, "limit")
        except Exception:
            log.exception("the pool could not move a chat off %s", account_key)

    # ── stopping on purpose ────────────────────────────────────────────────
    # Killing the process is not a restart, it is a crash somebody chose. Each
    # chat's CLI is a child of this process, so every turn in flight dies with
    # it and a half-written answer is simply gone. Draining is the difference:
    # stop taking work, let what is running finish, then leave. The supervisor
    # (launchd with KeepAlive, start.ps1 on Windows) brings the daemon back on
    # the new code within seconds, and the clients reconnect on their own.

    FOLLOW_EVERY_S = 30.0
    FOLLOW_STATE = CONFIG_DIR / "ustabasi-follow.json"
    #: Which chat each queue notification went to, and which chat each ticket
    #: (or, for what has no project, the one general chat) has: kept on disk so
    #: a restart neither opens a second chat for a ticket nor posts the same
    #: notification twice.
    NOTICE_STATE = CONFIG_DIR / "ustabasi-notices.json"
    #: How many delivered notification ids are remembered. The cursor already
    #: keeps the follower past them; this only has to outlast a re-read.
    NOTICE_SENT_KEEP = 2000
    #: The general queue chat's title; the pack names it in Turkish.
    NOTICE_GENERAL = str(_TR.get("queue_chat_title") or "Ticket queue")
    NOTICE_AGENT = "user:hermes"

    async def follow_tickets(self) -> None:
        """Put what the ticket queue sends the owner into a chat.

        An agent that files a ticket used to say "I will tell you when it is
        done" and then could not: nothing woke it. This reads what the queue
        sent; a ticket filed from a chat (`card.origin_chat`) has the result sent
        into that chat as a message — the agent there picks it up and tells the
        person, who gets the chat's own notification for it. A question
        (`blocked`) never goes there: an old chat that does not carry the
        ticket's name is where #732, #733 and #735 waited for hours unseen, so
        it gets a Hermes chat of its own titled after the ticket, new or bumped
        to the top of the list. Everything else that needs the owner goes to a
        Hermes chat opened for its ticket (`_queue_chat`), so a push or a
        Telegram line is never the only place it is said.

        The place in the queue's notifications is kept on disk. The first run
        starts at the end: an old result is not news.
        """
        try:
            after = int(json.loads(self.FOLLOW_STATE.read_text()).get("after", -1))
        except Exception:
            after = -1
        while True:
            try:
                if after < 0:
                    after = await asyncio.to_thread(ustabasimod.newest_notification)
                    self.FOLLOW_STATE.write_text(json.dumps({"after": after}))
                self._followed_upto = after
                # A daemon on its way out starts no turns; a restart can be
                # called off, so draining skips a pass rather than ending the loop.
                if not self.draining:
                    last = await self._follow_pass(after)
                    if last != after:
                        after = last
                        self.FOLLOW_STATE.write_text(json.dumps({"after": after}))
                    self._followed_upto = after
            except Exception:
                log.exception("ticket follow pass failed")
            await asyncio.sleep(self.FOLLOW_EVERY_S)

    async def _follow_pass(self, after: int) -> int:
        """Deliver every notification newer than `after` once; the newest id read.

        A question (`blocked`) is put in its ticket's queue chat with a record
        of it (`_ask_record`): from then on it is Hermes's until it is handed to
        the owner (`ustabasimod.held`). One that cannot be put in a chat at all
        is handed to him at once, with one push.
        """
        got, last = await asyncio.to_thread(ustabasimod.followed, after)
        questions = (await asyncio.to_thread(ustabasimod.asks)
                     if any(f["kind"] == "blocked" and f["ticket"] for f in got) else {})
        for f in got:
            asks = f["kind"] == "blocked" and bool(f["ticket"])
            filed = (self.db.get_chat(f["chat"]) if f["chat"] and not asks
                     and f["kind"] in ustabasimod.FOLLOW_KINDS else None)
            # Filed by the agent of a queue chat out of sight: nobody there is
            # waiting for it, so it is told like any other notice, quietly.
            aside = bool(filed and filed.get("background")
                         and f["chat"] in self._notices()["chats"].values())
            if filed and not aside:
                try:
                    await self.h_chat_send(None, {"chat_id": f["chat"],
                                                  "text": ustabasimod.follow_message(f),
                                                  "client_id": f"ticket-notification:{f['id']}"})
                    log.info("ticket #%s %s: told chat %s", f["ticket"], f["kind"], f["chat"])
                except Exception:
                    log.exception("could not tell chat %s about ticket #%s", f["chat"], f["ticket"])
                continue
            # The same notification read twice — a cursor that did not reach the
            # disk before a restart — is posted once.
            if str(f["id"]) in self._notices()["sent"]:
                continue
            question = questions.get(int(f["ticket"])) if asks else None
            if question and f["id"] < (question.get("nid") or 0):
                question = None        # an earlier question's notice, read late
            if await self._handed_again(f, question):
                continue
            cid, shown = None, False
            try:
                cid = f["chat"] if aside else await self._queue_chat(
                    f["ticket"], f["title"], f["repo"], own=asks)
                lang = await asyncio.to_thread(ustabasimod.owner_language) or self.cfg.language
                # Out of the list (new, or put away since) stays out of it
                # until its agent needs the owner (`_surface_notices`); a
                # chat he has in front of him gets the notice in the open.
                chat = self.db.get_chat(cid) or {}
                hidden = bool(chat.get("archived"))
                if hidden and not chat.get("background"):
                    # Hidden again: what it said while in the list is old news.
                    said = self.db.tail_events(cid, ("message.assistant", "turn.done", "turn.error"), 1)
                    self._notices()["checked"][cid] = said[0]["seq"] if said else 0
                    self.db.update_chat(cid, background=1)
                    if s := self.sessions.peek(cid):
                        s.out_of_sight(True)
                if question:
                    self._ask_record(f, question, cid)
                try:
                    await self.h_chat_send(None, {"chat_id": cid, "quiet": hidden,
                                                  "text": ustabasimod.notice_message(f, lang, hidden)})
                except Exception:
                    # A notice that could not start is not one to lose out of sight.
                    if hidden:
                        await self._show_notice_chat(cid)
                        shown = True
                    raise
                if not question:
                    # Out of sight, it is his only if the turn about it needs him.
                    self._notices()["his"][str(f["id"])] = (
                        0 if hidden else time.time() if f["kind"] in ustabasimod.OUTCOMES else None)
                self._notice_sent(f["id"], cid)
                log.info("notification %s (#%s %s): told queue chat %s",
                         f["id"], f["ticket"], f["kind"], cid)
            except Exception:
                log.exception("could not put notification %s in a chat", f["id"])
                if question:
                    await self._no_chat_for(f, question, cid, shown)
                else:
                    self._notices()["his"][str(f["id"])] = time.time()    # nobody is on it
                    self._notices_save()
        await self._surface_notices()
        return last

    def _ask_record(self, f: dict, question: dict, cid: str) -> None:
        """Write down that this question is in this chat now, Hermes's to settle.

        `since` is where the chat stood before the notice went in: a turn that
        ends after it is the turn about this question (`_surface_notices`). A
        second question on the ticket (a new `block`) starts held again; the
        same one posted again keeps what was decided about it.
        """
        state = self._notices()
        key = str(int(f["ticket"]))
        rec = state["asks"].get(key)
        if rec and rec.get("block") == question["block"]:
            return
        last = self.db.tail_events(cid, self.TURN_EVENTS, 1)
        state["asks"][key] = {"block": question["block"], "nid": f["id"], "chat": cid,
                              "since": last[0]["seq"] if last else 0, "handed": ""}
        self._notices_save()

    def _hand_over(self, ticket, how: str) -> None:
        """Mark a ticket's question as the owner's now; `how` says what handed it."""
        rec = self._notices()["asks"].get(str(int(ticket)))
        if rec is not None and not rec.get("handed"):
            rec["handed"], rec["handed_at"] = how, time.time()
            self._notices_save()
            log.info("ticket #%s: question handed to the owner (%s)", ticket, how)

    async def _no_chat_for(self, f: dict, question: dict, cid: str | None, shown: bool) -> None:
        """A question that could not be put in a chat is the owner's at once, with one push.

        Nobody is on it: the board shows it to him from now on. A hidden chat
        the notice failed in was put in his list with its push already; a chat
        he can see gets the push; with no chat at all, the push stands alone.
        """
        state = self._notices()
        key = str(int(f["ticket"]))
        rec = state["asks"].get(key)
        if not rec or rec.get("block") != question["block"]:
            state["asks"][key] = rec = {"block": question["block"], "nid": f["id"], "chat": cid,
                                        "since": 0, "handed": ""}
        if rec.get("handed"):
            return
        self._hand_over(f["ticket"], "no_chat")
        if shown:
            return
        chat = self.db.get_chat(cid) if cid else None
        try:
            await self.notify("queue", chat or {
                "id": None, "title": f"#{f['ticket']} {f.get('title') or ''}".strip(),
                "last_preview": f.get("ask") or f.get("body") or ""})
        except Exception:
            log.exception("could not push ticket #%s's question", f["ticket"])

    async def _handed_again(self, f: dict, question: dict | None) -> bool:
        """Whether this `blocked` is a question already handed to the owner sent again.

        `ustabasi escalate` sends the question a second time, as the owner's,
        with a push of its own the daemon lets through. Hermes, who has it in
        his chat already (it is usually he who escalated it), is not told it a
        second time; the chat is put in the owner's list without another push,
        so what Hermes said about it is there when he opens it.
        """
        if not question or not question.get("escalated") or f["id"] == question.get("nid"):
            return False
        rec = self._notices()["asks"].get(str(int(f["ticket"])))
        if not rec or rec.get("block") != question["block"] or not rec.get("chat"):
            return False
        self._hand_over(f["ticket"], "escalated")
        cid = rec["chat"]
        chat = self.db.get_chat(cid)
        if chat and chat.get("archived"):
            await self._show_notice_chat(cid, push=False)
        self._notice_sent(f["id"], cid)
        log.info("notification %s (#%s): handed over already, not told to the chat again",
                 f["id"], f["ticket"])
        return True

    async def _surface_notices(self) -> None:
        """Bring a hidden queue chat to the person once its agent needs them.

        The owner, 14 Dec 2026: a queue chat he can see opens only when
        something is needed from him. So a queue chat works out of sight
        (`_queue_chat`, `_follow_pass`); its agent handles each notification
        through the queue and ends the turn with exactly `[SILENT]` when
        nothing is left for him. Any turn since the last look that ended
        otherwise — another reply, no reply, an error — puts the chat in his
        list with a push. Read from the chat's own events every pass, so
        neither a restart nor two turns in a row lose one.
        """
        state = self._notices()
        checked = state["checked"]
        questions = await self._open_questions()
        unread = {state["sent"].get(nid) for nid, since in state["his"].items() if since == 0}
        for cid in {*state["chats"].values(), *unread} - {None}:
            chat = self.db.get_chat(cid)
            if not chat:
                continue
            s = self.sessions.peek(cid)
            if not chat.get("background"):
                self._judge(cid, True)         # in his list: it asked him for approval, say
                await self._hand_over_in_sight(cid, chat, s, questions)
                continue
            if not chat.get("archived"):
                # Back already: he wrote in it, or it asked him for approval.
                self.db.update_chat(cid, background=0)
                if s:
                    s.out_of_sight(False)
                continue
            if chat.get("status") != "idle" or (s and s.is_busy()):
                continue
            recovering = getattr(self, "_recovery_chats", {}).get(cid)
            if recovering is not None and not recovering.done():
                # Every chat reads idle right after a start until the turn the
                # restart cut is taken back or resumed (`resume_interrupted`):
                # a notice that turn is still answering is not one left
                # unanswered (#271, 23 Dec 2026: shown a second after an update).
                continue
            since = int(checked.get(cid) or 0)
            events = sorted((e for e in self.db.tail_events(cid, self.TURN_EVENTS, limit=200)
                             if e["seq"] > since), key=lambda e: e["seq"])
            reply, needed, upto, asked, needed_at = None, False, since, None, since
            for e in events:
                if e["event"] == "message.user":
                    asked = e["seq"]
                    continue
                if e["event"] == "message.assistant":
                    reply = str((e["data"] or {}).get("text") or "")
                    continue
                if e["event"] != "turn.done" or not _silent_reply(reply):
                    needed, needed_at = True, e["seq"]
                reply, upto, asked = None, e["seq"], None
            if asked is not None:
                # Idle with a notice nothing answered: a turn that stopped at a
                # usage limit or with every account out ends without either event.
                needed, upto, needed_at = True, asked, asked
            if upto == since:
                continue
            self._judge(cid, needed)
            if needed:
                await self._show_notice_chat(cid, push=self._hands_over(cid, needed_at, questions))
            else:
                log.info("queue chat %s: handled, nothing for the owner", cid)
            checked[cid] = upto
            self._notices_save()

    def _judge(self, cid: str, his: bool) -> None:
        """The notices put in this chat out of sight are the owner's from now on
        (`_his_since`), or were never his."""
        state = self._notices()
        told = [n for n, since in state["his"].items() if since == 0 and state["sent"].get(n) == cid]
        for nid in told:
            state["his"][nid] = time.time() if his else None
        if told:
            self._notices_save()

    async def _show_notice_chat(self, cid: str, push: bool = True) -> None:
        """Put a hidden queue chat in the owner's list, with a push unless the
        question in it reached him with one already (`_hands_over`)."""
        chat = self.db.update_chat(cid, archived=0)
        if chat is None:
            return
        if s := self.sessions.peek(cid):
            s.out_of_sight(False)
        await self.broadcast({"seq": None, "chat_id": cid, "event": "chat.updated",
                              "data": chat, "ts": time.time()})
        if push:
            await self.notify("queue", chat)
        log.info("queue chat %s: needs the owner, shown", cid)

    #: What a queue chat's turns are read off: the notice, the reply, the end.
    TURN_EVENTS = ("message.user", "message.assistant", "turn.done", "turn.error", "pool.exhausted")

    async def _open_questions(self) -> dict[int, dict]:
        """The queue's open questions (`ustabasimod.asks`), with every record of
        a question no longer open dropped. Empty, dropping nothing, when the
        queue cannot be read."""
        state = self._notices()
        try:
            questions = await asyncio.to_thread(ustabasimod.asks)
        except Exception:
            log.exception("could not read the queue's open questions")
            return {}
        stale = [k for k, rec in state["asks"].items()
                 if (q := questions.get(int(k))) is None or q["block"] != rec.get("block")]
        for k in stale:
            del state["asks"][k]
        if stale:
            self._notices_save()
        return questions

    def _record_in(self, cid: str, questions: dict) -> tuple[int, dict, dict] | None:
        """The open question this chat holds: (ticket, record, question)."""
        for key, rec in self._notices()["asks"].items():
            q = questions.get(int(key))
            if rec.get("chat") == cid and q and q["block"] == rec.get("block"):
                return int(key), rec, q
        return None

    def _hands_over(self, cid: str, needed_at: int, questions: dict) -> bool:
        """A hidden queue chat whose turn needs the owner hands him the question
        it holds, if that turn came after the question went in. Whether that
        takes a push: not for a question somebody handed him with
        `ustabasi escalate`, nor for one the queue has reminded him of (the
        cap passed first), whose own push he has had."""
        found = self._record_in(cid, questions)
        if found is None:
            return True
        ticket, rec, q = found
        if needed_at <= int(rec.get("since") or 0):
            return True
        self._hand_over(ticket, "chat")
        return not (q.get("escalated") or q.get("reminded"))

    async def _hand_over_in_sight(self, cid: str, chat: dict, s, questions: dict) -> None:
        """A question in a queue chat the owner already has in his list.

        No `[SILENT]` there: once the agent's turn about it has ended (or it
        was left unanswered) with the ticket still blocked on it, it is his,
        and he hears so with one push. Read every pass from the chat's events,
        like the hidden ones.
        """
        found = self._record_in(cid, questions)
        if found is None:
            return
        ticket, rec, q = found
        if not self._is_held(q, rec):
            return
        if chat.get("status") != "idle" or (s and s.is_busy()):
            return
        recovering = getattr(self, "_recovery_chats", {}).get(cid)
        if recovering is not None and not recovering.done():
            return
        since = int(rec.get("since") or 0)
        events = sorted((e for e in self.db.tail_events(cid, self.TURN_EVENTS, limit=200)
                         if e["seq"] > since), key=lambda e: e["seq"])
        ended = any(e["event"] in ("turn.done", "turn.error", "pool.exhausted") for e in events)
        left = bool(events) and events[-1]["event"] == "message.user"
        if not (ended or left):
            return
        # Asked again now: the note that answered it comes before the turn's end.
        try:
            now_open = (await asyncio.to_thread(ustabasimod.asks)).get(ticket)
        except Exception:
            now_open = q
        if not now_open or now_open["block"] != q["block"]:
            return
        self._hand_over(ticket, "turn")
        try:
            await self.notify("queue", chat)
        except Exception:
            log.exception("could not push ticket #%s's question", ticket)

    def _follow_cursor(self) -> float:
        """The newest notification the follower has gone past; everything, while
        it has not started (a first run starts at the end of the queue)."""
        upto = getattr(self, "_followed_upto", None)
        if upto is None:
            try:
                upto = int(json.loads(self.FOLLOW_STATE.read_text()).get("after", -1))
            except Exception:
                upto = -1
        return float("inf") if upto is None or upto < 0 else float(upto)

    def _is_held(self, question: dict | None, rec: dict | None = None) -> bool:
        """Whether this open question is still Hermes's (`ustabasimod.held`)."""
        return ustabasimod.held(question, rec, self._follow_cursor(), time.time())

    async def _holds(self, snap: dict) -> set[int]:
        """Mark each blocked ticket of a queue snapshot whose question Hermes
        still has: `held`. The board reads it (`divan._status_of`); the ids are
        returned so the answer can be put in the clients' words after the
        mirror (`_held_for_clients`)."""
        tickets = [t for t in snap.get("tickets") or []
                   if t.get("status") == "blocked" and (t.get("ask") or t.get("escalation") or "").strip()]
        if not tickets:
            return set()
        try:
            questions = await asyncio.to_thread(ustabasimod.asks)
        except Exception:
            log.exception("could not read the queue's open questions")
            return set()
        asks = self._notices()["asks"]
        held = set()
        for t in tickets:
            if self._is_held(questions.get(int(t["id"])), asks.get(str(int(t["id"])))):
                t["held"] = True
                held.add(int(t["id"]))
        return held

    def _held_for_clients(self, snap: dict, held: set[int]) -> None:
        """A held ticket, in the words every installed panel and phone already
        knows: `running`, which none of them draws as waiting on the owner nor
        counts red, with `held` for a build that can say Hermes is on it. Its
        question stays on it for whoever opens the ticket on purpose."""
        for t in snap.get("tickets") or []:
            if int(t.get("id") or 0) in held:
                t["status"] = "running"
                t["held"] = True

    def _notices(self) -> dict:
        if getattr(self, "_notice_state", None) is None:
            try:
                raw = json.loads(self.NOTICE_STATE.read_text())
            except Exception:
                raw = {}
            self._notice_state = {"chats": dict(raw.get("chats") or {}),
                                  "sent": dict(raw.get("sent") or {}),
                                  "checked": dict(raw.get("checked") or {}),
                                  # each open question put in a queue chat: whose it is
                                  "asks": dict(raw.get("asks") or {}),
                                  # every other notice put in one: since when it is the
                                  # owner's, None when it is not, 0 until its turn has ended
                                  "his": dict(raw.get("his") or {})}
        return self._notice_state

    def _notices_save(self) -> None:
        state = self._notices()
        for key in ("sent", "his"):
            if len(kept := state[key]) > self.NOTICE_SENT_KEEP:
                state[key] = {k: kept[k] for k in sorted(kept, key=int)[-self.NOTICE_SENT_KEEP:]}
        tmp = self.NOTICE_STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(self.NOTICE_STATE)

    def _notice_sent(self, nid: int, cid: str) -> None:
        self._notices()["sent"][str(nid)] = cid
        self._notices_save()

    def notice_chat_of(self, nid: int | None = None, ticket: int | None = None) -> str | None:
        """The chat a notification went to, or a ticket's queue chat — if it still exists."""
        state = self._notices()
        cid = state["sent"].get(str(nid)) if nid is not None else None
        if not cid and ticket:
            cid = state["chats"].get(f"ticket:{int(ticket)}")
        return cid if cid and self.db.get_chat(cid) else None

    async def _queue_chat(self, ticket: int | None, title: str, repo: str,
                          own: bool = False) -> str:
        """The chat a ticket's notifications go to, opened the first time.

        A ticket whose repository is a Divan product gets a chat of its own,
        filed under that product, and so does any ticket with `own` (a question
        for the owner), filed under its product or Unfiled; one with no product,
        and whatever the queue says about no ticket at all, share one general
        queue chat (`NOTICE_GENERAL`): a new one while the last is in his list,
        where the next notice, about something else, would reach him unasked. Opened
        the way the night watch opens its chat (~/server/divan-nightly): through
        `chat.create` and `chat.update` as a client would call them, Hermes as
        the agent, on the owner's accounts in the queue's order.
        """
        async with self._notice_lock:
            project = None
            if ticket and repo:
                try:
                    project = await asyncio.to_thread(self.db.divan.project_for_repo, repo)
                except Exception:
                    project = None
            mine = bool(ticket) and (bool(project) or own)
            key = f"ticket:{int(ticket)}" if mine else "general"
            state = self._notices()
            cid = state["chats"].get(key)
            if cid and (chat := self.db.get_chat(cid)) and (mine or chat.get("archived")):
                return cid
            if mine:
                cwd = repo if repo and not self.policy.cwd_error(repo) else self.cfg.allowed_roots[0]
                name = f"#{ticket} {(title or '').strip()}".strip()
            else:
                cwd, name = self.cfg.allowed_roots[0], self.NOTICE_GENERAL
            chat = await self._open_hermes_chat(cwd, name)
            # Filed by hand, so the computer never refiles it by the repos its
            # agent happens to read; the general chat is Unfiled on purpose.
            # Out of sight until its agent needs the owner (`_surface_notices`).
            await self.h_chat_update(None, {"chat_id": chat["id"], "archived": True,
                                            "project_id": project["id"] if project else ""})
            state["chats"][key] = chat["id"]
            self._notices_save()
            log.info("opened queue chat %s (%s) for %s", chat["id"], name, key)
            return chat["id"]

    async def _open_hermes_chat(self, cwd: str, title: str) -> dict:
        """`chat.create` with Hermes, trying the owner's accounts in turn; with
        none of them able to run Hermes, the default account without it rather
        than no chat at all."""
        order = await asyncio.to_thread(ustabasimod.notice_accounts)
        spec = {"cwd": cwd, "model": "opus", "effort": "high", "perm_mode": "bypass", "title": title,
                "background": True}
        for account in [a for a in order if a in self.accounts]:
            try:
                return await self.h_chat_create(None, {**spec, "agent_id": self.NOTICE_AGENT,
                                                       "account_id": account})
            except Err as exc:
                log.warning("queue chat on %s: %s", account, exc)
        try:
            return await self.h_chat_create(None, {**spec, "agent_id": self.NOTICE_AGENT})
        except Err as exc:
            log.warning("queue chat without Hermes: %s", exc)
        return await self.h_chat_create(None, spec)

    async def h_ustabasi_notice_chat(self, dev: Device, d: dict) -> dict:
        """The chat a queue notification goes to, opened if it is not there yet.

        Asked by the queue's push (`divan.push.send_push`, from the queue's
        push script) before the banner leaves, so the banner opens that chat; and
        by the panel for a notification it holds no chat for. `{ticket, kind}`
        or `{id}` (a notification already recorded). `chat_id` is null for a
        kind that opens no chat."""
        kind = str(d.get("kind") or "")
        if kind == "blocked" and d.get("ticket") not in (None, "") and not d.get("handed"):
            # A fresh question is Hermes's first, in a queue chat out of sight
            # or not: its banner is held back, and the owner hears of it from
            # the daemon only once it is handed to him (`_surface_notices`,
            # `_no_chat_for`), or from the queue's first reminder at the cap.
            # Held back even when no chat could be opened here: the follower
            # tries again, and pushes when it cannot either.
            try:
                found = await self._notice_chat_id(d)
            except Exception as exc:
                log.warning("no chat for ticket %s's question yet: %s", d.get("ticket"), exc)
                found = None
            return {"chat_id": found, "hidden": True}
        found = await self._notice_chat_id(d)
        # A queue chat out of the list takes the notice out of sight
        # (`_follow_pass`), and its banner is held back with it; a reminder or
        # a pause never reaches the chat, so its banner still goes. A question
        # handed to the owner (`ustabasi escalate`) is his: its banner goes.
        hidden = bool(found and found in self._notices()["chats"].values()
                      and ustabasimod.wants_chat(kind) and not d.get("handed")
                      and (self.db.get_chat(found) or {}).get("archived"))
        return {"chat_id": found, "hidden": hidden}

    async def _notice_chat_id(self, d: dict) -> str | None:
        nid = d.get("id")
        if nid is not None and (cid := self.notice_chat_of(nid=int(nid))):
            return cid
        kind = str(d.get("kind") or "")
        try:
            ticket = int(d["ticket"]) if d.get("ticket") not in (None, "") else None
        except (TypeError, ValueError):
            raise Err("bad_ticket", "no such ticket")
        if not ustabasimod.wants_chat(kind):
            return self.notice_chat_of(ticket=ticket) if ticket else None
        brief = await asyncio.to_thread(ustabasimod.ticket_brief, ticket) if ticket else None
        asks = kind == "blocked" and bool(ticket)
        if brief and brief["origin"] and not asks and kind in ustabasimod.FOLLOW_KINDS \
                and self.db.get_chat(brief["origin"]):
            return brief["origin"]
        return await self._queue_chat(ticket, (brief or {}).get("title") or "",
                                      (brief or {}).get("repo") or "", own=asks)

    async def resume_interrupted(self, chat_id: str | None = None) -> None:
        """Handoff precedes fresh sends in that chat, without blocking other chats."""
        if self._recovery is None:
            from . import held
            if held.enabled():
                held.clear_detaching()
            ids = {p["chat_id"] for p in self.db.to_resume}
            ids.update(self.db.live_at_start)
            ids.update(self.db.held_at_start)
            ids.update(m["chat_id"] for m in self.db.deliveries())
            self._recovery_chats = {cid: asyncio.create_task(self._recover_chat(cid)) for cid in ids}
            self._recovery = asyncio.create_task(self._recover())
        task = self._recovery if chat_id is None else self._recovery_chats.get(chat_id)
        if chat_id is not None and task is not None and task.done() and (
                task.cancelled() or task.exception() is not None):
            # An ownership lookup can fail temporarily. Retry reconciliation,
            # never bypass it: the old holder may still be executing the turn.
            task = self._recovery_chats[chat_id] = asyncio.create_task(self._recover_chat(chat_id))
        if task is not None:
            await asyncio.shield(task)

    async def _recover(self) -> None:
        tasks = list(self._recovery_chats.items())
        results = await asyncio.gather(*(task for _, task in tasks), return_exceptions=True)
        for (cid, _), result in zip(tasks, results):
            if isinstance(result, BaseException):
                log.warning("recovery of %s is waiting for another attempt: %s", cid, result)

    async def _recover_chat(self, chat_id: str) -> None:
        lost = await self.attach_held(chat_id)
        messages = {}
        for plan in self.db.to_resume + lost:
            if plan["chat_id"] == chat_id:
                messages.update({m[2]: m for m in plan["messages"]})
        # attach() reconciles running rows against the holder's receipts. A
        # request it never saw is now pending, even if it had no startup plan.
        for m in self.db.deliveries(chat_id, ("held", "pending")):
            messages[m["seq"]] = (m["text"], m["attachments"], m["seq"])
        if messages:
            await self._resume_plans([{"chat_id": chat_id, "messages": [messages[k] for k in sorted(messages, key=lambda seq: seq or 0)]}])

    async def attach_held(self, chat_id: str | None = None) -> list[dict]:
        """Take back every CLI a holder kept; resume plans for the ones that failed.

        All at once: one CLI that does not answer used to hold up every chat
        behind it for the SDK's 60 s. A take-back that fails must not leave the
        chat "running" on a CLI nobody talks to — the CLI is stopped and the
        turn starts again from the transcript, like a turn the restart cut.
        """
        from . import held
        if not held.enabled():
            return []
        held.clear_detaching()

        async def one(cid: str) -> str | None:
            if self.db.get_chat(cid) is None:
                # The chat was deleted while nobody was here to stop its CLI.
                await held.stop(cid)
                return None
            state = held.read_state(cid)
            try:
                in_turn = await self.sessions.get(cid).attach(state)
                log.info("took back the held CLI of %s%s", cid, " mid-turn" if in_turn else "")
                return None
            except Exception:
                log.warning("could not take back the held CLI of %s; stopping it", cid, exc_info=True)
            # False also when there was no holder left to stop: the failed
            # connect may have stopped it already.
            if not await held.stop(cid) and cid in await asyncio.to_thread(held.live_keys):
                raise RuntimeError("Could not confirm that the previous provider stopped; retry this send.")
            return cid if (state or {}).get("in_turn") or self.db.deliveries(cid, ("running", "pending")) else None

        # Off the loop: a holder keeping a dead CLI is stopped there, by signal,
        # and its chat is resumed below like one whose CLI died in the restart.
        live = [c for c in await asyncio.to_thread(held.live_keys) if chat_id is None or c == chat_id]
        lost = [c for c in await asyncio.gather(*(one(c) for c in live)) if c]
        # Running when the last daemon stopped, held when this one opened the
        # database, and gone by now: its CLI died in the restart, and only a
        # resume will finish its turn.
        lost += [c for c in getattr(self.db, "held_at_start", [])
                 if (chat_id is None or c == chat_id) and c not in live and c not in lost]
        for c in self.db.live_at_start:
            chat = self.db.get_chat(c) if (chat_id is None or c == chat_id) and c not in live else None
            if chat and chat["bg"]:                 # its background work died with it
                await self.broadcast({"seq": None, "chat_id": c, "event": "chat.updated",
                                      "data": self.db.mark_chat(c, bg="[]"), "ts": time.time()})
        lost += [c for c in self.db.live_at_start
                 if (chat_id is None or c == chat_id) and c not in live and c not in lost
                 and self.db.deliveries(c, ("running", "pending"))]
        return self.db._plan_resumes(lost) if lost else []

    async def _resume_plans(self, plans: list[dict]) -> None:
        for plan in plans:
            cid = plan["chat_id"]
            try:
                sess = self.sessions.get(cid)
            except KeyError:
                continue                      # the chat was deleted meanwhile
            for message in plan["messages"]:
                if message[2] is not None and _pending_voice(message[1]):
                    # The rest of this chat follows the recording in ledger order.
                    self._start_voice(cid, message[2])
                    break
                try:
                    await sess.resume([message])
                except Err as exc:
                    # Only a recorded preparation failure is safe to skip.
                    # Storage/ownership failures must still stop this handoff.
                    if exc.code != "delivery_failed":
                        raise
                    log.warning("could not prepare a message in %s", cid, exc_info=True)

    DRAIN_TIMEOUT_S = 180
    DRAIN_POLL_S = 1.0

    def _latch_started_sha(self) -> str | None:
        return _latch_started_sha(self)

    def _update_restart_owed(self) -> bool:
        return _update_restart_owed(self)

    def begin_restart(self, reason: str, force: bool = False,
                      timeout: float | None = None) -> dict:
        """Start draining, or stop now if there is nothing to wait for.

        Returns straight away with what it decided — the caller is on a socket
        this process is about to close, so there is no later in which to
        answer.
        """
        if reason == "update":
            self._restart_owed = True
        if self.draining:
            return {"ok": True, "already": True, **self.draining}
        pending = self.sessions.pending()
        audio = transcribe_busy()
        deadline = time.time() + (timeout if timeout is not None else self.DRAIN_TIMEOUT_S)
        self.draining = {"reason": reason, "since": time.time(), "deadline": deadline,
                         "force": bool(force), "pending": pending}
        self._drain = asyncio.create_task(self._drain_then_stop())
        return {"ok": True, "draining": not force and (bool(pending) or audio),
                "pending": pending, "deadline": deadline, "reason": reason}

    async def _drain_then_stop(self) -> None:
        state = self.draining or {}
        force, deadline = state.get("force"), state.get("deadline", 0.0)
        # Only say "draining" when there is something to drain. An idle daemon
        # that flashes it for a fifth of a second teaches a client to distrust
        # the word.
        if not force and (state.get("pending") or transcribe_busy()):
            await self._announce_drain("draining")
        last = -1
        while not force:
            pending = self.sessions.pending()
            audio = transcribe_busy()
            if not pending and not audio:
                break
            if len(pending) != last and (pending or last > 0):
                # Only when the number moves. A client watching this does not
                # need a message a second saying the same thing.
                self.draining = {**state, "pending": pending}
                await self._announce_drain("draining")
                last = len(pending)
            if time.time() >= deadline:
                if not pending:
                    # Audio work ran up to the deadline with no chat mid-turn:
                    # proceed with the restart rather than abandon it.
                    break
                # Giving up is the safe answer. "The restart did not happen,
                # this chat is still working" is recoverable; killing somebody
                # mid-turn is not, and nobody asked for that when they asked
                # for a restart.
                log.warning("restart abandoned: %d chat(s) still working", len(pending))
                self.draining = {**state, "pending": pending}
                await self._announce_drain("cancelled")
                self.draining, self._drain = None, None
                await self.deliver_held()
                if _update_restart_owed(self):
                    _arm_owed_restart(self)
                return
            await asyncio.sleep(self.DRAIN_POLL_S)

        self._restart_owed = False
        try:
            self.db.meta_set("last_restart", {
                "at": time.time(), "reason": state.get("reason"),
                "forced": bool(force),
                "abandoned_chats": [p["chat_id"] for p in self.sessions.pending()],
            })
        except Exception:
            log.warning("could not write down the restart", exc_info=True)
        await self._announce_drain("stopping")
        # A beat for that last event to reach the sockets before they close.
        await asyncio.sleep(0.2)
        self.restart_requested.set()

    async def _announce_drain(self, state: str) -> None:
        d = self.draining or {}
        await self.broadcast({"seq": None, "chat_id": None, "event": "daemon.restarting",
                              "data": {"state": state, "reason": d.get("reason"),
                                       "pending": d.get("pending") or [],
                                       "deadline": d.get("deadline"),
                                       "forced": bool(d.get("force"))},
                              "ts": time.time()})

    async def h_daemon_restart(self, dev: Device, d: dict) -> dict:
        """Stop, so the supervisor can start us again on whatever is on disk.

        Refused outright where nothing would bring the process back: that is
        not a restart, it is a shutdown nobody could undo from the phone that
        asked for it. Doubt is not refusal — a platform this daemon cannot read
        goes ahead, because stranding a machine that was fine is the worse of
        the two mistakes.

        `force` waives the waiting, and only that. It kills turns in flight,
        which is why it is not the default; the chats it interrupts are told so
        in their own timelines on the way back up.
        """
        sup = await asyncio.to_thread(supervisor)
        if sup["supervised"] is False and not d.get("force"):
            raise Err("no_supervisor",
                      f"nothing would start this daemon again — {sup['detail']}")
        return {**self.begin_restart(str(d.get("reason") or "asked for"),
                                     force=bool(d.get("force")),
                                     timeout=d.get("timeout_s")),
                "supervisor": sup}

    async def h_daemon_status(self, dev: Device, d: dict) -> dict:
        """What a restart would cost right now, before anyone asks for one."""
        return {"started_at": self.started, "restarts": self.restarts,
                "uptime_s": int(time.time() - self.started),
                "pending": self.sessions.pending(),
                "draining": self.draining,
                "restart_owed": _update_restart_owed(self),
                "running_commit": _running_commit(self),
                "last_restart": self.db.meta_get("last_restart"),
                "supervisor": await asyncio.to_thread(supervisor)}

    async def h_daemon_restart_cancel(self, dev: Device, d: dict) -> dict:
        """Changed your mind while it was still waiting."""
        if not self.draining or self.restart_requested.is_set():
            raise Err("not_restarting", "this daemon is not restarting")
        if self._drain:
            self._drain.cancel()
        owed = getattr(self, "_owed_restart_task", None)
        if owed is not None and not owed.done():
            owed.cancel()
        await self._announce_drain("cancelled")
        self.draining, self._drain = None, None
        await self.deliver_held()
        return {"ok": True}

    async def _announce_update(self, data: dict) -> None:
        await self.broadcast({"seq": None, "chat_id": None,
                              "event": data.pop("event", "update.available"),
                              "data": data, "ts": time.time()})

    async def h_update_status(self, dev: Device, d: dict) -> dict:
        """Where this computer stands. `refresh` asks the remote, which costs a
        network round trip, so the phone only does it when someone is looking."""
        _latch_started_sha(self)
        if d.get("refresh"):
            await self.updater.check()
        return {**self.updater.state, "blockers": self.updater.blockers(),
                "restart_owed": _update_restart_owed(self),
                "running_commit": _running_commit(self)}

    async def h_update_apply(self, dev: Device, d: dict) -> dict:
        """Move onto origin/main now. Answers before the restart lands, because
        after it there is no connection left to answer on."""
        if _is_demo(self):
            raise Err("forbidden", "updates cannot be applied in demo mode")
        _latch_started_sha(self)
        force = bool(d.get("force"))

        async def run() -> dict:
            try:
                return await self.updater.apply_in_background(force=force)
            finally:
                if (_update_restart_owed(self) and not self.draining
                        and not self.restart_requested.is_set()):
                    if not self.sessions.pending() and not transcribe_busy():
                        self.begin_restart("update")
                    else:
                        _arm_owed_restart(self)

        return await asyncio.shield(_own_task(self, run()))

    async def broadcast(self, event: dict) -> None:
        if event.get("event") == "limits":
            key = self._remember_limits(event)
            generation = event.get("_quota_generation")
            self._sweep_later(key, generation)
            if generation is not None and (key is None or generation != self.db.quota_generation(key)):
                # The phone keys its ring by slot too; retired readings must
                # enforce the old turn without redrawing the new account.
                return
        # Nothing a client is sent holds the value of a keychain item the daemon knows.
        msg = utf8.dumps({"type": "event", "event": event["event"], "chat_id": event.get("chat_id"),
                          "seq": event.get("seq"), "data": secret_values.scrub_obj(event.get("data")),
                          "ts": event.get("ts")}, default=str)
        if (event.get("event") == "turn.done" and event.get("chat_id")
                and "num_turns" in (event.get("data") or {})):
            # A turn the tool ran worked on this sign-in (a stopped or
            # interrupted end carries no `num_turns`): a later refusal is a
            # first one again.
            chat = self.db.get_chat(event["chat_id"]) or {}
            worked = self.accounts.get(chat.get("account_id")
                                       or acct.DEFAULT_ID + "-" + (chat.get("provider") or "claude"))
            if worked is not None:
                worked.auth_lapsed_at = None
        label = f"event {event['event']}"
        for ws in list(self.outbox):
            self._enqueue(ws, msg, label=label)
        if self.cfg.office:
            self.office_feed.observe(event)
        # After the event itself, so a call never says a turn is done before
        # the phone has been told that it is.
        self.talk.observe(event)
        if event.get("event") in ("chat.updated", "tool.use", "tool.result") and self._presence:
            self._presence_soon()

    def _sweep_later(self, key: str | None, generation: int | None = None) -> None:
        """A reading for this account was just written down; let the pool act
        on it without making whoever reported it wait."""
        if key and self.pool.settings.enabled:
            if generation is None:
                generation = self.db.quota_generation(key)
            task = asyncio.create_task(self._pool_sweep(key, generation))
            self._sweeps.add(task)
            task.add_done_callback(self._sweeps.discard)

    def _enqueue(self, ws: WebSocket, msg: str, urgent: bool = False, label: str = "?") -> None:
        """Hand one message to a client's writer. Never waits on the socket."""
        q = self.outbox.get(ws)
        if q is None:
            return
        if q.qsize() >= OUTBOX_MAX:
            # Hopelessly behind. Closing it is kinder than growing the queue:
            # the client reconnects and replays from its last seq.
            log.warning("client is %s events behind; dropping it", q.qsize())
            self._mark_dropped(ws, "behind")
            self._drop(ws)
            return
        q.put_nowait(msg, urgent=urgent, label=label)

    async def send_to(self, ws: WebSocket, payload: dict, urgent: bool = False,
                      label: str | None = None, *, scrub: bool = True) -> None:
        """One message to one client, through that client's queue.

        Replies go the same way as events so the two keep their order: a
        `chat.get` answer that overtook the events it was meant to precede
        would be folded in twice by the client. `urgent` is for the one answer
        that has no order to keep — a heartbeat's (see Outbox).

        A known keychain value is blanked in it (secret_values.py): a chat
        list or a history stored before the value was known is sent without
        it too. `scrub=False` is for the answers in UNSCRUBBED_TYPES alone.
        """
        if label is None:
            label = (f"event {payload.get('event')}" if payload.get("type") == "event"
                     else str(payload.get("type")))
        if scrub:
            payload = secret_values.scrub_obj(payload)
        # Written the way UTF-8 can hold it: half of a surrogate pair in a stored
        # value goes out escaped rather than failing the writer and the socket.
        self._enqueue(ws, utf8.dumps(payload, default=str), urgent, label)

    def _mark_dropped(self, ws: WebSocket, why: str) -> None:
        c = self.conns.get(ws)
        if c is not None and c.dropped is None:
            c.dropped = why

    def _drop(self, ws: WebSocket) -> None:
        """Let go of a client. Its writer closes the socket on its way out.

        Cancelled rather than asked to stop: the reason a client is dropped is
        usually that its writer is stuck inside a send that will never return,
        and a message on the queue would be read after that send, which is the
        wait we are trying not to do.
        """
        self.clients.pop(ws, None)
        self.outbox.pop(ws, None)
        screenmod.release_soon(ws)
        self.terms.detach(ws)
        t = self.writers.pop(ws, None)
        if t is not None:
            t.cancel()

    def _still_paired(self, device_id: str) -> bool:
        """Whether this device is still in the registry, as the file says now."""
        self.cfg.reload_devices()
        return device_id in self.cfg.devices

    def _door_admitted(self, dev: Device, via: str | None, email: str | None = None) -> bool:
        return _door_admitted(self, dev, via, email)

    async def close_revoked(self) -> int:
        """Close every socket or stream whose device or tunnel door is no longer
        allowed. Returns how many it closed.

        A token and the tunnel lists are checked when a socket opens; `divan
        revoke` or an edit to `tunnel_access_emails` / `tunnel_allow_ips` takes
        effect here within a second, and on the next request in `_dispatch`.
        """
        self.cfg.reload_devices()
        self.cfg.refresh_tunnel()
        gone = 0
        for ws, dev in list(self.clients.items()):
            conn = self.conns.get(ws)
            via = conn.via if conn is not None else None
            email = conn.email if conn is not None else None
            if dev.id not in self.cfg.devices:
                await self._shut_revoked(ws, dev)
                gone += 1
            elif not _door_admitted(self, dev, via, email):
                await self._shut_tunnel(ws, dev)
                gone += 1
        for ws, dev in list(self.peer_socks.items()):
            via, email = getattr(self, "peer_conns", {}).get(ws, (None, None))
            if dev.id not in self.cfg.devices:
                await self._shut_revoked(ws, dev)
                gone += 1
            elif not _door_admitted(self, dev, via, email):
                await self._shut_tunnel(ws, dev)
                gone += 1
        for entry in list(getattr(self, "peer_streams", ())):
            dev_id, via, email, ev = entry
            dev = self.cfg.devices.get(dev_id)
            if dev is None or not _door_admitted(self, dev, via, email):
                ev.set()
                self.peer_streams.discard(entry)
                gone += 1
        # A call has a socket of its own, in neither list.
        gone += await self.talk.close_revoked()
        if self.link_door is not None and hasattr(self.link_door, "close_revoked"):
            gone += self.link_door.close_revoked()
        return gone

    async def _shut_revoked(self, ws: WebSocket, dev: Device) -> None:
        """Close a revoked device's socket with the refusal a reconnect would
        get (4401 "revoked"), so the client says so instead of retrying."""
        log.warning("device %s (%s) was revoked; closing its socket", dev.name, dev.id)
        self.peer_socks.pop(ws, None)
        getattr(self, "peer_conns", {}).pop(ws, None)
        ours = ws in self.clients
        if ours:
            self._mark_dropped(ws, "revoked")
        try:
            await asyncio.wait_for(ws.close(code=4401, reason="revoked"), timeout=5)
        except Exception:
            pass
        if ours:
            self._drop(ws)

    async def _shut_tunnel(self, ws: WebSocket, dev: Device) -> None:
        """Close a tunnel socket whose mail or address is no longer allowed."""
        log.warning("tunnel access ended for device %s (%s); closing its socket", dev.name, dev.id)
        self.peer_socks.pop(ws, None)
        getattr(self, "peer_conns", {}).pop(ws, None)
        ours = ws in self.clients
        if ours:
            self._mark_dropped(ws, "tunnel_refused")
        try:
            await asyncio.wait_for(ws.close(code=1008), timeout=5)
        except Exception:
            pass
        if ours:
            self._drop(ws)

    REVOKE_CHECK_S = 1.0

    async def revocation_watch(self) -> None:
        """`close_revoked`, every second, for as long as the daemon runs."""
        while True:
            await asyncio.sleep(self.REVOKE_CHECK_S)
            try:
                await self.close_revoked()
            except Exception as exc:
                log.warning("revocation watch: %s", exc)

    async def _writer(self, ws: WebSocket, q: Outbox) -> None:
        """Drain one client's queue onto its socket, for as long as it lives.

        A message longer than PART_CHARS goes to a client that takes parts as
        consecutive `part` frames — `{type: "part", msg, part, of, data}`, the
        message's own text cut in pieces, which the client joins and reads as
        if it had come whole. Between two parts, whatever urgent message is
        waiting (a heartbeat's answer) goes first. A client that did not ask
        for parts gets every message whole, as before.
        """
        conn = self.conns.get(ws)
        parts = bool(conn and conn.parts)
        sent = {"bytes": 0, "msgs": 0, "last": None}
        serial = 0

        async def send(text: str, label: str, size: int, part: str = "") -> bool:
            try:
                await asyncio.wait_for(ws.send_text(text), timeout=SEND_TIMEOUT_S)
            except asyncio.TimeoutError:
                last = sent["last"]
                # The send that waits is often not the one that filled the
                # buffer: a frame is written whole and the next send waits for
                # it to drain. So the line names both.
                stuck = (f"stuck={label!r} stuck_bytes={size}{part} sent_bytes={sent['bytes']} "
                         f"sent_msgs={sent['msgs']} "
                         + (f"last={last[0]!r} last_bytes={last[1]}" if last else "last=none"))
                log.warning("a client took over %ss to accept a message; dropping it: %s",
                            SEND_TIMEOUT_S, stuck)
                self._mark_dropped(ws, "slow_send")
                c = self.conns.get(ws)
                if c is not None and c.stuck is None:
                    c.stuck = stuck
                return False
            except Exception as exc:
                self._mark_dropped(ws, f"send_failed:{type(exc).__name__}")
                return False
            n = len(text.encode("utf-8"))
            sent["bytes"] += n
            sent["msgs"] += 1
            sent["last"] = (label + part, n)
            return True

        try:
            while True:
                msg, label = await q.get()
                size = len(msg.encode("utf-8"))
                if not parts or len(msg) <= PART_CHARS:
                    if not await send(msg, label, size):
                        break
                    continue
                serial += 1
                of = -(-len(msg) // PART_CHARS)
                ok = True
                for i in range(of):
                    if i:
                        while ok and (u := q.urgent_now()) is not None:
                            ok = await send(u[0], u[1], len(u[0].encode("utf-8")))
                    if not ok:
                        break
                    frame = json.dumps({"type": "part", "msg": serial, "part": i, "of": of,
                                        "data": msg[i * PART_CHARS:(i + 1) * PART_CHARS]},
                                       ensure_ascii=False)
                    ok = await send(frame, label, size, f" part={i + 1}/{of}")
                    if not ok:
                        break
                if not ok:
                    break
        except asyncio.CancelledError:
            pass
        finally:
            screenmod.release_soon(ws)
            self.clients.pop(ws, None)
            self.outbox.pop(ws, None)
            self.writers.pop(ws, None)
            try:
                await asyncio.wait_for(ws.close(), timeout=5)
            except BaseException:      # teardown: a cancel here must not hide the exit
                pass

    def _phones(self) -> list[Device]:
        """The devices a push goes to, each phone once. A phone paired twice
        with this computer (2 Dec 2026: the same iPhone under two pairings)
        carries one push token in both rows, and was sent every banner twice;
        the pairing it used last is the one kept."""
        by_token: dict[str, Device] = {}
        for d in sorted(self.cfg.devices.values(), key=lambda d: d.last_seen or 0, reverse=True):
            if d.push_token:
                by_token.setdefault(d.push_token, d)
        return list(by_token.values())

    async def notify(self, kind: str, chat: dict) -> None:
        """A push only for what waits on the owner: a reply to a chat he asked
        in, an approval, a queue chat that needs him, a notice, a routine's
        report its run marked `[PUSH]` (`say_at_home` decides). Like the
        ChatGPT and Claude apps, the banner is the chat's title over the start
        of what it says (owner's call, 22 Dec 2026: "Task finished" alone, on
        every routine report too, was noise he had learnt to ignore)."""
        if kind == "done" and chat.get("archived"):
            # Put out of the list while it worked (the publication repairs, 20 Nov 2026:
            # a chat that does not need the owner should not message them): its end is not news.
            return
        title = " ".join(str(chat.get("title") or "").split())[:PUSH_TITLE_MAX] or "Divan"
        for d in self._phones():
            words = push_words(PUSH_TEXT, "push_text", d.lang)
            if kind == "approval" and d.push_approval:
                said = " ".join(str(chat.get("preview") or "").split())
                body = f"{words['approval']}: {said}" if said else words["approval"]
            elif kind == "queue" or (kind in ("done", "report") and d.push_done):
                # `queue`: a hidden queue chat that needs him, pushed like the
                # queue's own banner it stands in for, whatever push_done says.
                # Sent to connected phones too. A phone that is looking at this
                # very chat silences it itself — the computer cannot know what
                # is on screen, and staying silent for every open app meant the
                # notification never arrived at all.
                body = " ".join(str(chat.get("last_preview") or "").split()) or words["done"]
            else:
                continue
            if len(body) > PUSH_BODY_MAX:
                body = body[:PUSH_BODY_MAX - 1].rstrip() + "…"
            # Which computer this came from, named by the pairing it was sent
            # to — the same id the phone files that computer under. A phone
            # paired to two computers was otherwise told a chat id and left to
            # guess whose it was, and opened it against whichever one it
            # happened to be connected to, which does not have it.
            await send_push([d.push_token], title, body, {
                # A report opens its chat the way a finished turn does; a
                # phone from before reports knows `done` and nothing else.
                "chat_id": chat.get("id"), "kind": "done" if kind in ("report", "queue") else kind,
                "device_id": d.id, "host_name": self.cfg.host_name,
            })

    def _alert(self, kind: str, **words) -> None:
        """Tell every phone something happened at the tunnel, without waiting."""
        task = asyncio.create_task(self._tunnel_push(kind, **words))
        self._alerts.add(task)
        task.add_done_callback(self._alerts.discard)

    async def _tunnel_push(self, kind: str, **words) -> None:
        for d in self._phones():
            text = push_words(TUNNEL_PUSH_TEXT, "tunnel_push", d.lang)[kind]
            await send_push([d.push_token], self.cfg.host_name, text.format(**words), {
                "kind": "tunnel_" + kind, "device_id": d.id, "host_name": self.cfg.host_name,
            })

    def _signin_alert(self, kind: str, a: "acct.Account | None", **words) -> None:
        """Tell every phone about a sign-in (`SIGNIN_PUSH_TEXT`), without
        waiting, the way `_alert` tells them about the tunnel."""
        task = asyncio.create_task(self._signin_push(kind, _push_label(a), **words))
        self._alerts.add(task)
        task.add_done_callback(self._alerts.discard)

    async def _signin_push(self, kind: str, label: str, **words) -> None:
        for d in self._phones():
            text = push_words(SIGNIN_PUSH_TEXT, "signin_push", d.lang)[kind]
            await send_push([d.push_token], self.cfg.host_name, text.format(label=label, **words), {
                "kind": "signin_" + kind, "device_id": d.id, "host_name": self.cfg.host_name,
            })

    async def signin_countdown(self) -> None:
        """One push when a signed-in account has `SIGNIN_WARN_DAYS[0]` days or
        less left, one more at `SIGNIN_WARN_DAYS[1]`; remembered in meta per
        account and end date, so a restart repeats nothing and a new sign-in
        is counted down again. An account with no known end, or signed out
        already, is not counted down: that is `_claude_out`'s."""
        now = time.time()
        for a in list(self.accounts.values()):
            end = a.expires_at
            if not a.logged_in or not end or end <= now:
                continue
            due = min((n for n in SIGNIN_WARN_DAYS if end - now <= n * 86400), default=None)
            if due is None:
                continue
            told = self.db.meta_get(SIGNIN_TOLD_KEY + a.id) or {}
            if told.get("end") == end and told.get("days", due + 1) <= due:
                continue
            self.db.meta_set(SIGNIN_TOLD_KEY + a.id, {"end": end, "days": due})
            self._signin_alert("day" if due <= 1 else "days", a,
                               when=time.strftime("%Y-%m-%d %H:%M", time.localtime(end)))

    def _claude_out(self, out: bool, last: "acct.Account | None" = None) -> None:
        """Whether a Claude chat just found no signed-in Claude account at all
        (`last`: the one it was on). The phones are told once per outage; one
        that works again ends it, so the next outage is told again."""
        told = bool(self.db.meta_get(CLAUDE_OUT_KEY))
        if out and not told:
            self.db.meta_set(CLAUDE_OUT_KEY, True)
            self._signin_alert("none", last)
        elif told and not out:
            self.db.meta_set(CLAUDE_OUT_KEY, False)

    def _update_held(self, why: list[str]) -> None:
        """What keeps an update waiting, at every pass of the updater's loop
        (empty: nothing). One push per wait, `UPDATE_HELD_S` after it began;
        kept in meta, so a restart neither starts the clock again nor repeats it."""
        held = self.db.meta_get(UPDATE_HELD_KEY) or {}
        if not why:
            if held:
                self.db.meta_set(UPDATE_HELD_KEY, {})
            return
        now = time.time()
        if not held:
            self.db.meta_set(UPDATE_HELD_KEY, {"since": now, "told": False})
        elif not held["told"] and now - held["since"] >= UPDATE_HELD_S:
            self.db.meta_set(UPDATE_HELD_KEY, {**held, "told": True})
            task = asyncio.create_task(self._update_push(why, int((now - held["since"]) // 3600)))
            self._alerts.add(task)
            task.add_done_callback(self._alerts.discard)

    async def _update_push(self, why: list[str], hours: int) -> None:
        for d in self._phones():
            words = push_words(UPDATE_PUSH_TEXT, "update_push", d.lang)
            text = words["held"].format(hours=hours, why=", ".join(words.get(w, w) for w in why))
            await send_push([d.push_token], self.cfg.host_name, text, {
                "kind": "update_held", "device_id": d.id, "host_name": self.cfg.host_name,
            })

    def link_paired(self, new: Device) -> None:
        """Tell the phones already paired that another one just was (link.py),
        and every screen, so that a panel showing a pairing code can say it
        worked (`phone.paired`)."""
        async def push() -> None:
            await self.broadcast({"seq": None, "chat_id": None, "event": "phone.paired",
                                  "data": {"device_id": new.id, "name": new.name}, "ts": time.time()})
            for d in self._phones():
                if d.id == new.id:
                    continue
                text = push_words(LINK_PUSH_TEXT, "link_push", d.lang)
                await send_push([d.push_token], self.cfg.host_name, text.format(name=new.name), {
                    "kind": "link_paired", "device_id": d.id, "host_name": self.cfg.host_name,
                })
        task = asyncio.create_task(push())
        self._alerts.add(task)
        task.add_done_callback(self._alerts.discard)

    async def h_pair_phone(self, dev: Device, d: dict) -> dict:
        """A link pairing code for a phone, as `divan pair --link` makes one,
        with its QR code drawn here so that the panel needs nothing of its own
        to show it. Good once, for `link.PAIR_TTL_S`: the panel asks again
        before it runs out. Any device may ask, a browser behind the tunnel
        too: that is who has no other way to it, and it can already start a
        chat whose agent runs `divan pair --link`."""
        if self.link_door is None:
            raise Err("link_off", "the link door is not open on this computer")
        text, _ = await asyncio.to_thread(linkmod.phone_pairing, self.cfg, "iPhone",
                                          self.link_carrier is not None, by=dev.id)
        log.info("pair.phone: a pairing code for %s (%s)", dev.name, dev.id)
        return {"link": text, "expires_at": int(time.time()) + linkmod.PAIR_TTL_S,
                "expires_in": linkmod.PAIR_TTL_S, "svg": await asyncio.to_thread(linkmod.qr_svg, text),
                "phone_paired": self.cfg.has_phone()}

    def link_opened(self, door, carrier) -> asyncio.Task | None:
        """What `divan serve` opened of the link door: the door (None when it
        is off or did not open) and its tunnel's carrier (None when there is no
        tunnel, or its port was taken: then no link names the tunnel). With a
        door, the phone chat is offered (`offer_phone`); the task, to cancel."""
        self.link_door, self.link_carrier = door, carrier
        return asyncio.create_task(self.offer_phone()) if door is not None else None

    async def offer_phone(self) -> str | None:
        """Once, ever, on a computer whose link door could pair a phone and
        that no phone is paired with: a chat that says how to connect one,
        written by the computer itself (no turn, no push). Recorded the moment
        it is said, so neither a restart nor the person deleting or archiving
        it brings it back; a chat whose message could not be written is taken
        away again, and the next start tries once more. The chat's id, or None
        when nothing was opened."""
        if self.link_door is None or self.cfg.has_phone() or self.db.meta_get(PHONE_CHAT_KEY):
            return None
        try:
            await asyncio.to_thread(linkmod.pairing_route, self.cfg, self.link_carrier is not None)
        except Err:
            return None
        said = push_words(PHONE_CHAT_TEXT, "phone_chat", self.cfg.language or self.cfg.default_lang)
        try:
            # As a client opens one with nothing chosen: a demo machine too.
            chat = await self.h_chat_create(None, {"title": said["title"]})
        except Exception as exc:
            # Tried again at the next start: nothing was recorded.
            log.warning("the phone chat was not opened: %s", exc)
            return None
        try:
            self.db.update_chat(chat["id"], title_by="user")
            ev = await self.say_at_home(chat["id"], said["text"], residentsmod.DELIVERED_SEGMENT,
                                        {"kind": "pair_phone"}, {"kind": "notice", "title": said["title"]})
            if ev is None:
                raise RuntimeError("the chat was gone before its message was written")
        except Exception as exc:
            log.warning("the phone chat's message was not written, so the chat goes: %s", exc)
            try:
                await self.h_chat_delete(None, {"chat_id": chat["id"]})
            except Exception as gone:
                log.warning("the empty phone chat %s stays: %s", chat["id"], gone)
            return None
        self.db.meta_set(PHONE_CHAT_KEY, chat["id"])
        log.info("opened the phone chat %s", chat["id"])
        return chat["id"]

    # ── uploads (attachments) ──────────────────────────────────────────────
    async def upload_request(self, request: Request, authorization: str = Header(default=""),
                             cf_connecting_ip: str | None = Header(default=None)) -> dict:
        # Authenticate and admit before FastAPI can spool any multipart data.
        self._device(authorization, cf_connecting_ip)
        cap = UPLOAD_MAX + UPLOAD_OVERHEAD
        length = request.headers.get("content-length")
        if length is not None:
            try:
                size = int(length)
            except ValueError:
                raise HTTPException(400, "invalid content length")
            if size < 0:
                raise HTTPException(400, "invalid content length")
            if size > cap:
                raise HTTPException(413, "request body too large")
        if self._upload_admission.locked():
            raise HTTPException(503, "uploads busy; try again later", headers={"Retry-After": "1"})

        async def receive():
            try:
                async with asyncio.timeout(UPLOAD_IDLE_SECONDS):
                    return await request.receive()
            except TimeoutError:
                raise HTTPException(408, "upload stalled") from None

        async with self._upload_admission, self._uploads:
            stream = Request(request.scope, receive)
            parser = MultiPartParser(request.headers, _body_chunks(stream, cap),
                                     max_files=1, max_fields=1)
            try:
                form = await parser.parse()
                file, chat_id = form.get("file"), form.get("chat_id", "")
                if not isinstance(file, StarletteUploadFile) or not isinstance(chat_id, str):
                    raise HTTPException(422, "expected file and optional chat_id")
                out = await self._save_upload(file, chat_id, authorization, cf_connecting_ip,
                                              voice=request.query_params.get("voice") == "1")
            except MultiPartException as exc:
                raise HTTPException(400, exc.message)
            finally:
                # Older Starlette versions only close these on multipart errors,
                # not on body limits or cancellation. Keep ownership in all cases.
                def close_spools():
                    for spool in parser._files_to_close_on_error:
                        spool.close()
                await workers.thread(close_spools)
        # A recorded voice note is about to be sent. Its chat owns the
        # decoding, so even the waveform cannot hold up the upload receipt.
        return out if out.get("transcribing") else await self._transcribe_upload(out)

    async def upload(self, file: UploadFile = File(...), chat_id: str = Form(""), authorization: str = Header(default=""),
                     cf_connecting_ip: str | None = Header(default=None)) -> dict:
        out = await Server._save_upload(self, file, chat_id, authorization, cf_connecting_ip)
        return await Server._transcribe_upload(self, out)

    async def voice_note(self, request: Request, authorization: str = Header(default=""),
                         cf_connecting_ip: str | None = Header(default=None)) -> dict:
        """A recording made outside the app (the iPhone's Action button): a new
        chat with Hermes opens on it. One request, because the app that would
        make the chat and send the message is not running. `id` names the
        recording: a phone that lost the answer sends it again, and gets the
        chat the first one opened."""
        dev = self._device(authorization, cf_connecting_ip)
        q = request.query_params
        note = q.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", note):
            raise HTTPException(422, "expected the recording's id")
        async with self._note_lock:
            if chat_id := self.db.chat_of_client(note):
                return {"chat_id": chat_id}
            up = await self.upload_request(request, authorization, cf_connecting_ip)
            path, chat = Path(up["path"]), None
            try:
                if not up.get("transcribing"):
                    raise HTTPException(422, "expected a recording, with voice=1")
                chat = await self._open_note_chat(dev, {k: q[k] for k in self.NOTE_CHAT if q.get(k)})
                mine = UPLOAD_DIR / chat["id"] / path.name
                await workers.run(lambda: (mine.parent.mkdir(parents=True, exist_ok=True), path.rename(mine)))
                path = mine
                await self.h_chat_send(dev, {
                    "chat_id": chat["id"], "client_id": note, "text": "Voice message", "via": "shortcut",
                    "attachments": [{**up, "path": str(mine), "url": f"/files?path={mine}", "use_transcript": True}]})
            except BaseException as exc:
                # The phone still has the recording and sends it again.
                if chat:
                    await self.h_chat_delete(None, {"chat_id": chat["id"]})
                await workers.run(path.unlink, True)
                if isinstance(exc, Err):
                    raise HTTPException(409, str(exc)) from None
                raise
        return {"chat_id": chat["id"]}

    #: What the phone may say about the chat a voice note opens: its own
    #: remembered choices for a new one.
    NOTE_CHAT = ("provider", "model", "effort", "account_id")

    async def _open_note_chat(self, dev: Device, spec: dict) -> dict:
        """With Hermes where the computer has it. A choice the phone remembers
        and the computer no longer offers costs the choice, not the message."""
        for d in ({**spec, "agent_id": self.NOTICE_AGENT}, {"agent_id": self.NOTICE_AGENT}, spec):
            try:
                return await self.h_chat_create(dev, d)
            except Err as exc:
                log.warning("voice note chat with %s: %s", sorted(d), exc)
        return await self.h_chat_create(dev, {})

    async def _transcribe_upload(self, out: dict) -> dict:
        try:
            if out["kind"] == "audio":
                t = await transcribe(Path(out["path"]))
                if t:
                    out["transcript"] = t["text"]
            return out
        except BaseException:
            await workers.run(Path(out["path"]).unlink, True)
            raise

    async def _save_upload(self, file: UploadFile, chat_id: str, authorization: str,
                           cf_connecting_ip: str | None, *, voice: bool = False) -> dict:
        self._device(authorization, cf_connecting_ip)
        safe_chat = "".join(c for c in (chat_id or "misc") if c.isalnum())[:32] or "misc"
        # The name arrives percent-encoded. Without decoding it the `%` was then
        # dropped by the filter below and "Screen Shot" reached disk as
        # "Screen20Shot" — the escape read as if it were text.
        name = Path(unquote(file.filename or "file")).name
        stem = "".join(("-" if c in " " else c) for c in Path(name).stem if c.isalnum() or c in " -_")[:40] or "file"
        ext = Path(name).suffix.lower()[:12]
        created: list[Path] = []

        def save():
            target_dir = UPLOAD_DIR / safe_chat
            target_dir.mkdir(parents=True, exist_ok=True)
            head = file.file.read(UPLOAD_CHUNK)
            found = sniff(head[:64], ext)
            kind, real_ext = found or (KINDS.get(ext, "file"), ext)
            suffix = real_ext if found and KINDS.get(ext) != kind else ext
            # Exclusive creation also covers concurrent uploads of the same name.
            with tempfile.NamedTemporaryFile(prefix="", suffix=f"-{stem}{suffix}",
                                             dir=target_dir, delete=False) as out:
                target = Path(out.name)
                created.append(target)
                size = len(head)
                if size > UPLOAD_MAX:
                    raise HTTPException(413, "file too large")
                out.write(head)
                while chunk := file.file.read(UPLOAD_CHUNK):
                    size += len(chunk)
                    if size > UPLOAD_MAX:
                        raise HTTPException(413, "file too large")
                    out.write(chunk)
            original = None
            if kind == "image":
                shown = normalize_image(target)
                if shown != target:
                    created.append(shown)
                    original, target = target, shown
            result = {"path": str(target), "name": target.name, "size": target.stat().st_size, "kind": kind,
                      "url": f"/files?path={target}"}
            if original is not None:
                # The file as it was sent, beside the copy the model reads.
                result["original"] = str(original)
            if kind == "audio" and voice:
                result["transcribing"] = True
            elif kind == "audio":
                shape = peaks(target)
                if shape:
                    result["peaks"] = shape
            return result

        try:
            return await workers.run(save)
        except BaseException:
            def discard():
                for path in created:
                    path.unlink(missing_ok=True)
            await workers.run(discard)
            raise

    # ── dictation ──────────────────────────────────────────────────────────
    #
    # A browser that can hear you itself does not come here: Chromium has an
    # on-device speech model and the panel uses it, because words that appear
    # while you are still talking beat words that appear a second after you
    # stop. This is the other browsers — and the answer to "what if the model
    # will not install" — so what arrives is not a recording but the audio
    # whisper wants, 16 kHz mono signed 16-bit PCM, made by the panel on its
    # way out. Nothing is written to disk and nothing is attached to anything:
    # the words go straight back and the bytes are forgotten.

    def _device(self, authorization: str, cf_connecting_ip: str | None = None,
                token: str = "") -> Device:
        """The device behind an HTTP request, or a 401.

        `token` is the query parameter the routes an <img> draws from accept in
        place of the header. `cf_connecting_ip` is the header itself, which is
        how a route says which door the request came in by — see `_admit` —
        and is believed only from loopback (`tunnel_via`): from anywhere else
        the request is a 403, before the token is looked at.
        """
        if authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        try:
            via = tunnel_via(cf_connecting_ip, SOCKET_PEER.get())
        except ForgedTunnel:
            # TunnelGate refuses these first; this is the route not taking the
            # header at its word should it ever be reached without it.
            raise HTTPException(status_code=403, detail="forbidden")
        dev, why = self._admit(token, via)
        if dev is None:
            raise HTTPException(status_code=401, detail=why)
        return dev

    # Ten minutes of 16 kHz PCM. Past that it is not dictation.
    MAX_DICTATION_BYTES = 16000 * 2 * 600

    async def dictate(self, request: Request, authorization: str = Header(default=""),
                      prompt: str = Query(default=""), lang: str = Query(default=""),
                      context: str = Query(default=""), peek: str = Query(default=""),
                      cf_connecting_ip: str | None = Header(default=None)) -> dict:
        self._device(authorization, cf_connecting_ip)
        if not await self.learn_transcription():
            raise HTTPException(status_code=503, detail="no transcriber on this computer")
        data = bytearray()
        async for chunk in _body_chunks(request, self.MAX_DICTATION_BYTES):
            data.extend(chunk)
        # The names on your own board, sent by the panel as the text whisper
        # should imagine came before the audio — it is how the queue's name and a
        # repository nobody has heard of come back spelled right. A prompt can
        # also come back *as* the answer when the audio turns out to be silence,
        # so a result that is only the prompt again is thrown away.
        #
        # Both ride in the query and not in headers of their own: the panel
        # dictates into chats on other paired computers, which is another
        # origin, and a header this daemon's CORS answer does not name fails
        # the preflight before the audio is ever sent.
        prompt = prompt.strip()[:600] or None
        # `context` is what this same dictation has already said. The panel
        # cuts speech at every pause, and a phrase heard without the sentence
        # before it is two seconds of sound with no idea what it is about —
        # given the lead-in, whisper carries the topic, the language and the
        # spelling across the cut. It goes last, nearest the audio, and only its
        # tail: whisper reads a couple of hundred tokens of prompt at most.
        #
        # Whisper can write it down again instead of what it could not make out.
        # Somebody saying a thing twice looks the same, so words that repeat it
        # are heard again without it: what was said is there without it too.
        context = context.strip()[-300:]
        lead = " ".join(p for p in (prompt, context) if p) or None
        # `tr-TR` is what a browser calls it and `tr` is what whisper does. A
        # tag that is not a language at all is dropped rather than refused:
        # detection is a worse answer than being told, not a wrong one.
        lang = lang.strip().lower().split("-")[0]
        lang = lang if re.fullmatch(r"[a-z]{2,3}", lang) else None
        from .talk.models import echoed
        try:
            t = await dictate(data, lead, lang, peek=peek == "1")
            if echoed((t or {}).get("text", ""), context):
                t = await dictate(data, prompt, lang, peek=peek == "1")
        except TranscriberBusy:
            # The panel retries a finished phrase after Retry-After and then
            # tells the speaker it was not written; an empty 200 lost it.
            raise HTTPException(status_code=429, detail="transcriber busy",
                                headers={"Retry-After": "2"})
        except TimeoutError:
            raise HTTPException(status_code=504, detail="dictation took too long")
        text = (t or {}).get("text", "").strip()
        if prompt and text and text.rstrip(".") in prompt:
            text = ""
        return {"text": text, "language": (t or {}).get("language")}

    async def dictate_warm(self, authorization: str = Header(default=""),
                           cf_connecting_ip: str | None = Header(default=None)) -> dict:
        """Load the model while the microphone is opening, not while somebody
        waits for words. Answers immediately either way."""
        self._device(authorization, cf_connecting_ip)
        if not await self.learn_transcription():
            raise HTTPException(status_code=503, detail="no transcriber on this computer")
        transcribe_warm()
        return {"warming": True}

    # ── meetings ───────────────────────────────────────────────────────────
    #
    # A meeting recorded in the panel (meeting.py). Its pieces arrive while it
    # is recorded, or later, once a connection that dropped is back; every
    # route here can be sent twice, and the panel sends again until it hears.

    async def _meeting_body(self, request: Request) -> dict:
        data = bytearray()
        async for chunk in _body_chunks(request, 4096):
            data.extend(chunk)
        try:
            body = json.loads(bytes(data) or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="bad body")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="bad body")
        return body

    async def _meeting_door(self, authorization: str, cf_connecting_ip: str | None) -> None:
        self._device(authorization, cf_connecting_ip)
        if not await self.learn_transcription() or not await asyncio.to_thread(meetingmod.supported):
            raise HTTPException(status_code=503, detail="this computer cannot write meetings down")

    @staticmethod
    async def _meeting_answer(fn, *args) -> dict:
        # On the loop, not a thread: what changes a meeting may start its work.
        try:
            out = fn(*args)
            return await out if asyncio.iscoroutine(out) else out
        except KeyError:
            raise HTTPException(status_code=404, detail="no such meeting")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    async def meeting_start(self, request: Request, id: str = Query(default=""),
                            authorization: str = Header(default=""),
                            cf_connecting_ip: str | None = Header(default=None)) -> dict:
        await self._meeting_door(authorization, cf_connecting_ip)
        body = await self._meeting_body(request)
        return await self._meeting_answer(self.meetings.start, id, body.get("title") or "", body.get("started_at"),
                                          body.get("participants"))

    async def meeting_chunk(self, request: Request, id: str = Query(default=""), seq: int = Query(default=-1),
                            authorization: str = Header(default=""),
                            cf_connecting_ip: str | None = Header(default=None)) -> dict:
        await self._meeting_door(authorization, cf_connecting_ip)
        data = bytearray()
        async for chunk in _body_chunks(request, meetingmod.MAX_PIECE_BYTES):
            data.extend(chunk)
        return await self._meeting_answer(self.meetings.piece, id, seq, bytes(data))

    async def meeting_end(self, request: Request, id: str = Query(default=""), pieces: int = Query(default=-1),
                          authorization: str = Header(default=""),
                          cf_connecting_ip: str | None = Header(default=None)) -> dict:
        await self._meeting_door(authorization, cf_connecting_ip)
        body = await self._meeting_body(request)
        return await self._meeting_answer(self.meetings.end, id, None if pieces < 0 else pieces,
                                          body.get("ended_at"))

    async def meeting_speaker(self, request: Request, id: str = Query(default=""),
                              authorization: str = Header(default=""),
                              cf_connecting_ip: str | None = Header(default=None)) -> dict:
        self._device(authorization, cf_connecting_ip)
        body = await self._meeting_body(request)
        return await self._meeting_answer(self.meetings.name, id, body.get("speaker"), body.get("name") or "")

    async def meeting_list(self, authorization: str = Header(default=""),
                           cf_connecting_ip: str | None = Header(default=None)) -> dict:
        self._device(authorization, cf_connecting_ip)
        self.meetings.expire(await asyncio.to_thread(self.meetings.abandoned))
        return {"meetings": await asyncio.to_thread(self.meetings.list)}

    async def meeting_get(self, id: str = Query(default=""), authorization: str = Header(default=""),
                          cf_connecting_ip: str | None = Header(default=None)) -> dict:
        self._device(authorization, cf_connecting_ip)
        return await self._meeting_answer(asyncio.to_thread, self.meetings.full, id)

    async def _meeting_board(self, dev: Device | None, typ: str, data: dict) -> dict:
        """A `board.*` request about meetings: on the company board through
        this person's socket, or answered here when the board is this daemon's."""
        try:
            home = self._board_home()
            if home:
                return await boarddoor.forward(home, typ, data)
            return await getattr(self, "h_" + typ.replace(".", "_"))(dev, data)
        except Err as exc:
            raise HTTPException(status_code=502 if exc.code in ("board_unreachable", "board_untrusted") else 400,
                                detail=str(exc))

    async def meeting_people(self, authorization: str = Header(default=""),
                             cf_connecting_ip: str | None = Header(default=None)) -> dict:
        """Who can be in a meeting and be sent its minutes: the people of this
        Divan (`h_board_people`)."""
        dev = self._device(authorization, cf_connecting_ip)
        return await self._meeting_board(dev, "board.people", {})

    async def meeting_share(self, request: Request, id: str = Query(default=""),
                            authorization: str = Header(default=""),
                            cf_connecting_ip: str | None = Header(default=None)) -> dict:
        """Send a written-up meeting's minutes to some of the people; each
        one's Divan brings them in (`sync_minutes`)."""
        dev = self._device(authorization, cf_connecting_ip)
        to = (await self._meeting_body(request)).get("people")
        if not isinstance(to, list) or not 0 < len(to) <= meetingmod.MAX_PEOPLE or \
                not all(isinstance(k, str) and meetingmod.PERSON.fullmatch(k) for k in to):
            raise HTTPException(status_code=400, detail="say who to share it with")
        to = list(dict.fromkeys(to))
        minutes = await self._meeting_answer(asyncio.to_thread, self.meetings.minutes, id)
        await self._meeting_board(dev, "board.minutes.share", {"to": to, "minutes": minutes})
        log.info("meeting %s shared with %s", id, ", ".join(to))
        return await self._meeting_answer(self.meetings.shared, id, to)

    async def meeting_pdf(self, id: str = Query(default=""), kind: str = Query(default="summary"),
                          authorization: str = Header(default=""),
                          cf_connecting_ip: str | None = Header(default=None)) -> Response:
        """A written-up meeting's summary or decisions, as a PDF made now:
        with the speakers' names and the title as they are."""
        self._device(authorization, cf_connecting_ip)
        if kind not in meeting_pdf.KINDS:
            raise HTTPException(status_code=400, detail="a meeting's PDF is its summary or its decisions")
        doc = await self._meeting_answer(asyncio.to_thread, self.meetings.document, id)
        if doc[kind] is None:
            raise HTTPException(status_code=404, detail="this meeting has no list of decisions")
        data = await self._meeting_answer(asyncio.to_thread, self._meeting_pdf_bytes, doc, kind)
        return Response(content=data, media_type="application/pdf", headers={"Cache-Control": "no-store"})

    @staticmethod
    def _meeting_pdf_bytes(doc: dict, kind: str, said: dict | None = None) -> bytes:
        said = said or meeting_pdf.words(doc.get("language") or "")
        return meeting_pdf.render(kind, {**doc, "participants": [p["name"] for p in doc["participants"]]}, said)

    def _meeting_files(self, doc: dict, chat_id: str) -> list[tuple[str, Path]]:
        """The meeting's PDFs in its chat's own folder, where the chat may
        show them: `(name, path)` each."""
        said = meeting_pdf.words(doc.get("language") or "")
        folder = chat_scratch(chat_id)
        out = []
        for kind in meeting_pdf.KINDS:
            if doc.get(kind) is None:
                continue
            path = folder / meeting_pdf.file_name(doc["title"] or said[kind], kind, said)
            meetingmod._write(path, self._meeting_pdf_bytes(doc, kind, said))
            out.append((path.name, path))
        return out

    async def sync_minutes(self) -> None:
        """Minutes the people of this Divan shared with its owner, brought in
        from the company board in the order they were shared: each kept as a
        meeting here (`Meetings.receive`) and posted, PDFs and all, in its
        own chat. Where it got to is kept beside the meetings, and it moves on
        past whatever cannot be read; minutes kept but not posted are tried
        again on the next round, and after a restart."""
        if getattr(self, "_unposted", None) is None:
            self._unposted = {m["id"] for m in await asyncio.to_thread(self.meetings.unposted)}
        mark = self.meetings.store.root / "inbox.json"
        held = await asyncio.to_thread(meetingmod._read_json, mark)
        since = held.get("since") if isinstance(held, dict) else 0
        since = since if isinstance(since, int) and since >= 0 else 0
        home = self._board_home()
        try:
            answer = (await boarddoor.forward(home, "board.minutes.inbox", {"since": since}) if home
                      else await self.h_board_minutes_inbox(None, {"since": since}))
        except Err as exc:
            log.info("shared meetings: %s", exc)
            answer = {}
        for item in answer.get("minutes") or []:
            if not isinstance(item, dict) or not isinstance(item.get("seq"), int):
                continue
            m = await asyncio.to_thread(self.meetings.receive, item.get("minutes"), item.get("from"))
            if m is None:
                log.warning("shared meetings: #%s is not the minutes of a meeting; left out", item["seq"])
            else:
                log.info("meeting shared by %s brought in as %s", m["shared_by"]["key"], m["id"])
                self._unposted.add(m["id"])
            since = max(since, item["seq"])
            await asyncio.to_thread(meetingmod._write_json, mark, {"since": since})
        # The order they came in; at the first that cannot be posted the round
        # stops, as the rest would most likely fail the same way.
        waiting = [m for m in map(self.meetings.store.get, self._unposted) if m and m.get("shared_by")]
        self._unposted = {m["id"] for m in waiting}
        for m in sorted(waiting, key=lambda m: m.get("shared_at") or 0):
            if not await self._post_shared(m):
                break
            self._unposted.discard(m["id"])

    async def _post_shared(self, m: dict) -> bool:
        """Minutes from somebody else, posted in their own chat here."""
        try:
            said = meeting_pdf.words(self.meetings.language_of(m))
            title = m["title"] or time.strftime(said["date_format"], time.localtime(m["started_at"]))
            text = f"**{title}**\n\n{said['shared_note'].format(name=m['shared_by']['name'])}\n\n{m['summary']}"
            chat_id = await self._meeting_deliver({**m, "title": title}, text, None)
        except Exception as exc:
            log.warning("shared meeting %s: not posted yet: %s", m["id"], exc)
            return False
        if chat_id is not None:
            await asyncio.to_thread(self.meetings.posted, m["id"], chat_id)
        return chat_id is not None

    async def _meeting_ask(self, text: str, system: str) -> str | None:
        """A meeting's notes and summary, on the best Claude sign-in with room:
        a meeting has no chat of its own to take an account from."""
        if self.cfg.demo:
            return None
        aid = await self._first_signed_in("claude", set())
        if aid is None:
            return None
        return await naming.call(text, system, self.accounts[aid].env(), provider="claude")

    async def _meeting_deliver(self, m: dict, text: str, transcript: Path | None) -> str | None:
        """The summary, said in the meeting's own chat with the summary and
        the decisions as PDFs: opened the first time, named after the
        meeting, and pushed like a routine's report. Its agent is told where
        the whole transcript is, or who shared it (`residents.notes_block`)."""
        chat = self.db.get_chat(m["chat_id"]) if m.get("chat_id") else None
        if chat is None:
            chat = await self.open_as_agent({"provider": "claude", "title": m["title"]})
            self.db.update_chat(chat["id"], title_by="user")
            self.meetings.chat_opened(m["id"], chat["id"])
        doc = await asyncio.to_thread(self.meetings.document, m["id"])
        try:
            files = await asyncio.to_thread(self._meeting_files, {**doc, "title": m["title"]}, chat["id"])
        except Exception:
            # The words are what matter: posted without their PDFs, which
            # the meeting's page still makes.
            log.exception("meeting %s: no PDFs", m["id"])
            files = []
        if files:
            text += "\n\n" + "\n".join(f"[{name}](<{path}>)" for name, path in files)
        note = {"kind": "meeting", "title": m["title"], "files": [str(p) for _, p in files]}
        if transcript is not None:
            note["transcript"] = str(transcript)
        if m.get("shared_by"):
            note["shared_by"] = m["shared_by"].get("name") or m["shared_by"].get("key")
        ev = await self.say_at_home(chat["id"], text, residentsmod.DELIVERED_SEGMENT,
                                    {"kind": "meeting", "meeting_id": m["id"]}, note)
        return chat["id"] if ev is not None else None

    # ── the office ─────────────────────────────────────────────────────────
    async def _start_office(self) -> None:
        if self._office_task is None and self.cfg.office:
            self._office_task = asyncio.create_task(self.office.run())

    def _mount_office(self) -> None:
        page = Path(__file__).parent / "office_page"
        if not (page / "index.html").exists():
            return
        from fastapi.staticfiles import StaticFiles

        class Page(StaticFiles):
            """The same files, never kept: a browser that guesses how long they
            stay fresh keeps last week's page beside this week's daemon."""

            def file_response(self, *a, **kw):
                r = super().file_response(*a, **kw)
                r.headers["cache-control"] = "no-cache"
                return r

        self.app.mount("/office", Page(directory=str(page), html=True), name="office")

    async def office_status(self, authorization: str = Header(default=""), token: str = Query(default=""),
                            cf_connecting_ip: str | None = Header(default=None)):
        self._device(authorization, cf_connecting_ip, token)
        return self.office.status()

    async def office_poll(self, after: int = Query(default=0), authorization: str = Header(default=""),
                          token: str = Query(default=""),
                          cf_connecting_ip: str | None = Header(default=None)):
        """What the office page has not seen since `after` (office.DivanOffice.poll)."""
        self._device(authorization, cf_connecting_ip, token)
        if not self.cfg.office:
            raise HTTPException(status_code=404, detail="the office is off on this computer (office = true in config.toml)")
        await self._start_office()
        if after <= 0:
            # Which way a page came in, once per page: the first thing to know
            # when somebody says the office stays empty.
            log.warning("office: page opened (%s)", "tunnel" if cf_connecting_ip else "direct")
        return JSONResponse(self.office_feed.poll(after), headers={"Cache-Control": "no-store"})

    async def office_chat(self, id: str = Query(...), authorization: str = Header(default=""),
                          token: str = Query(default=""),
                          cf_connecting_ip: str | None = Header(default=None)):
        """One chat as the office's speech bubble shows it: what it is, whether it
        is working, and the last few things said and done in it."""
        self._device(authorization, cf_connecting_ip, token)
        if not self.cfg.office:
            raise HTTPException(status_code=404, detail="the office is off on this computer")
        chat = self.db.get_chat(id)
        if chat is None:
            raise HTTPException(status_code=404, detail="no such chat")
        items = []
        for ev in self.db.recent_events(id, 80):
            kind, data = ev.get("event") or ev.get("type"), ev.get("data") or {}
            if kind == "message.user" and data.get("text"):
                items.append({"who": "you", "text": str(data["text"])[:600], "ts": ev.get("ts")})
            elif kind == "message.assistant" and data.get("text"):
                items.append({"who": "agent", "text": str(data["text"])[:900], "ts": ev.get("ts")})
            elif kind == "tool.use":
                inp = data.get("input") or {}
                hint = ""
                if isinstance(inp, dict):
                    hint = str(inp.get("description") or inp.get("command") or inp.get("file_path")
                               or inp.get("pattern") or inp.get("url") or "")
                items.append({"who": "tool", "text": f"{data.get('tool') or 'Tool'}: {hint}"[:200], "ts": ev.get("ts")})
        return JSONResponse({"id": id, "title": chat.get("title") or "", "status": chat.get("status") or "idle",
                             "project": chat.get("project") or "", "items": items[-14:]},
                            headers={"Cache-Control": "no-store"})

    async def office_send(self, request: Request, authorization: str = Header(default=""),
                          token: str = Query(default=""),
                          cf_connecting_ip: str | None = Header(default=None)):
        """A message typed into the office's speech bubble: the same send a chat
        screen makes, named so a retried request is not run twice."""
        dev = self._device(authorization, cf_connecting_ip, token)
        if not self.cfg.office:
            raise HTTPException(status_code=404, detail="the office is off on this computer")
        body = await request.json()
        chat_id, text = str(body.get("chat") or ""), str(body.get("text") or "").strip()
        if not chat_id or not text or self.db.get_chat(chat_id) is None:
            raise HTTPException(status_code=400, detail="a chat and some text")
        try:
            return await self.h_chat_send(dev, {"chat_id": chat_id, "text": text,
                                                "client_id": str(body.get("client_id") or "")[:100] or None})
        except Err as exc:
            return JSONResponse({"code": exc.code, "detail": str(exc)}, status_code=409)

    async def office_archive(self, request: Request, authorization: str = Header(default=""),
                             token: str = Query(default=""),
                             cf_connecting_ip: str | None = Header(default=None)):
        """A character dragged out of the office's door: its chat archived, the
        same as the chat menu's Archive. The office then walks it out."""
        dev = self._device(authorization, cf_connecting_ip, token)
        if not self.cfg.office:
            raise HTTPException(status_code=404, detail="the office is off on this computer")
        body = await request.json()
        chat_id = str(body.get("chat") or "")
        if not chat_id or self.db.get_chat(chat_id) is None:
            raise HTTPException(status_code=400, detail="no such chat")
        try:
            await self.h_chat_update(dev, {"chat_id": chat_id, "archived": 1})
        except Err as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return {"ok": True}

    async def office_report(self, request: Request, authorization: str = Header(default=""),
                            token: str = Query(default=""),
                            cf_connecting_ip: str | None = Header(default=None)):
        """A page that could not start says why, so it is in the log, not only in
        a browser console nobody here can see."""
        self._device(authorization, cf_connecting_ip, token)
        body = (await request.body())[:2000].decode("utf-8", "replace")
        log.warning("office: page says %s", body)
        return {"ok": True}

    async def office_stream(self, request: Request, authorization: str = Header(default=""),
                            token: str = Query(default=""),
                            cf_connecting_ip: str | None = Header(default=None)):
        """The hook lines, as server-sent events: what is kept first, then each
        one as it lands. Each event is `[epoch_ms, line]`; the page replays the
        kept ones at their own times so the office comes up as it is now."""
        dev = self._device(authorization, cf_connecting_ip, token)
        if not self.cfg.office:
            raise HTTPException(status_code=404, detail="the office is off on this computer (office = true in config.toml)")
        via = tunnel_via(cf_connecting_ip, request.client.host if request.client else None)
        email = ACCESS_EMAIL.get() if via else None
        await self._start_office()
        feed = self.office_feed
        q = feed.watch()
        backlog = feed.backlog()
        rooms = feed.rooms()

        async def events():
            try:
                yield "retry: 3000\n\n"
                yield "event: rooms\ndata: " + json.dumps(rooms, ensure_ascii=False) + "\n\n"
                yield "event: backlog\ndata: " + json.dumps([[int(t * 1000), l, r] for t, l, r in backlog],
                                                            ensure_ascii=False) + "\n\n"
                while True:
                    if await request.is_disconnected() or not _door_admitted(self, dev, via, email):
                        return
                    try:
                        item = await asyncio.wait_for(q.get(), 15)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if item[0] == "rooms":
                        yield "event: rooms\ndata: " + json.dumps(item[1], ensure_ascii=False) + "\n\n"
                    else:
                        _, t, line, room = item
                        yield "data: " + json.dumps([int(t * 1000), line, room], ensure_ascii=False) + "\n\n"
            finally:
                feed.unwatch(q)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # ── the screen ─────────────────────────────────────────────────────────
    async def screen_jpg(self, authorization: str = Header(default=""), token: str = Query(default=""),
                         w: int = Query(default=screenmod.MAX_W), q: int = Query(default=screenmod.QUALITY),
                         display: str = Query(default=""),
                         cf_connecting_ip: str | None = Header(default=None)):
        """One frame. The token rides as a query parameter for the same reason
        it does on /files: an <img> tag cannot carry a header."""
        self._device(authorization, cf_connecting_ip, token)
        try:
            data, meta = await screenmod.grab(max(320, min(3840, w)), max(20, min(90, q)),
                                              display or None)
        except screenmod.ScreenError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        return Response(content=data, media_type="image/jpeg", headers={
            # Every frame is a new picture at the same URL, so nothing may keep
            # one. The sizes ride along for a client that wants to lay out
            # before the image has decoded.
            "Cache-Control": "no-store, max-age=0",
            "X-Screen-Width": str(meta["screen_w"]),
            "X-Screen-Height": str(meta["screen_h"]),
            "X-Screen-Display": str(meta.get("display") or ""),
        })

    async def h_screen_info(self, dev: Device, d: dict) -> dict:
        """What this machine can do, and whether it is currently allowed to."""
        return {**screenmod.available(), "enabled": self.cfg.remote_control and not _is_demo(self)}

    async def h_screen_enable(self, dev: Device, d: dict) -> dict:
        """Turn control on or off.

        Announced to everybody, not just the device that asked: a computer that
        has just become drivable from a phone is something every other paired
        device deserves to be told, and the one thing this feature must never
        be is quiet.
        """
        on = bool(d.get("enabled"))
        if on and _is_demo(self):
            raise Err("forbidden", "remote control is not available in demo mode")
        if on and not screenmod.available()["control"]:
            raise Err("unsupported", "clicking is not implemented on this platform yet")
        changed = on != self.cfg.remote_control
        if changed:
            self.cfg.remote_control = on
            self.cfg.save()
            log.warning("remote control %s by device %s (%s)",
                        "ENABLED" if on else "disabled", dev.name, dev.id)
        if not on:
            await screenmod.release_inputs()
        if changed:
            await self.broadcast({"seq": None, "chat_id": None, "event": "host.status",
                                  "data": await self.host_info_async(), "ts": time.time()})
        return {"enabled": self.cfg.remote_control}

    async def h_screen_frame(self, dev: Device, d: dict) -> dict:
        """A frame over the socket. The HTTP route above is the one a client
        should normally draw from; this is here for anything holding a socket
        and nothing else — a check that capture works, mostly."""
        try:
            return await screenmod.grab_b64(int(d.get("width") or screenmod.MAX_W),
                                            int(d.get("quality") or screenmod.QUALITY),
                                            d.get("display") or None)
        except screenmod.ScreenError as exc:
            raise Err("screen_failed", str(exc))

    # A shell on this computer (term.py). Reached only through a socket `_admit`
    # let in, like every handler here, and only while `terminal` in config.toml
    # is on; a term belongs to the person whose device opened it and is
    # invisible to everybody else's.
    async def _term_owner(self, dev: Device) -> str | None:
        await self._terminal_gate()
        return self.cfg.person_of(dev.id)

    async def _terminal_gate(self) -> None:
        """The switch in front of every `term.*`. Read from config.toml on every
        request, so turning it off there takes effect without a restart — and
        the shells still open when it does are ended, not left to run on."""
        self.cfg.refresh_tunnel()
        if self.cfg.terminal and not _is_demo(self):
            return
        live = [t for t in self.terms.terms.values() if not t.ended]
        if live:
            await asyncio.gather(*(self.terms.kill(t, "terminal_disabled") for t in live),
                                 return_exceptions=True)
        raise Err("terminal_disabled", "the terminal is turned off on this computer")

    async def h_term_open(self, dev: Device, d: dict, ws: WebSocket) -> dict:
        owner = await self._term_owner(dev)
        cwd = d.get("cwd")
        if cwd:
            if err := self.policy.cwd_error(str(cwd)):
                raise Err(err, "that folder cannot be opened")
            cwd = str(Path(str(cwd)).expanduser().resolve())
        else:
            cwd = str(Path.home())
        t = self.terms.open(ws, owner, dev.id, d, cwd)
        log.warning("device %s (%s) opened a terminal (%s, pid %s) in %s",
                    dev.name, dev.id, t.id, t.pid, cwd)
        return t.public()

    async def h_term_write(self, dev: Device, d: dict) -> dict:
        t = self.terms.get(await self._term_owner(dev), d.get("term_id"))
        return {"written": await self.terms.write(t, d.get("data"))}

    async def h_term_resize(self, dev: Device, d: dict) -> dict:
        t = self.terms.get(await self._term_owner(dev), d.get("term_id"))
        self.terms.resize(t, d)
        return {"cols": t.cols, "rows": t.rows}

    async def h_term_attach(self, dev: Device, d: dict, ws: WebSocket) -> dict:
        t = self.terms.get(await self._term_owner(dev), d.get("term_id"))
        self.terms.attach(t, ws)
        return t.public()

    async def h_term_close(self, dev: Device, d: dict, ws: WebSocket) -> dict:
        t = self.terms.get(await self._term_owner(dev), d.get("term_id"))
        return {"term_id": t.id, "ended": await self.terms.close(t, ws)}

    async def h_term_list(self, dev: Device, d: dict, ws: WebSocket) -> dict:
        return {"terms": self.terms.list(await self._term_owner(dev), ws), "max": termmod.MAX_TERMS}

    async def h_screen_input(self, dev: Device, d: dict, ws: WebSocket | None = None) -> dict:
        """Move, click, scroll or type. Coordinates are 0..1 across the whole
        desktop, so no client ever has to learn the resolution."""
        self._control_gate()
        # Asked on every call rather than trusted from when control was turned
        # on: a Mac whose Accessibility grant has gone — a Python upgrade is a
        # new binary as far as macOS is concerned — still takes every posted
        # click and quietly drops it. Saying why beats a pointer that never moves.
        can, why = screenmod.control_state()
        if not can:
            raise Err("control_unavailable", why or "this computer cannot be controlled")
        try:
            display = d.get("display") or None
            for action in (d.get("actions") or [d]):
                await screenmod.act(action, action.get("display") or display, owner=ws or dev.id,
                                    allowed=lambda: self.cfg.remote_control and self._still_paired(dev.id)
                                    and (ws is None or ws in self.clients))
        except screenmod.ScreenError as exc:
            raise Err("screen_failed", str(exc))
        return {"ok": True}

    # ── handovers: captchas, sign-ins and codes (captcha.py) ──────────────
    async def _captcha_told(self, what: str, c: "captchamod.Case") -> None:
        """Every phone hears that a handover opened or closed; on opening, the
        ones with push on are sent one, since nobody solves a captcha they do
        not know about.

        One that belongs to a chat is also written into that chat's event log
        (`handover.open`, `handover.closed`), so the card sits in the thread
        where the agent asked, outlives a reconnect, and is closed as
        `dropped` by the next start if this process dies with it open
        (db.py). The `captcha` event stays for app builds from before it."""
        await self.broadcast({"event": "captcha", "chat_id": c.chat_id,
                              "data": {"what": what, **c.public()}, "ts": time.time()})
        if c.chat_id and self.db.get_chat(c.chat_id) is not None:
            if what == "open":
                chat = self.db.unarchive(c.chat_id)
                if chat is not None:
                    await self.broadcast({"seq": None, "chat_id": c.chat_id, "event": "chat.updated",
                                          "data": chat, "ts": time.time()})
                payload = {"handover_id": c.id, "reason": c.reason, "url": _bare_url(c.url),
                           "title": (c.title or "")[:200], "deadline": c.deadline}
                await self.broadcast(self.db.append_event(c.chat_id, "handover.open", payload))
            else:
                await self.broadcast(self.db.append_event(c.chat_id, "handover.closed", {
                    "handover_id": c.id, "reason": c.reason, "state": c.outcome or "cancelled"}))
        if what != "open":
            return
        where = (captchamod.site(c.url) or "browser")[:80]
        for d in self._phones():
            if c.reason == "captcha":
                text = push_words(CAPTCHA_PUSH_TEXT, "captcha_push", d.lang)
            else:
                text = push_words(HANDOVER_PUSH_TEXT, "handover_push", d.lang)[c.reason]
            # A handover in a chat opens that chat at its card; one with no
            # chat (a sign-in of the computer's own) opens the full screen.
            # Either way it says what kind it is, so the full screen is titled
            # and masks a password as the card would.
            data = ({"kind": "handover", "handover_id": c.id, "reason": c.reason}
                    if c.chat_id else {"kind": "captcha", "captcha_id": c.id, "reason": c.reason})
            await send_push([d.push_token], self.cfg.host_name, text.format(where=where), {
                **data, "chat_id": c.chat_id, "device_id": d.id, "host_name": self.cfg.host_name,
            })

    def _captcha_err(self, exc: "captchamod.CaptchaError") -> Err:
        return Err(exc.code, str(exc))

    async def h_captcha_open(self, dev: Device, d: dict) -> dict:
        """An agent's `divan captcha` (and `divan handover`): find the box, or
        the page, and hold it for the phone. With `wait`, answered only once it
        is done, given up or timed out — with how it ended, never with what
        was typed."""
        try:
            c = await self.captchas.open(
                port=int(d["port"]) if d.get("port") else None,
                chat_id=str(d.get("chat_id") or "") or None,
                selector=str(d.get("selector") or "") or None,
                url_match=str(d.get("url_match") or d.get("url") or "") or None,
                whole=bool(d.get("whole")),
                timeout_s=float(d.get("timeout_s") or captchamod.DEFAULT_TIMEOUT_S),
                reason=str(d.get("reason") or "captcha"),
                until=str(d.get("until") or "") or None)
        except captchamod.CaptchaError as exc:
            raise self._captcha_err(exc)
        if d.get("wait"):
            return await self.captchas.wait(c.id, cancel_on_drop=lambda: not getattr(self, "stopping", False))
        return c.public()

    async def h_captcha_list(self, dev: Device, d: dict) -> dict:
        return {"captchas": self.captchas.open_cases()}

    async def h_captcha_frame(self, dev: Device, d: dict) -> dict:
        # One view of it (the card, the full screen, the card after a reopen)
        # is what holds a picture, not the phone: an app that names its view
        # gets a picture in every new one. An older app names none, and its
        # one full screen is the device's.
        view = str(d.get("viewer") or "")[:64]
        try:
            return await self.captchas.frame(str(d.get("id") or ""),
                                             int(d.get("width") or captchamod.FRAME_W),
                                             viewer=f"{dev.id}/{view}" if view else dev.id)
        except captchamod.CaptchaError as exc:
            raise self._captcha_err(exc)

    async def h_captcha_input(self, dev: Device, d: dict) -> dict:
        try:
            await self.captchas.input(str(d.get("id") or ""), list(d.get("actions") or []),
                                      d.get("frame"), d.get("host"))
        except captchamod.CaptchaError as exc:
            raise self._captcha_err(exc)
        return {"ok": True}

    async def h_captcha_finish(self, dev: Device, d: dict) -> dict:
        """The person says it is done (or gives up) before the page does."""
        state = "cancelled" if d.get("cancel") else "solved"
        return await self.captchas.finish(str(d.get("id") or ""), state)

    # The handover names for the same five (docs/PROTOCOL.md, Handovers).
    async def h_handover_open(self, dev: Device, d: dict) -> dict:
        return await self.h_captcha_open(dev, d)

    async def h_handover_list(self, dev: Device, d: dict) -> dict:
        return {"handovers": self.captchas.open_cases()}

    async def h_handover_frame(self, dev: Device, d: dict) -> dict:
        return await self.h_captcha_frame(dev, d)

    async def h_handover_input(self, dev: Device, d: dict) -> dict:
        return await self.h_captcha_input(dev, d)

    async def h_handover_finish(self, dev: Device, d: dict) -> dict:
        return await self.h_captcha_finish(dev, d)

    def _control_gate(self) -> None:
        """The one switch in front of everything that touches this computer:
        the pointer, the keyboard and the clipboard alike."""
        if _is_demo(self) or not self.cfg.remote_control:
            raise Err("control_disabled", "remote control is turned off on this computer")

    async def h_screen_clipboard_get(self, dev: Device, d: dict) -> dict:
        """This computer's clipboard, as text, for the device driving it —
        after a copy shortcut, so what was just selected reaches the phone or
        the browser. Behind the control switch: a clipboard is where
        passwords go."""
        self._control_gate()
        try:
            return await screenmod.clipboard_get()
        except screenmod.ScreenError as exc:
            raise Err("screen_failed", str(exc))

    async def h_screen_clipboard_set(self, dev: Device, d: dict) -> dict:
        """Put text on this computer's clipboard, ahead of a paste shortcut."""
        self._control_gate()
        text = d.get("text")
        if not isinstance(text, str):
            raise Err("bad_request", "text is required")
        if len(text) > screenmod.CLIPBOARD_MAX:
            raise Err("too_large", f"more than {screenmod.CLIPBOARD_MAX} characters")
        try:
            out = await screenmod.clipboard_set(text)
        except screenmod.ScreenError as exc:
            raise Err("screen_failed", str(exc))
        log.info("clipboard set by device %s (%s): %d characters", dev.name, dev.id, len(text))
        return out

    async def files(self, path: str = Query(...), authorization: str = Header(default=""), token: str = Query(default=""),
                    download: int = Query(default=0),
                    cf_connecting_ip: str | None = Header(default=None)) -> FileResponse:
        """Serve a file to the phone.

        Two kinds of file come through here: something the phone uploaded
        (images, voice notes — they live under the uploads folder), and
        something the agent wants the person to see — a screenshot it took, a
        PDF it built. The second kind lives wherever the agent put it, so the
        rule is the path policy's: inside an allowed root and not a secret.
        A third kind is a file in a chat's own TMPDIR (its scratch folder,
        which the policy keeps out with the rest of the divan home): served
        only when that same chat showed it, i.e. one of its messages carries
        it as an attachment, and only while it is still inside that chat's
        folder. Another chat's folder, the scratch root and the rest of the
        home stay refused.
        `download=1` asks the browser to save rather than display. Anything
        that is not a picture, a recording, a PDF or plain text is a download
        whatever was asked, and nothing is shown with a way to run (see
        `served_inert`).
        """
        self._device(authorization, cf_connecting_ip, token)
        p = Path(path).expanduser().resolve()
        uploaded = UPLOAD_DIR.resolve() in p.parents and p.is_file()
        if not uploaded and not self.policy.is_servable(p) and not self._shown_from_scratch(p):
            raise HTTPException(status_code=404, detail="not found")
        # Starlette's own guess, made here so that the decision is made on it.
        mt = media_type_of(p) or mimetypes.guess_type(p.name)[0] or "text/plain"
        inline, headers = served_inert(mt)
        return FileResponse(str(p), media_type=mt, headers=headers,
                            filename=p.name if download or not inline else None)

    def _shown_from_scratch(self, p: Path) -> bool:
        """A file in a chat's scratch folder that this same chat showed.

        The folder is named after the chat, so only that chat's messages are
        read: this runs on the event loop, and reading every chat's held the
        whole daemon for seconds on a busy computer (26 Dec 2026)."""
        try:
            cid = p.relative_to(config.SCRATCH_DIR.resolve()).parts[0]
        except (OSError, ValueError, IndexError):
            return False
        return attachments.in_chat_scratch(p, cid) and self.db.chat_showed(cid, str(p))

    async def agent_art_file(self, name: str = Query(...), authorization: str = Header(default=""),
                             cf_connecting_ip: str | None = Header(default=None)) -> FileResponse:
        """One picture of an agent's look, by the plain file name
        `agent.looks` gave for it. Only a header carries the token here: the
        clients fetch these with one, and a token in an address is a token in
        every log and history that address passes through. `v`, the version
        the list came with, is in the address only so a changed pack is a new
        address; whatever it says, today's file is what is sent."""
        self._device(authorization, cf_connecting_ip)
        path = await asyncio.to_thread(agent_art.find, name)
        if path is None:
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(str(path), media_type="image/png",
                            headers={"Cache-Control": "private, max-age=86400",
                                     "X-Content-Type-Options": "nosniff"})

    # ── the board (Plane) ──────────────────────────────────────────────────
    def plane_gateway(self, binds: list[str]):
        """Local and registered peers' boards on port + 1.

        Only the panel's own origins may frame it. This listener also serves
        peers when the gateway itself has no Plane configured.
        """
        upstream = str(self.cfg.plane.get("url") or "").strip()
        from .peer_plane import Boards, LocalBoard
        ancestors = [f"http://{b}:{self.cfg.port}" for b in binds]
        # On the tunnel the panel is a sibling of the gateway's public name
        # (divan.example.dev beside plane.example.dev).
        public = urlsplit(str(self.cfg.plane.get("public") or "").strip()).hostname or ""
        parent = ".".join(public.split(".")[1:])
        if parent.count(".") >= 1:
            ancestors.append(f"https://*.{parent}")
        from .plane_sync import labels
        local = (LocalBoard(upstream, self.plane_key, ancestors, session_for=plane_gw.stored_session,
                              labels=labels(self.cfg.plane), via=plane_gw.via_of(self.cfg.plane),
                              holder_of=self.plane_holder, door_of=self.board_door)
                 if upstream.startswith(("http://", "https://")) else None)
        return Boards(self, local, ancestors)

    def plane_holder(self, device_id: str) -> str | None:
        """Whose a board pass is, asked again on every request through the
        gateway: the person of the device it was made for, or None once that
        device is no longer paired. A pass outlived a revoke by twelve hours."""
        if not self._still_paired(device_id):
            return None
        self.cfg.refresh_tunnel()
        return self.cfg.person_of(device_id) or ""

    def board_door(self, device_id: str, via: str | None, email: str | None) -> str | None:
        """Whose a board ticket or pass is, if its device and current tunnel rules still admit it."""
        if not device_id:
            return None
        self.cfg.reload_devices()
        self.cfg.refresh_tunnel()
        dev = self.cfg.devices.get(device_id)
        if dev is None:
            return None
        if via is None:
            if dev.tunnel:
                return None
        elif not dev.tunnel or not _tunnel_admitted(self, via, email):
            return None
        return self.cfg.person_of(device_id) or ""

    async def plane_pass(self, request: Request, authorization: str = Header(default=""),
                         cf_connecting_ip: str | None = Header(default=None)) -> dict:
        """Where the board answers for this page, and the ticket its frame
        carries there to be let in (plane_gateway.py: the gateway trades it
        for a pass of its own host, bound to this device). Only a device
        through the whole door gets one."""
        dev = self._device(authorization, cf_connecting_ip)
        self.cfg.refresh_tunnel()
        person = self.cfg.person_of(dev.id) or ""
        upstream = str(self.cfg.plane.get("url") or "").strip().rstrip("/")
        if not upstream:
            return {"base": "", "upstream": "", "forward": False}
        email = ACCESS_EMAIL.get() if cf_connecting_ip else None
        return {"base": self._plane_base(request, cf_connecting_ip), "upstream": upstream,
                "ticket": plane_gw.ticket(self.plane_key, person, dev.id, email=email),
                "forward": upstream.startswith(("http://", "https://"))}

    def _plane_base(self, request: Request, cf_connecting_ip: str | None) -> str:
        host = request.url.hostname or ""
        if cf_connecting_ip:
            base = str(self.cfg.plane.get("public") or "").strip().rstrip("/")
            return base if base and plane_gw.shared_domain(host, urlsplit(base).hostname or "") else ""
        h = f"[{host}]" if ":" in host else host
        return f"http://{h}:{self.cfg.port + 1}"

    # ── previews (preview.py) ──────────────────────────────────────────────
    async def h_preview_open(self, dev: Device, d: dict) -> dict:
        """A link that opens the dev server on `port` for this device: good
        once, for ten minutes, through the door this device uses."""
        try:
            port = int(d.get("port"))
        except (TypeError, ValueError):
            raise Err("bad_request", "port must be a number")
        if self._preview_port(str(port)) is None:
            raise Err("forbidden", f"port {port} is not in this computer's preview range")
        self.cfg.refresh_preview_host()
        origin = previewmod.origin_for(self.cfg.preview_host, dev.tunnel, self.cfg.port)
        if origin is None:
            raise Err("previews_off", "previews are off: set preview_host in config.toml (docs/PREVIEW.md)")
        now = self.preview_clock()
        keep = d.get("keep_prefix") is True
        ticket = previewmod.mint_ticket(self.preview_key, port, dev.id, now, keep=keep)
        base = previewmod.prefix(port) + "/"
        path = f"{base}?{previewmod.TICKET_PARAM}={ticket}"
        return {"port": port, "base": base, "keep_prefix": keep, "path": path, "url": origin + path,
                "ticket": ticket, "expires_at": int(now) + previewmod.TICKET_TTL_S,
                "listening": await asyncio.to_thread(previewmod.listening, port)}

    def _preview_port(self, text: str) -> int | None:
        """The port in a preview path if `preview_ports` allows it, read as the
        file says now: a hand edit needs no restart."""
        self.cfg.refresh_tunnel()
        return previewmod.port_of(text, self.cfg.preview_ports)

    def _preview_door(self, device_id: str | None, via: str | None,
                      email: str | None = None) -> Device | None:
        """The device a ticket or cookie was made for, if it is still paired and
        this request came in by its door and current tunnel lists."""
        if not device_id:
            return None
        self.cfg.reload_devices()
        dev = self.cfg.devices.get(device_id)
        if dev is None:
            return None
        if via is None:
            return None if dev.tunnel else dev
        self.cfg.refresh_tunnel()
        return dev if dev.tunnel and _tunnel_admitted(self, via, email) else None

    def _preview_http_client(self):
        """One connection pool per event loop: a test client runs each on its own."""
        import httpx
        loop = asyncio.get_running_loop()
        if self._preview_client is None or self._preview_client[0] is not loop:
            # No proxy from the environment (trust_env), no redirect followed:
            # the only place this client goes is 127.0.0.1.
            self._preview_client = (loop, httpx.AsyncClient(
                trust_env=False, follow_redirects=False,
                timeout=httpx.Timeout(connect=5.0, read=None, write=None, pool=30.0),
                limits=httpx.Limits(max_connections=64, max_keepalive_connections=16)))
        return self._preview_client[1]

    async def preview_close(self) -> None:
        """Let go of the dev servers' connections, at shutdown."""
        held, self._preview_client = self._preview_client, None
        if held is not None and held[0] is asyncio.get_running_loop():
            await held[1].aclose()

    def _is_device_token(self, token: str) -> bool:
        return bool(token) and (self.cfg.find_device_by_token(token) is not None
                                or self.cfg.was_revoked(token))

    @staticmethod
    def _preview_refused(status: int, text: str) -> Response:
        return Response(text + "\n", status_code=status, media_type="text/plain",
                        headers={"Cache-Control": "no-store"})

    async def preview_bare(self, request: Request, port: str) -> Response:
        """`/preview/5173` is `/preview/5173/`: the cookie's path ends in a slash."""
        if self._preview_port(port) is None:
            return self._preview_refused(403, f"port {port} is not open to previews")
        qs = request.url.query
        return Response(status_code=308, headers={
            "Location": f"/preview/{port}/" + (f"?{qs}" if qs else ""), "Cache-Control": "no-store"})

    async def preview_http(self, request: Request, port: str, rest: str) -> Response:
        p = self._preview_port(port)
        if p is None:
            return self._preview_refused(403, f"port {port} is not open to previews")
        peer = request.client.host if request.client else None
        try:
            via = tunnel_via(request.headers.get("cf-connecting-ip"), peer)
        except ForgedTunnel:
            return self._preview_refused(403, "forbidden")
        proto = "https" if via is not None or request.url.scheme == "https" else "http"
        email = ACCESS_EMAIL.get() if via else None
        now = self.preview_clock()
        ticket = request.query_params.get(previewmod.TICKET_PARAM)
        if ticket is not None and request.method in ("GET", "HEAD"):
            got = previewmod.read_ticket(self.preview_key, ticket, now)
            # A ticket minted before this daemon started may already have been
            # spent with the one before it, which kept the record of that.
            if got is None or got.port != p or got.minted < int(self.started) \
                    or not self.preview_used.spend(got.nonce, got.minted, now):
                return self._preview_refused(401, "this preview link was used or has expired: "
                                                  f"run `divan preview {p}` again")
            dev = self._preview_door(got.device, via, email)
            if dev is None:
                return self._preview_refused(401, "this preview link is not for this device or door")
            log.info("preview of port %d opened by %s (%s)", p, dev.name, dev.id)
            clean = previewmod.clean_query(request.url.query)
            path = (request.scope.get("raw_path") or request.url.path.encode()).decode("latin-1")
            cookie = (f"{previewmod.COOKIE}={previewmod.mint_cookie(self.preview_key, p, dev.id, now, keep=got.keep)}; "
                      f"Path={previewmod.prefix(p)}/; Max-Age={previewmod.COOKIE_TTL_S}; HttpOnly; "
                      f"SameSite=Lax" + ("; Secure" if proto == "https" else ""))
            return Response(status_code=303, headers={
                "Location": path + (f"?{clean}" if clean else ""),
                "Set-Cookie": cookie, "Cache-Control": "no-store"})
        held = request.cookies.get(previewmod.COOKIE) or ""
        got = previewmod.read_cookie(self.preview_key, held, p, now) if held else None
        dev = self._preview_door(got[0], via, email) if got else None
        if dev is None:
            return self._preview_refused(401, f"open this preview with a fresh link: divan preview {p}")
        import httpx
        client = self._preview_http_client()
        headers = previewmod.upstream_headers(
            request.headers.items(), p, proto=proto, host=request.headers.get("host", ""),
            client=via or peer, is_device_token=self._is_device_token,
            preview_host=self.cfg.preview_host)
        has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
        url = httpx.URL(f"http://127.0.0.1:{p}/").copy_with(raw_path=previewmod.target(request.scope, port, got[1]))
        req = client.build_request(request.method, url, headers=headers,
                                   content=request.stream() if has_body else None)
        try:
            r = await client.send(req, stream=True)
        except httpx.ConnectError:
            return self._preview_refused(502, f"nothing is listening on port {p}")
        except httpx.HTTPError as exc:
            return self._preview_refused(502, f"the dev server on port {p} did not answer ({type(exc).__name__})")

        async def body():
            try:
                async for chunk in r.aiter_raw():
                    if not self._preview_door(dev.id, via, email):
                        break
                    yield chunk
            finally:
                await r.aclose()

        out = StreamingResponse(body(), status_code=r.status_code)
        out.raw_headers = previewmod.downstream_headers(r.headers.multi_items(), p)
        return out

    async def preview_ws(self, ws: WebSocket, port: str, rest: str) -> None:
        """A dev server's WebSocket (hot reload), by the same cookie and door."""
        import websockets
        p = self._preview_port(port)
        peer = ws.client.host if ws.client else None
        try:
            via = tunnel_via(ws.headers.get("cf-connecting-ip"), peer)
        except ForgedTunnel:
            via, p = None, None
        email = ACCESS_EMAIL.get() if via else None
        held = ws.cookies.get(previewmod.COOKIE) or ""
        got = previewmod.read_cookie(self.preview_key, held, p, self.preview_clock()) if p and held else None
        dev = self._preview_door(got[0], via, email) if got else None
        if dev is None:
            await ws.close(code=1008)
            return
        proto = "https" if via is not None or ws.url.scheme == "wss" else "http"
        skip = {"sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions",
                "sec-websocket-protocol", "host"}
        headers = [(k, v) for k, v in previewmod.upstream_headers(
            ws.headers.items(), p, proto=proto, host=ws.headers.get("host", ""),
            client=via or peer, is_device_token=self._is_device_token,
            preview_host=self.cfg.preview_host) if k.lower() not in skip]
        url = f"ws://127.0.0.1:{p}" + previewmod.target(ws.scope, port, got[1]).decode("latin-1")
        protocols = list(ws.scope.get("subprotocols") or [])
        extra = {"proxy": None} if plane_gw.PROXY_ARG else {}
        try:
            up = await websockets.connect(url, additional_headers=headers, subprotocols=protocols or None,
                                          user_agent_header=None, open_timeout=10, ping_interval=None,
                                          max_size=None, **extra)
        except Exception as exc:  # noqa: BLE001 - any failure is "the dev server does not answer"
            log.info("preview websocket to port %d refused: %s", p, exc)
            await ws.close(code=1011)
            return
        await ws.accept(subprotocol=up.subprotocol)
        dev_id = dev.id
        await previewmod.pump_ws(ws, up, lambda: self._preview_door(dev_id, via, email) is not None)

    # ── auth ───────────────────────────────────────────────────────────────
    def _admit(self, token: str, via: str | None, peer: str | None = None) -> tuple[Device | None, str]:
        """The device a token belongs to, if it may come in by this door.

        `via` is the address in `CF-Connecting-IP`, or None for a request that
        did not come through the tunnel. The two doors have their own keys: a
        token made by `web --at` opens the tunnel and nothing else, and a phone's
        token — which never needed to leave the tailnet — does not open the
        tunnel at all. So a link that leaks is worth what the address list lets
        it be worth, and a tunnel that is misconfigured exposes no device that
        was not made for it.

        The second value is why a refusal is one — see `refusal` — and is what
        the panel is told, so that it can say which of these it ran into
        instead of calling every one of them "revoked".
        """
        dev = self.cfg.find_device_by_token(token) if token else None
        if via is None:
            if dev is not None and not dev.tunnel:
                return dev, ""
            return None, self.refusal(token, dev)
        key = self.cfg.tunnel_key(via)
        until = self.tunnel_lock.locked_until(key)
        if until is not None:
            return None, f"locked:{int(until)}:{key}"
        if dev is not None and not dev.tunnel:
            # One of our own tokens at the wrong door: a browser that was paired
            # on the tailnet and then opened through the tunnel. It is refused —
            # it does not open this door, and is not made to — but it is not a
            # guess, and counting its every reconnect is how the panel locked
            # its own household out.
            return None, "not_tunnel_device"
        if dev is None:
            # No token at all is a page that has not been paired yet, not a
            # guess, and is refused without being counted. The same wrong token
            # is counted once however often it comes back — see TunnelLock.
            if token and self.tunnel_lock.fail(key, token):
                log.warning("tunnel address %s locked out for %ds after %d failed sign-ins",
                            via, int(TunnelLock.WINDOW_S), TunnelLock.LIMIT)
                self._alert("locked", addr=via, n=TunnelLock.LIMIT)
            return None, self.refusal(token, None)
        dev.last_addr = via
        if key not in dev.seen_addrs:
            dev.seen_addrs = [*dev.seen_addrs, key][-SEEN_ADDRS_MAX:]
            # Written down before anybody is told: a restart between the two
            # must not turn one arrival into two notifications.
            self.cfg.record()
            # Who Access signed in, where there is an Access to have asked.
            email = ACCESS_EMAIL.get()
            log.warning("tunnel device %s (%s) connected from a new address: %s%s",
                        dev.name, dev.id, via, f", signed in as {email}" if email else "")
            # Access only lets in the listed mails, so a sign-in it names is the
            # owner's own: a push for it is one more banner about himself
            # (30 Nov 2026). Only an arrival nobody vouched for is news.
            if not email:
                self._alert("new_address", name=dev.name, addr=via)
        return dev, ""

    def refusal(self, token: str, dev: Device | None) -> str:
        """Why a token that is not a lock's or a wrong door's was refused.

        `tunnel_only` is a tunnel device off the tunnel; `revoked` a device
        somebody removed; `no_token` a page that has none; `unknown_token`
        anything else. A lock is `locked:<until>:<address>`, said only by
        `_admit`. The panel words each its own way (web/src/lib/refusal.ts).
        """
        if dev is not None:
            return "tunnel_only"
        if not token:
            return "no_token"
        return "revoked" if self.cfg.was_revoked(token) else "unknown_token"

    def _auth(self, ws: WebSocket) -> tuple[Device | None, str]:
        token = ws.query_params.get("token") or ""
        auth = ws.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        peer = ws.client.host if ws.client else None
        try:
            via = tunnel_via(ws.headers.get("cf-connecting-ip"), peer)
        except ForgedTunnel:
            # Refused by TunnelGate before it gets here; never a token's fault,
            # never counted. The callers close it 1008.
            return None, FORGED
        return self._admit(token, via, peer or "?")

    async def h_tunnel_unlock(self, dev: Device, d: dict) -> dict:
        """Lift a tunnel lock on the running daemon. `divan unlock <ip>`
        sends this, and so can a paired phone.

        Not from the tunnel: the one door a lock is about is not the one that
        may open it, so a browser behind it cannot clear its own count.
        """
        if dev.tunnel:
            raise Err("forbidden", "a tunnel device cannot lift a tunnel lock")
        addr = str(d.get("addr") or "").strip()
        if not addr:
            raise Err("bad_request", "addr is required")
        key = self.cfg.tunnel_key(addr)
        was = self.tunnel_lock.unlock(key)
        log.warning("tunnel address %s unlocked by device %s (%s)%s",
                    key, dev.name, dev.id, "" if was else " — it was not locked")
        return {"addr": key, "was_locked": was}

    async def h_tunnel_locks(self, dev: Device, d: dict) -> dict:
        """The addresses locked right now, and when each lifts."""
        if dev.tunnel:
            raise Err("forbidden", "a tunnel device cannot read the tunnel's locks")
        out = []
        for key in list(self.tunnel_lock.until):
            until = self.tunnel_lock.locked_until(key)
            if until is not None:
                out.append({"addr": key, "until": until})
        return {"locks": out}

    # ── the machine directory and its gateway (fleet.py) ───────────────────
    #: The HTTP routes a peer is reached on through `/peer/<id>/…`. Only these:
    #: the gateway is a door to a Divan daemon, not a proxy to anything on it.
    PEER_HTTP = {"upload", "files", "screen.jpg", "dictate", "dictate/warm", "plane/pass", "agent-art",
                 "meeting/start", "meeting/chunk", "meeting/end", "meeting/speaker", "meeting/list", "meeting/get",
                 "office/stream", "office/poll", "office/chat", "office/status",
                 "office/send", "office/archive", "office/report"}
    PEER_OFFICE_ASSETS = {"", "index.html", "office.js", "pixtuoid_web.js",
                          "pixtuoid_web_bg.wasm", "fusion-pixel-8px.woff2"}
    # What of a peer's answer reaches the browser. The body is relayed as the
    # peer sent it (`aiter_raw`), so its length and encoding are the peer's too.
    PEER_HTTP_HEADERS = {"content-type", "content-disposition", "cache-control", "content-length",
                         "content-encoding", "content-range", "accept-ranges", "etag", "last-modified"}
    PEER_ROUTE_TYPES = {
        "screen.jpg": "image/jpeg",
        "agent-art": "image/png",
        "office/stream": "text/event-stream; charset=utf-8",
    }

    def _peer_for(self, dev: Device, peer_id: str) -> fleetmod.Peer | None:
        """The registered peer, if this device's person may use it.

        A credential belongs to the person whose device registered it. On a
        computer with nobody listed in `people`, everybody is that person.
        """
        peer = self.peers.get(peer_id)
        if peer is None:
            return None
        self.cfg.refresh_tunnel()
        if peer.owner and self.cfg.person_names() and self.cfg.person_of(dev.id) != peer.owner:
            return None
        return peer

    async def h_fleet_list(self, dev: Device, d: dict) -> dict:
        """Every computer this one speaks for, that this device's person may
        see. Names and addresses only: a credential is never in an answer."""
        return {"peers": [p.public() for p in self.peers.all() if self._peer_for(dev, p.id)],
                "self": {"name": self.cfg.host_name}}

    async def h_fleet_add(self, dev: Device, d: dict) -> dict:
        """Register a computer from the pairing link its `divan pair` printed.

        The link is tried before anything is written: a computer that does not
        answer, or does not take the token, is not registered. Pairing the same
        address again replaces its credential and keeps its one row.
        """
        if _is_demo(self):
            raise Err("forbidden", "computers cannot be paired in demo mode")
        text = str(d.get("link") or "")
        # Whose computer it is comes first: a link-door code is spent by asking.
        pin = fleetmod.pin_of(text)
        taken = next((p for p in self.peers.all() if pin and (p.link or {}).get("fp") == pin), None)
        self.cfg.refresh_tunnel()
        if taken is not None and not self._peer_for(dev, taken.id):
            raise Err("forbidden", "that computer is registered by somebody else")
        try:
            fields = await fleetmod.register(text, self._own_pin())
        except fleetmod.PeerError as exc:
            raise Err(exc.code, str(exc))
        info = fields["info"]
        old_pem = None
        try:
            if info.get("started_at") == self.started and info.get("name") == self.cfg.host_name:
                # This very daemon, reached by another address. Its own panel
                # already talks to it; a gateway to itself would be a second row.
                raise Err("peer_is_self", "that link is for this computer")
            owner = self.cfg.person_of(dev.id) if self.cfg.person_names() else None
            existing = self.peers.match(fields)
            if existing is not None and not self._peer_for(dev, existing.id):
                raise Err("forbidden", "that computer is registered by somebody else")
            old_pem = self._peer_pem(existing)
            peer, replaced = self.peers.put(
                fields, fleetmod.clean_name(info.get("name"), fields["name"]), owner, self.cfg.port)
        except link_peer.LinkPeerError as exc:
            self._background(fleetmod.give_back(fields))
            raise Err(exc.code, str(exc))
        except (Err, OSError):
            self._background(fleetmod.give_back(fields))
            raise
        log.warning("peer %s (%s) registered at %s by device %s (%s)",
                    peer.name, peer.id, peer.addr, dev.name, dev.id)
        # It just answered: a wait left over from before is no longer owed.
        self.peer_backoff.answered(peer.id)
        await self.link_peers.sync()
        if replaced is not None:
            self._background(fleetmod.retire(replaced, old_pem, self.peers))
        await self._fleet_changed()
        return peer.public()

    @staticmethod
    def _own_pin() -> str:
        """This computer's own door, if it has ever had one."""
        from . import link
        try:
            return link.Identity.load().fp if (link.link_dir() / "identity.pem").exists() else ""
        except (OSError, ValueError):
            return ""

    @staticmethod
    def _peer_pem(peer) -> bytes | None:
        """What a linked peer is shown, read before it is replaced or forgotten."""
        fp = (peer.link or {}).get("fp") if peer is not None else None
        try:
            return link_peer.pem_path(fp).read_bytes() if fp else None
        except OSError:
            return None

    async def h_fleet_remove(self, dev: Device, d: dict) -> dict:
        """Forget a computer, and tell it to forget this daemon's credential."""
        if _is_demo(self):
            raise Err("forbidden", "computers cannot be unpaired in demo mode")
        peer = self._peer_for(dev, str(d.get("id") or ""))
        if peer is None:
            raise Err("no_peer", "no such computer")
        pem = self._peer_pem(peer)
        self.peers.remove(peer.id)
        await self.link_peers.sync()
        log.warning("peer %s (%s) removed by device %s (%s)", peer.name, peer.id, dev.name, dev.id)
        self._background(fleetmod.retire(peer, pem, self.peers))
        await self._fleet_changed()
        return {"id": peer.id}

    def _background(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._alerts.add(task)
        task.add_done_callback(self._alerts.discard)

    async def _fleet_changed(self) -> None:
        # Nothing about the peers rides along: each device asks `fleet.list`
        # and is answered with what its own person may see.
        await self.broadcast({"seq": None, "chat_id": None, "event": "fleet.changed",
                              "data": {}, "ts": time.time()})

    async def peer_ws(self, ws: WebSocket, peer_id: str) -> None:
        """A browser's socket to a registered peer, relayed.

        The browser's own token is checked as `/ws` checks it — the same doors,
        lock and sign-in. A refused token is a 4401, because it is the
        browser's to fix. A peer that is unknown, not this person's, asleep or
        refusing the credential is none of those: the handshake is declined
        before it is accepted, so the browser sees a computer that is not
        there and keeps trying, and its token for this computer is untouched.
        """
        dev, why = self._auth(ws)
        if why == FORGED:
            await ws.close(code=1008)
            return
        if dev is None:
            await ws.accept()
            await ws.close(code=4401, reason=why)
            return
        peer = self._peer_for(dev, peer_id)
        if peer is None:
            await ws.close(code=1008)
            return
        # A one-shot socket is passed on as one, and is neither taken from nor
        # left to the spares: the peer writes it down as what it is.
        once = ws.query_params.get("once") == "1"
        spare = fleetmod.Spares.key(peer, dev.id)
        held = None if once else self.peer_spares.take(spare)
        if held is not None:
            up, first = held
        else:
            if self.peer_backoff.wait(peer.id) > 0:
                # Not answering, and not due to be dialled again yet.
                await ws.close(code=1013)
                return
            try:
                if peer.link and not self.link_peers.listening(peer):
                    raise fleetmod.PeerError("peer_unreachable", "its local port is not open")
                up, first = await fleetmod.dial(peer.host, peer.port, peer.token, once=once)
            except fleetmod.PeerError as exc:
                if self.peer_backoff.failed(peer.id, exc.code):
                    log.info("peer %s (%s) not reached for device %s: %s; dialled again after %.0fs, "
                             "then less often, up to every %.0fs, until it answers",
                             peer.name, peer.id, dev.name, exc.code, self.peer_backoff.delay(peer.id),
                             self.peer_backoff.CAP_S)
                await ws.close(code=1013)
                return
            missed = self.peer_backoff.answered(peer.id)
            if missed:
                log.info("peer %s (%s) answers again, after %d dial(s) it did not", peer.name, peer.id, missed)
        try:
            await ws.accept()
        except Exception:
            # The browser gave up while the peer was being dialled (the panel
            # waits five seconds for a handshake): the socket is kept for its
            # next try rather than dropped and dialled again.
            if once:
                await fleetmod._close(up)
            else:
                self.peer_spares.put(spare, up, first)
            return
        self.peer_socks[ws] = dev
        via = tunnel_via(ws.headers.get("cf-connecting-ip"), ws.client.host if ws.client else None)
        email = ACCESS_EMAIL.get() if via else None
        peer_conns = self.__dict__.setdefault("peer_conns", {})
        peer_conns[ws] = (via, email)
        dev.last_seen = time.time()
        log.info("device %s (%s) connected to peer %s (%s)", dev.name, dev.id, peer.name, peer.id)
        lock = asyncio.Lock()

        async def say(text: str) -> None:
            async with lock:
                await ws.send_text(text)

        # A browser that leaves while the peer is still there leaves the
        # peer's socket for its next one (fleet.Spares), unless an answer is
        # still on its way (the next browser would be handed it under an id
        # of its own), something on the peer is tied to the socket, or the
        # browser was revoked.
        revoked = bound = False
        asked: set[str] = set()

        async def down() -> None:
            await say(first if isinstance(first, str) else first.decode())
            async for msg in up:
                text = msg if isinstance(msg, str) else msg.decode()
                if asked:
                    asked.discard(fleetmod.answer_id(text))
                await say(text)

        async def upward() -> None:
            nonlocal revoked, bound
            while True:
                raw = await ws.receive_text()
                if not self._still_paired(dev.id):
                    revoked = True
                    await self._shut_revoked(ws, dev)
                    return
                if not _door_admitted(self, dev, via, email):
                    revoked = True
                    await self._shut_tunnel(ws, dev)
                    return
                fwd, answer = fleetmod.filter_request(raw)
                if answer is not None:
                    await say(json.dumps(answer))
                if fwd is not None:
                    rid = fleetmod.request_id(fwd)
                    if rid is not None:
                        asked.add(rid)
                    bound = bound or fleetmod.binds(fwd)
                    await up.send(fwd)

        tasks = [asyncio.create_task(down()), asyncio.create_task(upward())]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            # Gathered whole, so the side that ended — a browser that closed,
            # a peer that went — is retrieved rather than logged as unhandled.
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.peer_socks.pop(ws, None)
            peer_conns.pop(ws, None)
            # Revoked while idle: `close_revoked` closed the browser's socket
            # without a request of its own to notice it by.
            revoked = revoked or not _door_admitted(self, dev, via, email)
            if not (revoked or once or bound or asked):
                # Kept only while the peer still holds it open (Spares.put).
                self.peer_spares.put(spare, up, first)
            else:
                await fleetmod._close(up)
            try:
                # The peer went away, never this browser's token: not 4401.
                await ws.close(code=4502, reason="peer_gone")
            except Exception:
                pass
            dev.last_seen = time.time()
            log.info("device %s (%s) left peer %s (%s)", dev.name, dev.id, peer.name, peer.id)

    async def peer_talk(self, ws: WebSocket, peer_id: str) -> None:
        """A browser's `/talk` to a registered peer, relayed: its sound up, the
        peer's words and voice back. A dictation or a call, whichever its
        `hello` asks for (docs/PROTOCOL.md, "The call").

        Let in and turned away as `peer_ws` is, by the same rule: the browser's
        device must be allowed that peer (`_peer_for`). That rule already lets
        the same browser send messages to the peer's chats and answer their
        approvals over `/peer/<id>/ws`, so a call, which can do no more than
        that and asks for a yes before it does the rest, adds nothing the
        relay did not give. The peer holds the call, under this computer's
        credential, with its own rules for what a voice may do.
        """
        dev, why = self._auth(ws)
        if why == FORGED:
            await ws.close(code=1008)
            return
        if dev is None:
            await ws.accept()
            await ws.close(code=4401, reason=why)
            return
        peer = self._peer_for(dev, peer_id)
        if peer is None:
            await ws.close(code=1008)
            return
        if self.peer_backoff.wait(peer.id) > 0 or (peer.link and not self.link_peers.listening(peer)):
            await ws.close(code=1013)
            return
        try:
            up = await fleetmod.dial_talk(peer)
        except fleetmod.PeerError:
            await ws.close(code=1013)
            return

        async def down() -> None:
            async for msg in up:
                await (ws.send_text(msg) if isinstance(msg, str) else ws.send_bytes(msg))

        async def upward() -> None:
            hello = await asyncio.wait_for(ws.receive_text(), 10)
            asked = json.loads(hello)
            # The first frame is a `hello`, as `/talk` itself insists; what it
            # opens, a dictation or a call, is the peer's to hold.
            if not isinstance(asked, dict) or asked.get("t") != "hello":
                return
            await up.send(hello)
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if not _door_admitted(self, dev, via, email):
                    return
                await up.send(msg["bytes"] if msg.get("bytes") is not None else msg.get("text") or "")

        tasks: list[asyncio.Task] = []
        via = tunnel_via(ws.headers.get("cf-connecting-ip"), ws.client.host if ws.client else None)
        email = ACCESS_EMAIL.get() if via else None
        peer_conns = self.__dict__.setdefault("peer_conns", {})
        try:
            await ws.accept()
            # Where `close_revoked` finds it, beside the browser's other sockets.
            self.peer_socks[ws] = dev
            peer_conns[ws] = (via, email)
            tasks = [asyncio.create_task(down()), asyncio.create_task(upward())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.peer_socks.pop(ws, None)
            peer_conns.pop(ws, None)
            await fleetmod._close(up)
            try:
                # The peer's end or the browser's, never this browser's token:
                # not 4401. A peer that did not close it in so many words is a
                # line that broke, which a dictation dials again.
                over = getattr(up, "close_code", None) == 1000
                await ws.close(code=1000 if over else 1011)
            except Exception:
                pass

    async def peer_http(self, request: Request, peer_id: str, rest: str) -> Response:
        """Files, dictation, Office and a board pass on a peer, relayed.

        The browser's token is checked here; the peer gets this daemon's
        credential in a header instead, and never sees the browser's. The
        peer refusing it is answered 502, not 401: a 401 tells the panel its
        own token is no good, and that token is fine.
        """
        # These are the gateway's public build assets, identical for every
        # peer. Module/font requests do not inherit the frame's token query.
        if rest.startswith("office/") and rest[7:] in self.PEER_OFFICE_ASSETS:
            return FileResponse(Path(__file__).parent / "office_page" / (rest[7:] or "index.html"),
                                headers={"Cache-Control": "no-cache"})
        if rest == "office-steps.js":
            path = Path(__file__).parent / "webui" / "office-steps.js"
            if not path.is_file():
                raise HTTPException(404, "panel build unavailable")
            return FileResponse(path, headers={"Cache-Control": "no-cache"})
        if rest not in self.PEER_HTTP:
            raise HTTPException(status_code=404, detail="not found")
        dev = self._device(request.headers.get("authorization", ""),
                           request.headers.get("cf-connecting-ip"),
                           request.query_params.get("token", ""))
        peer = self._peer_for(dev, peer_id)
        if peer is None:
            raise HTTPException(status_code=404, detail="no such computer")
        import httpx
        params = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
        if peer.link and not self.link_peers.listening(peer):
            raise HTTPException(502, "that computer did not answer")
        headers = fleetmod.auth_headers(peer.token)
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        # A browser plays a video by asking for pieces of it — the first few
        # kilobytes for its size and shape, then wherever the viewer seeks —
        # and Safari will not play one at all unless the pieces come back 206.
        # So the Range is passed on, and the answer is streamed back as it
        # arrives: buffering it here made every one of those asks fetch the
        # whole file from the peer first (a 40 MB render, five asks to open it).
        for h in ("range", "if-range"):
            if request.headers.get(h):
                headers[h.title()] = request.headers[h]
        # Multipart overhead is bounded too; the peer enforces the file cap.
        cap = UPLOAD_MAX + UPLOAD_OVERHEAD if rest == "upload" else self.MAX_DICTATION_BYTES
        body = _body_chunks(request, cap)
        # A linked peer's port is on this machine, and so is never a proxy's to dial.
        client = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=fleetmod.CONNECT_TIMEOUT_S),
                                   trust_env=not peer.link)
        try:
            r = await client.send(client.build_request(
                request.method, f"{fleetmod.http_base(peer)}/{rest}",
                params=params, content=body, headers=headers), stream=True)
        except BaseException as exc:
            await client.aclose()
            if isinstance(exc, httpx.HTTPError):
                raise HTTPException(status_code=504, detail="that computer did not answer") from exc
            raise

        if rest == "plane/pass":
            try:
                await r.aread()
                if r.status_code != 200:
                    return Response(status_code=502)
                remote = r.json()
                # Legacy peers issue direct tickets but have no forwarding
                # mount. Keep the external-link fallback until they opt in.
                if remote.get("forward") is not True:
                    return JSONResponse({"base": "", "upstream": remote.get("upstream", ""),
                                         "forward": False}, headers={"Cache-Control": "no-store"})
                import secrets as _secrets
                from .peer_plane import ticket, ticket_cookie
                cf_ip = request.headers.get("cf-connecting-ip")
                base = self._plane_base(request, cf_ip)
                nonce = _secrets.token_hex(16)
                email = ACCESS_EMAIL.get() if cf_ip else None
                out = JSONResponse({
                    "base": base,
                    "upstream": remote.get("upstream", ""),
                    "forward": True,
                    "ticket": ticket(self, peer.id, dev.id, email=email, nonce=nonce),
                    "ticket_param": "divan_peer_pass",
                }, headers={"Cache-Control": "no-store"})
                dom = (plane_gw.shared_domain(request.url.hostname or "", urlsplit(base).hostname or "")
                       if cf_ip and base else "")
                out.set_cookie(ticket_cookie(peer.id), nonce, max_age=plane_gw.TICKET_TTL_S,
                               path="/", domain=dom or None, httponly=True, samesite="lax",
                               secure=bool(cf_ip) or request.url.scheme == "https")
                return out
            finally:
                await r.aclose()
                await client.aclose()

        async def close() -> None:
            await r.aclose()
            await client.aclose()

        status = 502 if r.status_code in (401, 403) else r.status_code
        keep = {k: v for k, v in r.headers.items()
                if k.lower() in self.PEER_HTTP_HEADERS or k.lower().startswith("x-screen-")}
        if rest == "files":
            # The peer's file is shown on this page's origin, so it is held to
            # this daemon's rule, not to whatever headers the peer sent.
            inline, inert = served_inert(r.headers.get("content-type"))
            if not inline and not r.headers.get("content-disposition", "").lower().startswith("attachment"):
                keep = {k: v for k, v in keep.items() if k.lower() != "content-disposition"}
                keep["Content-Disposition"] = "attachment"
            keep.update(inert)
        else:
            keep = {k: v for k, v in keep.items()
                    if k.lower() not in ("content-type", "content-disposition",
                                         "content-security-policy", "x-content-type-options")}
            upstream_ct = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            if 200 <= status < 300:
                keep["Content-Type"] = self.PEER_ROUTE_TYPES.get(rest, "application/json")
            elif upstream_ct == "application/json":
                keep["Content-Type"] = "application/json"
            else:
                keep["Content-Type"] = "text/plain; charset=utf-8"
            keep["X-Content-Type-Options"] = "nosniff"
            keep["Content-Security-Policy"] = FILES_CSP

        via = tunnel_via(request.headers.get("cf-connecting-ip"),
                         request.client.host if request.client else None)
        email = ACCESS_EMAIL.get() if via else None
        revoked_ev = asyncio.Event()
        stream_entry = (dev.id, via, email, revoked_ev)
        peer_streams = self.__dict__.setdefault("peer_streams", set())
        peer_streams.add(stream_entry)

        async def relay_body():
            it = r.aiter_raw().__aiter__()
            next_chunk: asyncio.Task | None = None
            check_s = getattr(self, "REVOKE_CHECK_S", 1.0)
            try:
                while _door_admitted(self, dev, via, email) and not revoked_ev.is_set():
                    if next_chunk is None:
                        next_chunk = asyncio.create_task(it.__anext__())
                    stop_wait = asyncio.create_task(revoked_ev.wait())
                    done, _ = await asyncio.wait(
                        (next_chunk, stop_wait),
                        return_when=asyncio.FIRST_COMPLETED,
                        timeout=check_s,
                    )
                    if not stop_wait.done():
                        stop_wait.cancel()
                        await asyncio.gather(stop_wait, return_exceptions=True)
                    if next_chunk in done:
                        task, next_chunk = next_chunk, None
                        try:
                            chunk = task.result()
                        except StopAsyncIteration:
                            break
                        if not _door_admitted(self, dev, via, email) or revoked_ev.is_set():
                            break
                        yield chunk
            finally:
                if next_chunk is not None:
                    if not next_chunk.done():
                        next_chunk.cancel()
                    await asyncio.gather(next_chunk, return_exceptions=True)
                peer_streams.discard(stream_entry)
                await close()

        return StreamingResponse(relay_body(), status_code=status, headers=keep)

    def lan_proof(self, request: Request, device: str = "", nonce: str = "") -> JSONResponse:
        """Prove to a phone on the local network that this is its computer,
        before it sends its token here.

        A home network's addresses are everybody's: 192.168.178.x is every
        Fritz!Box, and a phone that dialled its home address on a friend's Wi-Fi
        would hand its token to whatever answers there. So the phone asks first,
        with a nonce of its own, and only this daemon can answer: the proof is
        sha256(token_hash + ":" + nonce), and the token's hash lives only here
        and, worked out from the token, on the phone. It gives a stranger nothing
        to sign in with — the hash is not the token, and the proof is not the
        hash. Never through the tunnel: that door has its own sign-in.
        """
        try:
            via = tunnel_via(request.headers.get("cf-connecting-ip"),
                             request.client.host if request.client else None)
        except ForgedTunnel:
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        if via is not None:
            return JSONResponse({"error": "not_here"}, status_code=404)
        dev = self.cfg.devices.get(device)
        if dev is None or dev.tunnel or not re.fullmatch(r"[0-9a-f]{16,64}", nonce or ""):
            return JSONResponse({"error": "unknown"}, status_code=404)
        proof = hashlib.sha256(f"{dev.token_hash}:{nonce}".encode()).hexdigest()
        return JSONResponse({"proof": proof})

    async def tunnel_pair(self, request: Request) -> JSONResponse:
        """Pair the panel of somebody Cloudflare Access signed in, by itself.

        The panel behind the tunnel needs a device token as well as the Access
        sign-in, and the `web --at` link that carried one loses it across the
        Access login. So a tunnelled request whose Access token `TunnelGate`
        verified for a mail on `tunnel_access_emails` — the case where the mail
        alone lets a person in — is given a tunnel device for that mail and
        this hostname (`Config.access_device`), the same kind `web --at` makes.

        Nothing else is: off the tunnel, without Access, without a mail list,
        or a mail not on it is a 404, as if the route were not here. The token
        and the lock check every connection made with it as before.
        """
        try:
            via = tunnel_via(request.headers.get("cf-connecting-ip"),
                             request.client.host if request.client else None)
        except ForgedTunnel:
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        email = ACCESS_EMAIL.get()
        want = self.cfg.tunnel_access()
        signs_in = (want is not None and bool(want[1]) and all(t and a for t, a in want[0])
                    and bool(email) and email in want[1])
        if via is None or not signs_in:
            return JSONResponse({"error": "not_here"}, status_code=404)
        host = (request.headers.get("host") or "").split(":")[0].strip().lower()
        # Only the page this hostname served may ask: another site posting here
        # with the person's Access cookie gets nothing it could read anyway,
        # but is not let make a device either.
        if (not re.fullmatch(r"[a-z0-9.-]{1,253}", host)
                or request.headers.get("origin") != f"https://{host}"):
            return JSONResponse({"error": "wrong_origin"}, status_code=403)

        def token_of(device_id: str) -> str:
            mac = hmac.new(self.pair_key, f"tunnel-pair:{device_id}".encode(), hashlib.sha256)
            return base64.urlsafe_b64encode(mac.digest()).decode().rstrip("=")

        async with self._pairing:
            known = {d.id for d in self.cfg.devices.values() if d.access_for == f"{email} {host}"}
            dev, token = self.cfg.access_device(email, host, token_of)
        if dev.id not in known:
            log.warning("tunnel device %s (%s) paired for %s, signed in by Access at %s",
                        dev.name, dev.id, email, host)
        return JSONResponse({"t": token, "d": dev.id}, headers={"Cache-Control": "no-store"})

    # ── websocket ──────────────────────────────────────────────────────────
    async def ws_endpoint(self, ws: WebSocket) -> None:
        dev, why = self._auth(ws)
        if why == FORGED:
            await ws.close(code=1008)
            return
        # Accept first so the client receives a real close frame (4401) instead of HTTP 403.
        # The reason says which refusal it was — see `_admit`.
        await ws.accept()
        if dev is None:
            await ws.close(code=4401, reason=why)
            return
        self.clients[ws] = dev
        via = tunnel_via(ws.headers.get("cf-connecting-ip"),
                         ws.client.host if ws.client else None)
        email = ACCESS_EMAIL.get() if via else None
        conn = self.conns[ws] = Conn(via, ws.client.host if ws.client else "?",
                                     parts=ws.query_params.get("parts") == "1", email=email)
        self.outbox[ws] = Outbox()
        self.writers[ws] = asyncio.create_task(self._writer(ws, self.outbox[ws]))
        # Written to disk here and when the socket closes, which is what lets
        # `devices` answer "when was this last used" from another process and
        # after a restart. The heartbeat in between only moves the one in memory.
        dev.last_seen = time.time()
        self.cfg.record()
        # A socket the phone opens for one request and closes when the answer
        # lands (`callOnce` in app/src/ws.ts: reading a computer it is not
        # connected to, every minute while a Divan screen is up). It lives a
        # fifth of a second and is not the phone's connection, so it is not
        # written down as one: a burst of "device disconnected" lines from these
        # read as the phone losing the Mac when the phone was fine.
        once = ws.query_params.get("once") == "1"
        (log.debug if once else log.info)(
            "%s connected: %s (%s) transport=%s peer=%s%s", "one-shot socket" if once else "device",
            dev.name, dev.id, conn.transport, conn.peer, f", signed in as {email}" if email else "")
        await self.send_to(ws, {"type": "event", "event": "host.status", "chat_id": None,
                                "seq": None, "data": await self.host_info_async(), "ts": time.time()})
        code, reason = None, ""
        pending: set[asyncio.Task] = set()
        sends: set[asyncio.Task] = set()

        def sent(task):
            sends.discard(task)
            owned = self._send_dispatches.get(dev.id)
            if owned is not None:
                owned.discard(task)
                if not owned:
                    self._send_dispatches.pop(dev.id, None)

        try:
            while True:
                raw = await ws.receive_text()
                try:
                    # Half of a surrogate pair (`"\\ud83d"`) is no text anything
                    # here can store or send: it is U+FFFD from here on.
                    req = utf8.loads(raw)
                except json.JSONDecodeError:
                    continue
                # Valid JSON is not yet a request: a list, a number or a `type`
                # that is not a string used to raise inside the task, outside its
                # try, and the phone got no answer while the log got "Task
                # exception was never retrieved".
                if not isinstance(req, dict) or not isinstance(req.get("type"), str):
                    rid = req.get("id") if isinstance(req, dict) else None
                    await self.send_to(ws, {"id": rid, "type": "error", "data": {
                        "message": "a request is an object with a string type", "code": "bad_request"}})
                    continue
                # Revoked or taken off the tunnel lists since the socket opened: not one more request.
                if not self._still_paired(dev.id):
                    await self._shut_revoked(ws, dev)
                    break
                if not _door_admitted(self, dev, conn.via, conn.email):
                    await self._shut_tunnel(ws, dev)
                    break
                # Held until done: the loop keeps only a weak reference to a
                # task, so one nobody holds can be collected mid-flight.
                if ((len(pending) >= REQUESTS_MAX and req["type"] not in URGENT_TYPES)
                        or (req["type"] == "chat.send"
                            and len(self._send_dispatches.get(dev.id, ())) >= REQUESTS_MAX)):
                    await self.send_to(ws, {"id": req.get("id"), "type": "error", "data": {
                        "code": "busy", "message": "too many requests in progress; try again"}})
                    continue
                task = asyncio.create_task(self._dispatch(ws, dev, req))
                pending.add(task)
                task.add_done_callback(pending.discard)
                self._dispatches.add(task)
                task.add_done_callback(self._dispatches.discard)
                if req["type"] == "chat.send":
                    sends.add(task)
                    self._send_dispatches.setdefault(dev.id, set()).add(task)
                    task.add_done_callback(sent)
                if req["type"] in URGENT_TYPES:
                    # Keep heartbeats tracked, with at most one beyond the
                    # normal request limit while this receive loop waits.
                    await task
        except WebSocketDisconnect as exc:
            code, reason = exc.code, exc.reason or ""
        except Exception as exc:
            log.warning("ws loop error: %s", exc)
            code, reason = "error", str(exc)
        finally:
            # A socket owns reads, but the daemon owns an accepted send. Losing
            # its ack must not cancel preparation or steering halfway through.
            # These tasks stay in _dispatches: shutdown can still cancel them
            # before detaching sessions, without waiting on this socket.
            cancelled = pending - sends
            for task in cancelled:
                task.cancel()
            await asyncio.gather(*cancelled, return_exceptions=True)
            self._drop(ws)
            self.conns.pop(ws, None)
            dev.last_seen = time.time()
            self.cfg.record()
            if once:
                log.debug("one-shot socket closed: %s (%s) %s", dev.name, dev.id, conn.describe(code, reason))
            else:
                log.info("device disconnected: %s (%s) %s", dev.name, dev.id, conn.describe(code, reason))

    async def _dispatch(self, ws: WebSocket, dev: Device, req: dict) -> None:
        rid = req.get("id")
        typ = req.get("type", "")
        data = req.get("data") or {}
        norm = typ.replace(".", "_")
        handler = getattr(self, "h_" + norm, None)
        try:
            if _is_demo(self) and (refused := _demo_refusal(norm, data)):
                raise Err(*refused)
            # The company board of a shared Mac lives on the admin's daemon.
            board_home = self._board_home() if typ.startswith("board.") else ""
            if board_home:
                if _is_demo(self) and norm == "board_item_move":
                    raise Err("forbidden", "the ticket queue is not available in demo mode")
                result = await boarddoor.forward(board_home, typ, data)
            elif handler is None:
                raise ValueError(f"unknown type: {typ}")
            elif "ws" in inspect.signature(handler).parameters:
                result = await handler(dev, data, ws)
            else:
                result = await handler(dev, data)
            out = {"id": rid, "type": "ok", "data": result}
        except Exception as exc:
            log.warning("%s failed: %s", typ, exc)
            out = {"id": rid, "type": "error",
                   "data": {"message": str(exc), "code": getattr(exc, "code", None)}}
        # `secret.copy` and `vault.reveal` answer with a value: that is what they are for.
        await self.send_to(ws, out, urgent=typ in URGENT_TYPES, label=f"{typ} {out['type']}",
                           scrub=typ not in UNSCRUBBED_TYPES)

    # ── handlers ───────────────────────────────────────────────────────────
    async def h_secret_put(self, dev: Device, d: dict) -> dict:
        """Keep a secret typed into the masked composer box directly in the
        login keychain and return only its placeholder. Never logged, never an
        event; registered in `secret_values` at once so anything that later
        prints it is blanked."""
        if _is_demo(self):
            raise Err("forbidden", "secrets cannot be stored in demo mode")
        value = d.get("value")
        if not isinstance(value, str) or not value:
            raise Err("empty_secret", "secret value is empty")
        kind = str(d.get("kind") or "password")
        if kind not in ("password", "secret"):
            kind = "password"
        service = secrets.service_for(kind, value)
        kc = getattr(self, "secret_keychain", None) or secrets.default_keychain()
        try:
            await asyncio.to_thread(kc.store, service, value)
        except secrets.KeychainError as exc:
            raise Err("keychain_refused", str(exc)) from None
        secret_values.watch(service)
        secret_values.set_value(service, value)
        log.info("secret %s stored from %s", service, dev.name)
        return {"service": service, "placeholder": secrets.placeholder(kind, service, True, value)}

    async def h_secret_copy(self, dev: Device, d: dict) -> dict:
        """The value of a key an agent shared in this chat (`secret_share.py`),
        for the phone's clipboard. Answered on this socket only: never logged,
        never an event, and refused an hour after the agent shared it."""
        if _is_demo(self):
            raise Err("forbidden", "secrets are not available in demo mode")
        chat_id = str(d.get("chat_id") or "")
        service = str(d.get("service") or "")
        shared = (self.db.last_said(chat_id, *secret_share.needles(service))
                  if chat_id and secret_share.valid_service(service) else None)
        secret_share.check(service, shared)
        value = await asyncio.to_thread(secret_share.read, service)
        if value is None:
            raise secret_share.ShareError("that key is no longer in the keychain", "secret_gone")
        log.info("chat %s: shared key %s copied on %s", chat_id, service, dev.name)
        return {"value": value, "expires": shared + secret_share.TTL_S}

    async def h_vault_list(self, dev: Device, d: dict) -> dict:
        """The person's login items and the collections they may share into,
        without a single password (`vault.py`)."""
        self.vault_lock.check(dev, d.get("unlock"))
        return await self.vault.listing()

    async def h_vault_code(self, dev: Device, d: dict) -> dict:
        """Mail the person the code that opens their passwords in a browser
        (`vault_lock.py`), in the language that browser's panel is in."""
        lang = d["lang"] if d.get("lang") in DEVICE_LANGS else dev.lang
        words = push_words(vault_lock.MAIL_TEXT, "vault_code", lang)
        answer = await asyncio.shield(self.vault_lock.send(words))
        log.info("a vault code was asked for on %s", dev.name)
        return answer

    async def h_vault_unlock(self, dev: Device, d: dict) -> dict:
        answer = self.vault_lock.unlock(d.get("code"))
        log.info("the vault was unlocked on %s", dev.name)
        return answer

    async def h_vault_reveal(self, dev: Device, d: dict) -> dict:
        """One item's password and notes, answered on this socket only: never
        logged, never an event."""
        self.vault_lock.check(dev, d.get("unlock"))
        item_id = str(d.get("id") or "")
        answer = await self.vault.reveal(item_id)
        # The password is masked from now on wherever else it turns up: an
        # agent that printed `divan vault get` in a tool result, a message that
        # quotes it. One former password per item stays masked beside it. Not
        # the notes: a short note is an ordinary phrase, blanked everywhere.
        before, now = self._vault_shown.get(item_id), answer["password"]
        if before and before != now:
            secret_values.set_value(f"vault:{item_id}:former", before)
        if now:
            self._vault_shown[item_id] = now
            secret_values.set_value(f"vault:{item_id}", now)
        log.info("vault item %s opened on %s", item_id, dev.name)
        return answer

    async def h_vault_save(self, dev: Device, d: dict) -> dict:
        """Add an item (into a collection, to share it), or change one. A
        socket that drops mid-save does not cut the write short."""
        self.vault_lock.check(dev, d.get("unlock"))
        answer = await asyncio.shield(self.vault.save(d))
        log.info("vault item %s %s on %s", answer["id"], "changed" if d.get("id") else "added", dev.name)
        return answer

    async def h_vault_delete(self, dev: Device, d: dict) -> dict:
        self.vault_lock.check(dev, d.get("unlock"))
        item_id = str(d.get("id") or "")
        await asyncio.shield(self.vault.delete(item_id))
        log.info("vault item %s moved to the trash on %s", item_id, dev.name)
        return {}

    #: Notes a client may write into the daemon's log in a minute, per device.
    NOTES_PER_MIN = 20

    async def h_client_note(self, dev: Device, d: dict) -> dict:
        """Something a client saw that only it could see, written into this
        log: a tap its button never answered, say (app/src/press.ts). The phone
        has no log anybody can read afterwards; this one is read every time
        something is reported. A short kind and a small JSON of numbers and
        flags — capped, rate-limited, never an event to other clients, and
        nothing here is acted on."""
        now = time.monotonic()
        recent = [t for t in self._notes.get(dev.id, []) if now - t < 60]
        if len(recent) >= self.NOTES_PER_MIN:
            self._notes[dev.id] = recent
            return {"logged": False}
        self._notes[dev.id] = recent + [now]
        kind = re.sub(r"[^a-z0-9._-]", "", str(d.get("kind") or "").lower())[:40] or "note"
        try:
            text = json.dumps(d.get("data"), ensure_ascii=True, default=str, separators=(",", ":"))
        except (TypeError, ValueError):
            text = "null"
        log.info("client note from %s (%s): %s %s", dev.name, dev.id, kind, text[:600])
        return {"logged": True}

    async def h_ping(self, dev: Device, d: dict, ws: WebSocket) -> dict:
        """The phone's heartbeat. A protocol-level ping only proves the socket is
        open somewhere in the OS; this proves the app is on the other end and the
        event loop is still serving it, which is what the phone needs to know
        before it decides a quiet connection is a dead one."""
        dev.last_seen = time.time()
        c = self.conns.get(ws)
        if c is not None:
            c.last_ping = time.monotonic()
        return {"ts": time.time()}

    def install_starters(self) -> None:
        """Hermes on this computer's own account, the first time the daemon
        runs here (`agents.install_starters`). It is forty-odd files from
        GitHub, so it runs on a thread of its own that nothing waits for: on
        the loop's executor a slow network would hold a restart until the last
        fetch gave up."""
        if self.cfg.demo:
            return

        def work() -> None:
            try:
                got = agents.install_starters()
            except Exception:
                log.warning("starter agents failed", exc_info=True)
                return
            if got:
                log.warning("starter agent(s) installed: %s", ", ".join(got))

        import threading
        threading.Thread(target=work, name="starter-agents", daemon=True).start()

    async def learn_transcription(self) -> bool:
        """Find out, off the loop, whether transcription is installed. Started
        at startup; `hello` and `host.info` wait on it, which costs a thread and
        not the loop, so what they report is the real answer."""
        known = transcribe_known()
        if known is not None:
            return known
        if self._learning is None or self._learning.get_loop() is not asyncio.get_running_loop():
            self._learning = asyncio.ensure_future(asyncio.to_thread(transcribe_available))
        return await self._learning

    async def h_hello(self, dev: Device, d: dict, ws: WebSocket | None = None) -> dict:
        # Why the phone dialled again, in its own words: the other half of the
        # line written when the last socket closed (see Conn).
        again = d.get("reconnect")
        if isinstance(again, dict) and again.get("reason"):
            # `offline` runs from when the phone noticed; `silent` from the last
            # thing the old socket delivered. After a background they differ by
            # however long iOS kept the app asleep (see ws.ts takeReconnect).
            silent = again.get("silent_s")
            # How the phone got back: which door (`lan` or `tailnet`), how many
            # dials it took, and how the ones that failed failed — `timeout` is
            # a dial that never reached anything, `error` one that was refused
            # or had no route, `proof` a LAN address that was not this computer.
            dials = again.get("dials")
            fails = again.get("fails")
            extra = (f" silent={silent}s" if silent is not None else "") \
                + (f" via={str(again.get('via'))[:10]}" if again.get("via") else "") \
                + (f" dials={int(dials)}" if isinstance(dials, (int, float)) else "") \
                + (f" fails={','.join(str(f)[:12] for f in fails[:12])}" if isinstance(fails, list) and fails else "")
            log.info("device reconnected: %s (%s) reason=%s code=%s offline=%ss%s",
                     dev.name, dev.id, str(again["reason"])[:40], again.get("code"),
                     again.get("offline_s"), extra)
        if d.get("push_token"):
            dev.push_token = d["push_token"]
        # Sent as an empty string when iOS invalidates it, which must clear the
        # stored one: ringing a dead token is a call that never arrives.
        if "voip_token" in d:
            dev.voip_token = d["voip_token"] or None
        name = d.get("device_name")
        if name:
            dev.name = name
        # Only the phone app names itself "iPhone" or carries push / VoIP /
        # reconnect metadata; helper scripts also pass `device_name` (such as
        # "cli" or a peer tool reusing a gateway credential) and must never
        # mark a shared device as a phone. The web panel sends no `device_name`.
        is_phone = (bool(d.get("push_token")) or bool(d.get("voip_token"))
                    or isinstance(d.get("reconnect"), dict) or name == "iPhone")
        surface = "phone" if is_phone else ("web" if not name else "")
        if is_phone:
            dev.app = True
        elif dev.app and not dev.push_token and not dev.voip_token:
            # Self-heal a browser or peer-gateway device marked `app = True` by
            # an earlier daemon when a helper script greeted with `device_name`.
            dev.app = False
        dev.web = dev.web or surface == "web"
        conn = getattr(self, "conns", {}).get(ws) if ws is not None else None
        if conn is not None:
            conn.surface = surface
        if d.get("lang") in DEVICE_LANGS:
            dev.lang = d["lang"]
        self.cfg.save()
        if ws is not None:
            await self._replay_account_logins(dev, ws)
        await self.learn_transcription()
        return {"host": await self.host_info_async(), "catalog": await self.catalog_async(),
                "device": {"id": dev.id, "name": dev.name, "push_approval": dev.push_approval,
                           "push_done": dev.push_done, "has_push_token": bool(dev.push_token),
                           "can_be_called": bool(dev.voip_token)}}

    async def h_host_info(self, dev: Device, d: dict) -> dict:
        await self.learn_transcription()
        return await self.host_info_async()

    async def h_device_prefs(self, dev: Device, d: dict) -> dict:
        if "push_approval" in d:
            dev.push_approval = bool(d["push_approval"])
        if "push_done" in d:
            dev.push_done = bool(d["push_done"])
        if "push_token" in d:
            dev.push_token = d["push_token"] or None
        if "voip_token" in d:
            dev.voip_token = d["voip_token"] or None
        # The language its notifications are worded in, changed in the app's
        # Settings without waiting for the next `hello`.
        if d.get("lang") in DEVICE_LANGS:
            dev.lang = d["lang"]
        self.cfg.save()
        return {"push_approval": dev.push_approval, "push_done": dev.push_done,
                "has_push_token": bool(dev.push_token), "can_be_called": bool(dev.voip_token)}

    async def h_device_revoke_self(self, dev: Device, d: dict) -> dict:
        self.cfg.revoke(dev.id)
        return {}

    async def h_host_models(self, dev: Device, d: dict) -> dict:
        return await self.catalog_async()

    def new_chat_cwd(self) -> str:
        """The folder a new chat opens in when nothing more specific was
        chosen — the one answer to that question, for every client.

        The phone and the panel used to answer it each their own way (the
        first project in a list, a folder remembered in one browser), and the
        same "New chat" opened in two places. Now both read this from
        `host.info` and send it back; a client that sends no folder gets it
        here. `default_cwd` as set from settings, while it is still a folder a
        chat may open in; else the first root, as before there was a setting.
        """
        chosen = self.cfg.default_cwd
        if chosen and not self.policy.cwd_error(chosen):
            return str(Path(chosen).expanduser().resolve())
        return str(Path(self.cfg.allowed_roots[0]).expanduser().resolve())

    async def h_host_default_cwd(self, dev: Device, d: dict) -> dict:
        """Read, or with `cwd`, set the folder new chats open in. An empty or
        null `cwd` goes back to the first root. Written to config.toml and told
        to every client as `host.status`, so the other side's next new chat
        opens there too. Existing chats are not touched."""
        if "cwd" in d:
            want = str(d.get("cwd") or "").strip()
            if want:
                if err := self.policy.cwd_error(want):
                    raise Err(err, "that folder cannot be opened")
                want = str(Path(want).expanduser().resolve())
            if want != self.cfg.default_cwd:
                self.cfg.default_cwd = want
                self.cfg.save()
                log.info("default folder set to %s by device %s",
                         want or "(first root)", dev.name if dev else "?")
                await self.broadcast({"seq": None, "chat_id": None, "event": "host.status",
                                      "data": await self.host_info_async(), "ts": time.time()})
        return {"cwd": self.new_chat_cwd(), "chosen": bool(self.cfg.default_cwd)}

    async def h_host_rename(self, dev: Device, d: dict) -> dict:
        """Give this computer the name every screen shows for it.

        A hand edit of `host_name` in config.toml does not last: this process
        writes its own copy back on the next `hello`. So the name is changed
        here, in memory and in the file together, and told to every client as
        `host.status`. No restart. The name a peer registered this computer
        under is that peer's own label and is not touched.
        """
        name = " ".join(str(d.get("name") or "").split())
        if not name or len(name) > 60 or not name.isprintable():
            raise Err("bad_name", "a name is 1 to 60 printable characters")
        if name != self.cfg.host_name:
            was, self.cfg.host_name = self.cfg.host_name, name
            self.cfg.save()
            log.info("computer renamed from %s to %s by device %s",
                     was, name, dev.name if dev else "?")
            await self.broadcast({"seq": None, "chat_id": None, "event": "host.status",
                                  "data": await self.host_info_async(), "ts": time.time()})
        return {"name": self.cfg.host_name}

    async def h_host_projects(self, dev: Device, d: dict) -> dict:
        return {"projects": self.policy.list_projects(), "roots": self.cfg.allowed_roots}

    async def h_host_git(self, dev: Device, d: dict) -> dict:
        """Git state for the panel's project grid. Read-only, and only for
        folders the path policy already allows a chat to run in."""
        paths = [str(p) for p in (d.get("paths") or [])][:80]
        if not paths:
            paths = [p["path"] for p in self.policy.list_projects()]
        allowed = [p for p in paths if self.policy.is_allowed_cwd(p)]
        results = await asyncio.gather(
            *(asyncio.to_thread(_git_info, p) for p in allowed),
            return_exceptions=True,
        )
        repos = {p: r for p, r in zip(allowed, results) if isinstance(r, dict)}
        return {"repos": repos}

    async def h_group_list(self, dev: Device, d: dict) -> dict:
        return {"groups": self.db.list_groups()}

    async def _groups_changed(self) -> None:
        await self.broadcast({"seq": None, "chat_id": None, "event": "groups.changed",
                              "data": {"groups": self.db.list_groups()}, "ts": time.time()})

    async def h_group_create(self, dev: Device, d: dict) -> dict:
        g = self.db.create_group(str(d.get("name") or "Group").strip()[:60])
        await self._groups_changed()
        return g

    async def h_group_rename(self, dev: Device, d: dict) -> dict:
        self.db.rename_group(d["group_id"], str(d["name"]).strip()[:60])
        await self._groups_changed()
        return {}

    async def h_group_delete(self, dev: Device, d: dict) -> dict:
        self.db.delete_group(d["group_id"])
        await self._groups_changed()
        await self.broadcast({"seq": None, "chat_id": None, "event": "chats.changed",
                              "data": {"chats": self.db.list_chats(True)}, "ts": time.time()})
        return {}

    def _agent_marks(self, chats: list[dict]) -> dict[str, dict]:
        """Glyph and colour of every agent a listed chat runs as, so a chat row
        can wear its agent's mark instead of the tool's icon."""
        out: dict[str, dict] = {}
        for ch in chats:
            aid = ch.get("agent_id")
            if not aid or aid in out or aid == agents.CREATOR_ID:
                continue
            try:
                home = self._account(ch.get("account_id"), ch.get("provider", "claude")).home
                a = agents.find(aid, home, ch.get("cwd"))
            except Exception:  # noqa: BLE001 - a missing agent just keeps the tool icon
                a = None
            if a:
                out[aid] = {"glyph": a["glyph"], "color": a["color"], "label": a["label"]}
                pic = agents.image(a)
                if pic:
                    out[aid]["image"] = pic
        return out

    def _office_logos(self) -> dict[str, str]:
        """Each product's logo by its name, the sign over its room in the office."""
        return {m["label"]: m["image"]
                for m in projectmarks.marks(self.db.divan.list_projects()).values()}

    def _project_marks(self, chats: list[dict]) -> dict[str, dict]:
        filed = {ch.get("project_id") for ch in chats if ch.get("project_id")}
        return projectmarks.marks([p for p in self.db.divan.list_projects() if p["id"] in filed])

    async def h_chat_list(self, dev: Device, d: dict) -> dict:
        self.cfg.refresh_tunnel()
        # The archive grows by a couple of dozen chats a day and is sent whole
        # on every connect: at 1001 archived chats (29 Nov 2026) the answer was
        # 1.4 MB, the phone stopped reading it part way, the socket was dropped
        # for a slow send and the app never got its list. Only the newest are
        # sent unless a client asks for all of them (`archived_limit: null`).
        limit = d.get("archived_limit", ARCHIVED_IN_LIST)
        chats = self.db.list_chats(bool(d.get("include_archived")),
                                   None if limit is None else int(limit))
        return {"chats": chats,
                "agent_marks": await asyncio.to_thread(self._agent_marks, chats),
                # The picture of every product a listed chat is filed under (`projectmarks`).
                "project_marks": await asyncio.to_thread(self._project_marks, chats),
                "groups": self.db.list_groups(),
                # Who shares this computer, and which of them is asking. A chat
                # with no owner written on it is the first person's.
                "people": {"names": self.cfg.person_names(), "me": self.cfg.person_of(dev.id)}}

    async def h_chat_archived(self, dev: Device, d: dict) -> dict:
        """One page of the archive, newest first: the archive screen asks for
        the next page as it is scrolled, from the oldest `updated_at` it holds."""
        limit = min(max(int(d.get("limit") or 10), 1), 50)
        before = d.get("before")
        rows = self.db.archived_page(None if before is None else float(before), limit + 1)
        chats = rows[:limit]
        return {"chats": chats, "more": len(rows) > limit,
                "agent_marks": await asyncio.to_thread(self._agent_marks, chats),
                "project_marks": await asyncio.to_thread(self._project_marks, chats)}

    def _owner(self, dev: Device | None, asked: object = None) -> str | None:
        """Whose a new chat is: the person named, if there is such a person,
        else whoever's device opened it. A chat no device opened — one started
        from a call — has no owner written on it."""
        self.cfg.refresh_tunnel()
        if asked and str(asked) in self.cfg.person_names():
            return str(asked)
        return self.cfg.person_of(dev.id) if dev else None

    async def h_chat_create(self, dev: Device, d: dict, ws: WebSocket | None = None) -> dict:
        if self.cfg.demo:
            return await self._demo_chat_create(d)
        provider = d.get("provider", "claude")
        if provider not in PROVIDERS:
            raise Err("unknown_provider", "unknown tool")
        cwd = d.get("cwd") or self.new_chat_cwd()
        if err := self.policy.cwd_error(cwd):
            raise Err(err, "that folder cannot be opened")
        cat = await self._catalog_knowing(provider, d.get("model"))
        agent_id = d.get("agent_id") or None
        model = d.get("model") or cat["models"][0]["id"]
        effort = model_effort(cat, model, d.get("effort"), strict=True)
        validate_limits(provider, d)
        # A chat nobody gave a mode opens in the tool's declared default, which
        # is `bypass` for both tools: a chat run from a phone is work handed
        # over, and a turn that stops on its first prompt has been stopped, not
        # delegated. An explicit `perm_mode` still wins: this is the default,
        # not an override. The first listed mode is only for a tool that
        # declares none.
        fallback = cat.get("default_perm_mode") or cat["perm_modes"][0]
        perm = d.get("perm_mode") or fallback
        if perm not in cat["perm_modes"]:
            raise Err("unknown_perm_mode", "unknown permission mode")
        account_id = d.get("account_id")
        self._account(account_id, provider)          # raises if unknown/mismatched
        # A chat opens on a sign-in that works. Whatever the phone remembered —
        # an account since signed out, or the computer's own when nobody signed
        # it in — the best signed-in one takes its place, before the first
        # message can fail with "Failed to authenticate".
        if not self.cfg.demo:
            live = await self._live_account({"provider": provider, "account_id": account_id})
            if live:
                log.info("chat.create: account=%s is not signed in; opening on account=%s",
                         account_id or "default", live)
                account_id = live
        if agent_id and agent_id not in (agents.CREATOR_ID, agent_memory.DIGEST_ID) \
                and not agents.find(agent_id, self._account(account_id, provider).home, cwd):
            raise Err("no_agent", "that agent is not on this computer")
        project_id = self._heading_project(d)
        # Opened by an agent's script, not the person: out of sight with the
        # jobs until it asks him something or he writes in it (30 Dec 2026).
        scripted = _scripted(getattr(self, "conns", {}), ws)
        chat = self.db.create_chat(
            account_id=account_id, agent_id=agent_id, pool_pinned=1 if d.get("pool_pinned") else 0,
            provider=provider, model=model, effort=effort, perm_mode=perm,
            cwd=str(Path(cwd).expanduser().resolve()), group_id=d.get("group_id"),
            title=with_project(d.get("title") or NEW_CHAT_TITLE,
                               self.policy.project_for(cwd)),
            max_turns=d.get("max_turns"), max_budget_usd=d.get("max_budget_usd"),
            owner=self._owner(dev, d.get("owner")),
            # A job's chat that runs out of sight: the lists keep it apart from
            # the person's own archive (26 Nov 2026).
            background=1 if d.get("background") or scripted else 0,
            archived=1 if scripted else 0,
        )
        if project_id:
            chat = self.db.set_project(chat["id"], project_id)
        await self.broadcast({"seq": None, "chat_id": chat["id"], "event": "chat.created",
                              "data": chat, "ts": time.time()})
        return chat

    def _heading_project(self, d: dict) -> str | None:
        """The product a heading's + names for a new chat, checked before the
        chat exists so a bad id leaves nothing behind. The chat is then filed
        there as a person files one, so what its first turn touches cannot move
        it elsewhere."""
        pid = d.get("project_id") or None
        if pid and not self.db.divan.get_project(pid):
            raise Err("no_project", "no such project")
        return pid

    async def _demo_chat_create(self, d: dict) -> dict:
        """A chat on a demo machine: the demo tool, whatever the client named.

        A client that predates demo mode still offers Claude and Codex, and
        asks for one of them. Refusing would leave a reviewer with no way to
        start a chat at all, so the name is taken as "a chat" and the demo
        script is what runs. No account and no agent: neither exists here.
        """
        cwd = d.get("cwd") or self.new_chat_cwd()
        if err := self.policy.cwd_error(cwd):
            raise Err(err, "that folder cannot be opened")
        project_id = self._heading_project(d)
        cat = DemoProvider.catalog()
        models = [m["id"] for m in cat["models"]]
        chat = self.db.create_chat(
            account_id=None, agent_id=None, pool_pinned=0,
            provider=DemoProvider.name,
            model=d.get("model") if d.get("model") in models else models[0],
            effort=None, perm_mode=cat["perm_modes"][0],
            cwd=str(Path(cwd).expanduser().resolve()), group_id=d.get("group_id"),
            title=with_project(d.get("title") or NEW_CHAT_TITLE,
                               self.policy.project_for(cwd)),
            max_turns=None, max_budget_usd=None,
        )
        if project_id:
            chat = self.db.set_project(chat["id"], project_id)
        await self.broadcast({"seq": None, "chat_id": chat["id"], "event": "chat.created",
                              "data": chat, "ts": time.time()})
        return chat

    async def h_chat_get(self, dev: Device, d: dict) -> dict:
        """A chat's timeline, in at most `limit` events at a time.

        Which end of it depends on what is being asked. `since_seq: 0` is a
        client opening a chat, and it is answered from the *back*: a long chat
        answered from the front handed back its first afternoon and nothing
        since, so the phone showed a conversation that had stopped days ago
        while the panel — fed live, never truncated — showed the real one.
        `truncated` says there is older history above what was sent.

        A `since_seq` is a client catching up after a reconnect, and that is
        answered forward, in order, with `more` set while events remain. A
        client that stops at one page leaves a hole in its own timeline, so it
        keeps asking until `more` is false.

        A `before_seq` is a client reading back: it holds the chat from that
        event on and wants the page above it. That is what lets a phone open a
        chat on a small tail — a screenful, quick on a poor link — and fetch
        the rest behind the person's back or when they scroll up to it.
        `truncated` says whether there is still more above this page.
        """
        chat = self.db.get_chat(d["chat_id"])
        if chat is None:
            raise Err("no_chat", "no such chat")
        since = int(d.get("since_seq") or 0)
        before = int(d.get("before_seq") or 0)
        limit = max(1, min(2000, int(d.get("limit") or 500)))
        if before > 0:
            events = self.db.events_before(chat["id"], before, limit=limit + 1)
            more, truncated = False, len(events) > limit
            if truncated:
                events = events[-limit:]
        elif since <= 0:
            total = self.db.count_events(chat["id"])
            events = self.db.recent_events(chat["id"], limit=limit)
            more, truncated = False, total > len(events)
        else:
            events = self.db.events(chat["id"], since_seq=since, limit=limit + 1)
            more = len(events) > limit
            if more:
                events = events[:limit]
            truncated = False
        pending = []
        s = self.sessions.peek(chat["id"])
        if s:
            pending = list(s.pending.keys())
        return {"chat": chat, "events": events, "pending_approvals": pending,
                "more": more, "truncated": truncated,
                "busy": bool(s and s.is_busy())}

    async def h_chat_update(self, dev: Device, d: dict) -> dict:
        cid = d["chat_id"]
        fields = {k: v for k, v in d.items() if k != "chat_id"}
        prev = self.db.get_chat(cid)
        if prev is None:
            raise Err("no_chat", "no such chat")
        provider = fields.get("provider", prev["provider"])
        switching_provider = provider != prev["provider"]
        if switching_provider:
            if _is_demo(self) and provider != DemoProvider.name:
                raise Err("unknown_provider", "unknown tool")
            if not _is_demo(self) and provider not in PROVIDERS:
                raise Err("unknown_provider", "unknown tool")
        validate_limits(provider, fields, previous=prev)
        if switching_provider:
            # Caps from the old tool have no meaning on the destination.
            # Unrelated edits to legacy rows leave their stored values alone.
            fields.setdefault("max_turns", None)
            fields.setdefault("max_budget_usd", None)
        if "perm_mode" in fields or switching_provider:
            perm_modes = _perm_modes_for(self, provider)
            if "perm_mode" in fields:
                if (switching_provider or fields["perm_mode"] != prev.get("perm_mode")) \
                        and perm_modes and fields["perm_mode"] not in perm_modes:
                    raise Err("unknown_perm_mode", "unknown permission mode")
            elif switching_provider and perm_modes:
                fields["perm_mode"] = _mapped_perm_mode(self, provider, prev.get("perm_mode"), perm_modes)
        # Mobile settings submit the whole selection even for a permission or
        # title edit. A catalog refresh must not make saved chats uneditable.
        # Only a new selection opts into today's catalog validation.
        selection_changed = switching_provider or any(
            key in fields and fields[key] != prev.get(key) for key in ("model", "effort"))
        if selection_changed:
            cat = await self._catalog_knowing(provider, fields.get("model"))
            model = fields.get("model", cat["models"][0]["id"] if switching_provider else prev["model"])
            fields["model"] = model
            effort = (fields["effort"] if "effort" in fields else
                      model_effort(cat, model, None if switching_provider else prev.get("effort")))
            fields["effort"] = model_effort(cat, model, effort, strict=True)
        if switching_provider or "account_id" in fields:
            # Resolve against the destination tool before mutating anything.
            # An omitted account on a tool switch means that tool's default.
            account = self._account(fields.get("account_id"), provider)
            fields["account_id"] = account.id
        if "cwd" in fields:
            if err := self.policy.cwd_error(fields["cwd"]):
                raise Err(err, "that folder cannot be opened")
            # Same canonical form as chat.create (case/slash-insensitive on Windows).
            fields["cwd"] = str(Path(fields["cwd"]).expanduser().resolve())
        if "owner" in fields and fields["owner"] not in self.cfg.person_names():
            raise Err("no_person", "nobody by that name shares this computer")
        # A name a person typed is stored as they typed it: the clients show
        # the folder beside the title, and a prefix put in front of 'FILM DIZI'
        # is all a narrow row has room for. A chat the computer named that
        # moves to another folder takes the new project's name with it — the
        # old prefix is dropped first, or moving a chat twice would stack them.
        moving = fields.get("cwd", prev["cwd"])
        if "title" in fields:
            fields["title"] = str(fields["title"] or "").strip()[:TITLE_MAX] or NEW_CHAT_TITLE
            fields["title_by"] = "user"          # a person's name for it; `naming` leaves it be
        elif "cwd" in fields:
            was = self.policy.project_for(prev["cwd"])
            title = str(prev["title"] or "")
            if was:
                head = f"{was}{TITLE_SEP}"
                if title.casefold().startswith(head.casefold()):
                    title = title[len(head):]
            fields["title"] = ((title.strip() or NEW_CHAT_TITLE) if prev.get("title_by") == "user"
                               else with_project(title, self.policy.project_for(moving)))
        previous_account = prev.get("account_id") or acct.DEFAULT_ID + "-" + prev["provider"]
        switching_account = ("account_id" in fields
                             and fields["account_id"] != previous_account)
        if switching_provider or switching_account:
            # A resume id belongs to both a tool and an account. Old entries
            # keyed only by tool have no proven owner and cannot be restored.
            ids = json.loads(prev.get("session_ids") or "{}")
            old_key = f"{prev['provider']}:{previous_account}"
            if prev.get("provider_session_id"):
                ids[old_key] = prev["provider_session_id"]
            else:
                ids.pop(old_key, None)
            new_key = f"{provider}:{fields['account_id']}"
            fields["provider_session_id"] = ids.get(new_key) if switching_provider else None
            fields["session_ids"] = json.dumps(ids)
        # To or from Gemini, the next prompt points at the old tool's whole
        # transcript (`handoff_note`), even on a session restored above, which
        # has not seen what happened meanwhile. Claude and Codex between them
        # keep the recap they had.
        handoff = (self._handoff_note(prev) if switching_provider
                   and "gemini" in (provider, prev["provider"]) else None)
        # An agy session keeps the folder it was opened in: a chat that moves
        # starts Gemini afresh there, handed its own log, and a Gemini session
        # kept for later belongs to the old folder.
        moved = "cwd" in fields and fields["cwd"] != prev["cwd"]
        if moved:
            ids = json.loads(fields.get("session_ids") or prev.get("session_ids") or "{}")
            stale = [k for k in ids if k.startswith("gemini:")]
            if stale:
                fields["session_ids"] = json.dumps({k: v for k, v in ids.items() if k not in stale})
            if provider == "gemini":
                fields["provider_session_id"] = None
                if not switching_provider and prev.get("provider_session_id"):
                    handoff = self._handoff_note(prev)
        if (switching_provider and "gemini" in (provider, prev["provider"])) or (moved and provider == "gemini"):
            fields["handoff_note"] = handoff
        if "project_id" in fields:
            # A person filing the chat by hand; the computer never refiles it after.
            try:
                self.db.set_project(cid, fields.pop("project_id"))
            except ValueError:
                raise Err("no_project", "no such project") from None
        chat = self.db.update_chat(cid, **fields)
        if (switching_provider and "gemini" in (provider, prev["provider"])) or (moved and provider == "gemini"):
            # Also with no note: one still waiting from the move before is
            # about another tool (Claude to Gemini, and back before it ran).
            live = self.sessions.get(cid) if handoff else self.sessions.peek(cid)
            if live:
                live.hand_off(handoff)
        s = self.sessions.peek(cid)
        if s and PROVIDER_FIELDS & fields.keys():
            await s.reconfigure()
        if s and fields.get("archived"):
            s.archived_by_hand()
        await self.broadcast({"seq": None, "chat_id": cid, "event": "chat.updated",
                              "data": chat, "ts": time.time()})
        return chat

    async def h_chat_delete(self, dev: Device, d: dict) -> dict:
        requested = d.get("chat_id")
        chat = self.db.get_chat(requested) if isinstance(requested, str) and requested else None
        if chat is None:
            raise Err("no_chat", "no such chat")
        cid = chat["id"]
        # A chat with no agent that had routines was their agent: they go with it.
        if self.db.residents.resident(f"chat:{cid}"):
            for r in self.db.residents.routines(f"chat:{cid}"):
                self.db.residents.remove_routine(r["id"])
            self.db.residents.drop_resident(f"chat:{cid}")
            self._presence.pop(f"chat:{cid}", None)
            self.resident_changed(f"chat:{cid}")
        # An agent whose home this was has none now: its screens are told, so the
        # next press on it opens a new home rather than this id.
        homeless = [r["agent_id"] for r in self.db.residents.residents() if r.get("home_chat_id") == cid]
        await self.sessions.drop(cid)
        async with self.db.view_lock:
            unused = self.db.delete_chat(cid)
            # Only the canonical row's own direct directory can be removed. Never
            # normalize an id into another chat's directory or a shared namespace.
            target = UPLOAD_DIR / cid
            if (cid.isascii() and cid.isalnum() and len(cid) <= 32 and cid not in {"shown", "misc"}
                    and not target.is_symlink() and target.resolve().parent == UPLOAD_DIR.resolve()):
                await workers.run(shutil.rmtree, target, True)
            await workers.run(discard_views, unused)
        await self.broadcast({"seq": None, "chat_id": cid, "event": "chat.deleted",
                              "data": {"id": cid}, "ts": time.time()})
        for agent_id in homeless:
            self.resident_changed(agent_id)
        return {}

    # How many accepted client ids are remembered in memory. A phone resends
    # within seconds or minutes; anything older is found in the delivery ledger.
    SENT_KEEP = 2000

    @staticmethod
    def _voice_path(cid: str, a: dict) -> Path:
        # A chat.send attachment is client input. Only decode a direct upload
        # for this chat, never a path elsewhere on the computer.
        try:
            path = Path(a["path"])
            root = UPLOAD_DIR.resolve()
            if (a.get("kind") == "audio" and cid.isalnum() and path.parent == UPLOAD_DIR / cid
                    and not path.is_symlink() and path.resolve(strict=True).parent == root / cid
                    and path.is_file() and KINDS.get(path.suffix.lower()) == "audio"):
                return path
        except (KeyError, OSError, TypeError, ValueError, RuntimeError):
            pass
        raise Err("delivery_failed", "This recording is unavailable. Attach it again and resend.")

    def _start_voice(self, cid: str, seq: int) -> None:
        if cid in self._voicing:
            return
        task = self._voicing[cid] = asyncio.create_task(self._deliver_voice(cid, seq))
        self._dispatches.add(task)
        task.add_done_callback(self._dispatches.discard)

    async def _transcribe_note(self, cid: str, text: str, files: list[dict]) -> str:
        for a in files:
            if a.pop("transcribing", False) is not True:
                continue
            path = await workers.run(self._voice_path, cid, a)
            use_text = a.pop("use_transcript", False) is True
            a.pop("transcript", None)
            shape = await workers.run(peaks, path)
            if shape:
                a["peaks"] = shape
            heard = await transcribe(path)
            if heard and heard.get("text"):
                words = await self.sessions.get(cid)._capture_secrets(heard["text"])
                a["transcript"] = words
                if use_text:
                    text = words
        return text

    async def _deliver_voice(self, cid: str, seq: int) -> None:
        """One reader per chat. The ledger, not the socket or the recording
        screen, owns this note and anything sent while it is being decoded."""
        try:
            while True:
                # Check for another arrival under the admission lock. Never
                # hold it across decoding: the next send gets its own receipt.
                async with self._send_locks.setdefault(cid, asyncio.Lock()):
                    rows = self.db.deliveries(cid, ("pending",) if self.draining else ("pending", "held"))
                    msg = next((row for row in rows if row["seq"] >= seq), None)
                    if msg is None:
                        return
                    seq = msg["seq"] + 1
                try:
                    text, files = msg["text"], msg["attachments"]
                    if _pending_voice(files):
                        if msg["state"] == "held":
                            await self.sessions.get(cid)._broadcast_delivery(self.db.delivery_state(msg["seq"], "pending"))
                        text = await self._transcribe_note(cid, text, files)
                        event = self.db.finish_voice(cid, msg["seq"], text, files)
                        if event is None:
                            continue
                        await self.sessions.get(cid)._broadcast_delivery(event)
                        await self._route_first(cid, text, msg["seq"])
                    await self.sessions.get(cid).release(text, files, msg["seq"], steer=True)
                except Exception as exc:
                    if self.db.get_chat(cid) is None:
                        return
                    failure = self.db.delivery_state(msg["seq"], "failed")
                    if failure:
                        sess = self.sessions.get(cid)
                        await sess._broadcast_delivery(failure)
                        # This failure does not finish another turn already in progress.
                        await sess._broadcast_delivery(self.db.append_event(cid, "turn.error", {
                            "message": f"This message could not start: {exc}"}))
                    log.warning("could not deliver message %s in %s: %s", msg["seq"], cid, exc)
        finally:
            if self._voicing.get(cid) is asyncio.current_task():
                self._voicing.pop(cid)

    async def h_chat_send(self, dev: Device, d: dict, ws: WebSocket | None = None) -> dict:
        text = str(d.get("text") or "").strip()
        if not text:
            raise Err("empty_message", "empty message")
        chat_id = d["chat_id"]
        sender = self._sender(chat_id, d.get("from_chat"))
        if dev is None:
            # The daemon's own note (the ticket queue's, `_follow_pass`): not
            # the person's words, and quiet into a job's hidden chat.
            sender = {**(sender or {}), "notice": True, **({"quiet": True} if d.get("quiet") else {})}
        elif _scripted(getattr(self, "conns", {}), ws) and (self.db.get_chat(chat_id) or {}).get("background"):
            sender = {**(sender or {}), "quiet": True}
        client_id = str(d.get("client_id") or "")[:100] or None
        voicing = getattr(self, "_voicing", {})
        key = (chat_id, client_id)
        answer = None
        if client_id:
            first = self._sent.get(key)
            failed = self.db.delivery(chat_id, client_id)
            if first is not None and (not first.done() or not failed or failed["state"] != "failed"):
                return dict(await asyncio.shield(first))
            # Claim before routing, recovery or any other await. Pending
            # claims are never evicted by the bounded completed-answer cache.
            answer = asyncio.get_running_loop().create_future()
            self._sent[key] = answer
        try:
            await self.resume_interrupted(chat_id)
            async with self._send_locks.setdefault(chat_id, asyncio.Lock()):
                # Fails here for a chat that is gone. The session is taken
                # again where it is used, never kept across an await: a
                # sign-out or delete meanwhile closes this one, and a turn
                # started on it would run where nothing can stop or end it.
                self.sessions.get(chat_id)
                # A note from another agent is not the person asking: its
                # turn is not pushed, whichever device carried it.
                phone = dev is not None and bool(dev.push_token) and sender is None
                # Where the person typed it, for the model (Session._surface_note).
                # Prefer this socket's own `hello` surface so a helper script
                # sharing a peer gateway credential cannot mislabel browsers on
                # that credential.
                conn = getattr(self, "conns", {}).get(ws) if ws is not None else None
                if dev is None or sender is not None:
                    via = None
                elif d.get("via") == "shortcut":
                    via = "shortcut"            # `voice_note`
                elif conn is not None and conn.surface is not None:
                    via = conn.surface or None
                elif getattr(dev, "name", "") == "cli":
                    via = None
                elif getattr(dev, "app", False) or getattr(dev, "push_token", None):
                    via = "phone"
                else:
                    via = "web"
                existing = self.db.delivery(chat_id, client_id) if client_id else None
                if existing:
                    if existing["state"] == "failed":
                        raise Err("delivery_failed", "This message could not start. Send it again to retry.")
                    if (existing["state"] in ("pending", "running", "held") and not self.draining
                            and chat_id not in voicing):
                        older = [(m["text"], m.get("attachments") or [], m["seq"])
                                 for m in self.db.deliveries(chat_id, ("pending", "held", "running"))
                                 if m["seq"] < existing["seq"]]
                        if older:
                            await self._resume_plans([{"chat_id": chat_id, "messages": older}])
                        if _pending_voice(existing.get("attachments")):
                            self._start_voice(chat_id, existing["seq"])
                        elif chat_id not in voicing:
                            await self.sessions.get(chat_id).release(existing["text"], existing.get("attachments") or [], existing["seq"])
                    ack = {"accepted": True, "queued": bool(existing.get("queued")), "client_id": client_id}
                    if existing.get("held"):
                        ack["held"] = True
                    if existing.get("ack"):
                        ack = json.loads(existing["ack"])
                else:
                    files = d.get("attachments")
                    voice = _pending_voice(files)
                    if voice:
                        for a in files:
                            if not isinstance(a, dict):
                                raise Err("delivery_failed", "Invalid recording attachment.")
                            if a.get("transcribing") is True:
                                await workers.run(self._voice_path, chat_id, a)
                    else:
                        await self._route_first(chat_id, text)
                    if self.draining:
                        ack = await self._hold(self.sessions.get(chat_id), chat_id, text, d.get("attachments"), client_id, phone, sender, via)
                    else:
                        # Older unstarted work keeps its order, but a failed
                        # preparation must not block or revive on a fresh send.
                        older = [(m["text"], m.get("attachments") or [], m["seq"])
                                 for m in self.db.deliveries(chat_id, ("pending", "held", "running"))]
                        if older and chat_id not in voicing:
                            await self._resume_plans([{"chat_id": chat_id, "messages": older}])
                        if dev is not None and (prev := self.db.get_chat(chat_id)) and \
                                (prev.get("done_at") or 0) > (prev.get("seen_at") or 0):
                            self.db.mark_chat(chat_id, seen_at=time.time())
                        session = self.sessions.get(chat_id)
                        if voice or chat_id in voicing:
                            if len(self.db.deliveries(chat_id, ("pending",))) >= MAX_QUEUED:
                                raise Err("busy", "too many queued messages")
                            receipt = await session.defer(text, files, client_id, phone, sender, via)
                            self._start_voice(chat_id, receipt["seq"])
                            queued = True
                        else:
                            queued = await session.send(text, files, client_id=client_id,
                                                        silent=bool(d.get("silent")) and not client_id and sender is None,
                                                        phone=phone, sender=sender, via=via)
                        ack = {"accepted": True, "queued": queued,
                               **({"client_id": client_id} if client_id else {})}
            if answer is not None:
                self.db.delivery_ack(chat_id, client_id, ack)
        except BaseException as exc:
            if answer is not None:
                self._sent.pop(key, None)
                answer.set_exception(exc if isinstance(exc, Exception) else Err("cancelled", "cancelled"))
                answer.exception()
            raise
        if answer is not None:
            answer.set_result(ack)
            for old in list(self._sent):
                if len(self._sent) <= self.SENT_KEEP:
                    break
                if self._sent[old].done():
                    self._sent.pop(old)
        return dict(ack)

    def _sender(self, chat_id: str, from_chat) -> dict | None:
        """The mark a message from another agent's chat carries (`divan chat
        send --from-chat`): that chat's id and the name the screens show for
        it, the agent's own name where the chat has one. None for the person."""
        if not from_chat:
            return None
        src = self.db.get_chat(from_chat) if isinstance(from_chat, str) else None
        if src is None:
            raise Err("no_chat", "the sending chat does not exist")
        if src["id"] == chat_id:
            raise Err("same_chat", "a chat cannot send a note to itself")
        name = ""
        aid = src.get("agent_id")
        if aid and not self.cfg.demo and aid != agents.CREATOR_ID:
            try:
                a = agents.find(aid, self._account(src.get("account_id"), src["provider"]).home, src.get("cwd"))
                name = (a or {}).get("label") or (a or {}).get("name") or ""
            except Exception:
                log.exception("could not look up the agent of chat %s", src["id"])
        return {"from_chat": src["id"], "from_name": (name or src.get("title") or "another agent")[:80]}

    #: The agents a chat's first message may be handed over from: none, or
    #: the general one the phone opens chats with.
    ROUTE_FROM = {None, "", "hermes"}

    async def _route_first(self, chat_id: str, text: str, seq: int | None = None) -> None:
        """Hand a new chat to the agent its first message is about.

        A chat opened with the general agent (or none) whose first line is,
        say, about a run or sleep goes to the health coach before anything
        runs: the agent's prompt is read when the tool starts, which is this
        send. Which agent takes what is the agent's own `route:` pattern
        (agents.route), not a list kept here. A chat that already has a
        message keeps the agent it was talking with."""
        chat = self.db.get_chat(chat_id)
        if chat is None or chat.get("provider") != "claude" or self.cfg.demo:
            return
        if (chat.get("agent_id") or "").split(":", 1)[-1] not in self.ROUTE_FROM:
            return
        if self.db.first_message(chat_id) != seq:
            return
        home = self._account(chat.get("account_id"), chat["provider"]).home
        to = await asyncio.to_thread(agents.route, text, home, chat.get("cwd"))
        if not to or to["id"] == chat.get("agent_id"):
            return
        log.info("chat %s routed to agent %s by its first message", chat_id, to["name"])
        chat = self.db.update_chat(chat_id, agent_id=to["id"])
        if s := self.sessions.peek(chat_id):
            await s.reconfigure()
        await self.broadcast({"seq": None, "chat_id": chat_id, "event": "chat.updated",
                              "data": chat, "ts": time.time()})

    async def _hold(self, s, chat_id: str, text: str, attachments, client_id: str | None,
                    phone: bool = False, sender: dict | None = None, via: str | None = None) -> dict:
        await s.hold(text, attachments, client_id=client_id, phone=phone, sender=sender, via=via)
        return {"accepted": True, "queued": True, "held": True,
                **({"client_id": client_id} if client_id else {})}

    async def deliver_held(self) -> None:
        """Release held work in order, skipping only terminal preparation failures."""
        delivered = 0
        failed = set()
        for m in self.db.deliveries():
            if m["chat_id"] in failed:
                continue
            if _pending_voice(m.get("attachments")):
                self._start_voice(m["chat_id"], m["seq"])
            if m["chat_id"] in getattr(self, "_voicing", {}):
                continue
            try:
                sess = self.sessions.get(m["chat_id"])
            except KeyError:
                continue
            try:
                delivered += await sess.release(m["text"], m.get("attachments") or [], m["seq"])
            except Exception as exc:
                # Only a recorded preparation failure leaves no execution
                # owner to reconcile before the next message can start.
                if not isinstance(exc, Err) or exc.code != "delivery_failed":
                    failed.add(m["chat_id"])
                log.exception("could not deliver a held message to %s", m["chat_id"])
        log.info("adopted %d message(s) held during the restart", delivered)

    async def h_chat_seen(self, dev: Device, d: dict) -> dict:
        """Somebody has looked at the chat, on whichever screen.

        Kept on the chat rather than on the device, so a chat read on the
        computer is no longer lit on the phone. Only a look that changes
        something is told to the others: a chat open on a screen asks again
        each time a turn ends in it.
        """
        cid = d["chat_id"]
        chat = self.db.get_chat(cid)
        if chat is None:
            raise Err("no_chat", "no such chat")
        if (chat.get("seen_at") or 0) >= (chat.get("done_at") or 0):
            return {"chat": chat}
        chat = self.db.mark_chat(cid, seen_at=time.time())
        await self.broadcast({"seq": None, "chat_id": cid, "event": "chat.updated",
                              "data": chat, "ts": time.time()})
        return {"chat": chat}

    async def h_chat_interrupt(self, dev: Device, d: dict) -> dict:
        cid = d["chat_id"]
        s = self.sessions.peek(cid)
        if s:
            await s.interrupt()
            # A cancelled recording cannot hold the next send behind its decoder.
            # A new receipt may already have arrived while the provider stopped.
            if cid in getattr(self, "_voicing", {}) and not self.db.deliveries(cid, ("pending", "held")):
                self._voicing.pop(cid).cancel()
        # Stop always works: a chat still drawn working with no turn behind
        # it is put back to idle now, not at the reaper's next round.
        await self.sessions.settle(cid)
        return {}

    async def h_chat_send_now(self, dev: Device, d: dict) -> dict:
        chat_id = str(d.get("chat_id") or "")
        if not chat_id or self.db.get_chat(chat_id) is None:
            raise Err("no_chat", "no such chat")
        raw = d.get("seq")
        if isinstance(raw, bool):
            raise Err("not_queued", "that message is not in the queue")
        try:
            seq = int(raw)
        except (TypeError, ValueError):
            raise Err("not_queued", "that message is not in the queue") from None
        if seq <= 0:
            raise Err("not_queued", "that message is not in the queue")
        if any(m["seq"] == seq for m in self.db.deliveries(chat_id, ("held",))):
            raise Err("held", "Your message is on hold during brief maintenance. It will start automatically in about 1-2 minutes.")
        s = self.sessions.peek(chat_id)
        if s is None:
            raise Err("not_queued", "that message is not in the queue")
        return await s.send_now(seq)

    async def h_approval_respond(self, dev: Device, d: dict) -> dict:
        s = self.sessions.peek(d["chat_id"])
        ok = bool(s and s.respond(d["request_id"], d.get("decision", "deny"), d.get("response")))
        if not ok:
            raise approval_gone(self.db.approval_outcome(d["chat_id"], d["request_id"]))
        return {}

    # ── accounts ───────────────────────────────────────────────────────────
    # The round of sign-in checks an `account.list` is waiting on, shared by
    # lists that overlap (h_account_list).
    _accounts_reading: asyncio.Future | None = None

    async def h_account_list(self, dev: Device, d: dict) -> dict:
        # Each refresh shells out to a CLI, so asking them one after another
        # made the list take as long as the slowest tool times the account count.
        # Lists that overlap (every picker asks again as it opens) share one
        # round rather than asking every CLI once per caller; shielded, so a
        # caller that goes away does not cancel it under the others.
        if self._accounts_reading is None or self._accounts_reading.done():
            self._accounts_reading = asyncio.gather(
                *(asyncio.to_thread(acct.refresh, a) for a in self.accounts.values()))
        await asyncio.shield(self._accounts_reading)
        order = {p: i for i, p in enumerate(PROVIDERS)}
        items = sorted(self.accounts.values(), key=lambda a: (order.get(a.provider, 9), a.home is not None, a.created_at))
        out: dict = {"accounts": [a.public() for a in items]}
        # Said only where `account.share` would be answered: the admin's own
        # device, on the admin's daemon of a shared Mac.
        people = await self._mac_people()
        if people is not None and self._admin_device(dev):
            out["sharing"] = {"people": people}
        return out

    def _check_label(self, provider: str, label: str, skip: str = "") -> None:
        """Two accounts with the same name on one tool are indistinguishable in
        every picker in the app."""
        want = label.strip().casefold()
        if not want:
            return
        for a in self.accounts.values():
            if a.provider == provider and a.id != skip and a.label.strip().casefold() == want:
                raise Err("duplicate_label", "an account with that name already exists")

    @account_operation
    async def h_account_rename(self, dev: Device, d: dict) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be changed in demo mode")
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        if not a.home:
            raise Err("default_account", "this computer's own account cannot be renamed")
        label = str(d.get("label") or "").strip()[:40]
        if not label:
            raise Err("empty_label", "give the account a name")
        self._check_label(a.provider, label, skip=a.id)
        a.label = label
        self._save_accounts()
        return a.public()

    async def h_account_create(self, dev: Device, d: dict) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be changed in demo mode")
        label = str(d.get("label") or "").strip()[:40]
        aid = d.get("account_id")
        if aid is not None and (not isinstance(aid, str) or aid in self.accounts):
            raise Err("bad_request", "that account id is taken")
        if aid is not None:
            # A sign-in the admin shares is nobody's choice of name here: one
            # already taken gets a number rather than refusing the share.
            base, n = label[:37], 2
            while any(a.provider == d.get("provider") and a.label.strip().casefold() == label.casefold()
                      for a in self.accounts.values()):
                label, n = f"{base} {n}", n + 1
        self._check_label(d.get("provider", ""), label)
        a = acct.new_account(d.get("provider", ""), label, aid)
        self.accounts[a.id] = a
        self._save_accounts()
        return a.public()

    @account_operation
    async def h_account_login(self, dev: Device, d: dict, ws: WebSocket) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be changed in demo mode")
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        previous_identity = self._quota_identity(a)
        await asyncio.to_thread(acct.invalidate_transfers, a)
        await self._cancel_account_login(a.id)
        live = [s for s in self.logins.values() if not s.done]
        if len(live) >= acct.MAX_LOGINS:
            raise Err("too_many_logins", "too many sign-ins are already in progress")

        state: dict[str, Any] = {
            "device_id": getattr(dev, "id", None), "ws": ws, "prompt": None, "done": None,
            "done_at": 0.0, "replayed_done": False,
        }

        async def emit(kind: str, payload: dict) -> None:
            # Only the device that asked; never written to the event table.
            if kind == "account.login.prompt":
                state["prompt"] = payload
            elif kind == "account.login.done":
                state["done"] = payload
                state["done_at"] = time.time()
            await self.send_to(state["ws"], {"type": "event", "event": kind, "chat_id": None,
                                             "seq": None, "data": payload, "ts": time.time()})

        email = str(d.get("email") or "").strip()[:200]
        method = str(d.get("method") or "").strip() or acct.default_method(a.provider)
        key = str(d.get("api_key") or "").strip()
        log.info("login started account=%s provider=%s method=%s email=%s",
                 a.id, a.provider, method, bool(email))

        # A key is not a browser flow: there is nothing to watch, so it is done
        # here and answered straight away.
        if method == "api_key":
            if not key:
                raise Err("key_required", "paste the key for that sign-in method")
            a, ok, why = await self._keep_key(a, key, previous_identity)
            ok = bool(ok)
            log.info("key sign-in account=%s ok=%s", a.id, ok)
            await emit("account.login.done", {
                "account_id": a.id, "ok": ok, "detail": a.detail,
                "error": None if ok else why, "error_code": None if ok else "bad_key",
                "retryable": not ok,
            })
            return {"started": True, "provider": a.provider, "needs_code": False}

        async def install(candidate, blob):
            async with self._credential_write(a):
                await acct.complete_on_cancel(asyncio.to_thread(acct._install_credentials, a, blob))
                installed = replace(candidate, home=a.home, imported=False)
                installed.answered = candidate.answered
                self.accounts[a.id] = installed
                self._replace_account_quota(a.id, previous_identity)
                self._save_accounts()
                await self._refresh_account_chats(a.id)
                await self._discard_staged_signins(self.accounts[a.id])

        async def keep_key(token, expires_at):
            # Minutes later: the account as it is now, renamed or not.
            return await self._keep_key(self.accounts.get(a.id, a), token, previous_identity, expires_at)

        if method == "token":
            # What `setup-token` prints is kept only once nothing is working
            # on the account; said before the browser opens, not after.
            if a.id in getattr(self, "_credential_writes", set()):
                raise Err("busy", self.REPLACING)
            if self._credential_busy(self._credential_users(a)):
                raise Err("busy", self.CHATS_BUSY)
        s = acct.LoginSession(a, emit, email=email, method=method, api_key=key,
                              captchas=self.captchas, install=install, keep_key=keep_key)
        s._login_state = state  # type: ignore[attr-defined]
        self.logins[a.id] = s
        await s.start()
        return {"started": True, "provider": a.provider, "needs_code": s.needs_code}

    async def _keep_key(self, a: acct.Account, key: str, previous_identity: str | None,
                        expires_at: float | None = None) -> tuple[acct.Account, bool, str]:
        """Sign `a` in with a key, or with the token the token method made,
        and keep it if the service takes it."""
        async with self._credential_write(a):
            a, ok, why = await asyncio.to_thread(acct.login_with_key, a, key, expires_at)
            if ok:
                self.accounts[a.id] = a
                self._replace_account_quota(a.id, previous_identity)
                self._save_accounts()
                await self._refresh_account_chats(a.id)
                await self._discard_staged_signins(a)
        return a, ok, why

    @account_operation
    async def h_account_login_submit(self, dev: Device, d: dict, ws: WebSocket | None = None) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be changed in demo mode")
        s = self.logins.get(d.get("account_id", ""))
        if s is None or s.done:
            raise Err("no_pending_login", "no sign-in is waiting for a code")
        state = getattr(s, "_login_state", None)
        if ws is not None and state and state.get("device_id") == getattr(dev, "id", None):
            state["ws"] = ws
        await s.submit_code(str(d.get("code") or ""))
        return {}

    async def _replay_account_logins(self, dev: Device, ws: WebSocket) -> None:
        dev_id = getattr(dev, "id", None)
        logins = getattr(self, "logins", None)
        if not dev_id or not logins:
            return
        now = time.time()
        for s in list(logins.values()):
            state = getattr(s, "_login_state", None)
            if not state or state.get("device_id") != dev_id:
                continue
            old_ws = state.get("ws")
            state["ws"] = ws
            if old_ws is ws:
                continue
            if state.get("done") is not None:
                if not state.get("replayed_done") and now - float(state.get("done_at") or 0) < 900:
                    state["replayed_done"] = True
                    await self.send_to(ws, {"type": "event", "event": "account.login.done",
                                            "chat_id": None, "seq": None,
                                            "data": state["done"], "ts": now})
            elif not s.done and state.get("prompt") is not None:
                await self.send_to(ws, {"type": "event", "event": "account.login.prompt",
                                        "chat_id": None, "seq": None,
                                        "data": state["prompt"], "ts": now})

    @account_operation
    async def h_account_login_cancel(self, dev: Device, d: dict) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be changed in demo mode")
        await self._cancel_account_login(d.get("account_id", ""))
        return {}

    async def _cancel_account_login(self, account_id: str) -> None:
        s = self.logins.pop(account_id, None)
        if s:
            await s.cancel()

    def _signin_gate(self, dev: Device) -> None:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be exported in demo mode")
        if dev.tunnel:
            raise Err("forbidden", "a sign-in is moved from the phone, not through the tunnel")

    @account_operation
    async def h_account_export(self, dev: Device, d: dict) -> dict:
        """Hand this account's stored sign-in to the phone so it can be moved to
        another computer. The blob is a bearer credential: the app keeps it in
        memory for one transfer and never writes it to disk. The phone calls
        account.transfer_cleanup here once the destination has verified it — two computers
        cannot share one login, the refresh token is single-use.

        Only to a tailnet device: moving a sign-in is the phone's job
        (move-signin), and a browser behind the tunnel has no business carrying
        a credential off the computer. The gateway refuses it as well
        (fleet.BLOCKED), so a peer's sign-in does not leave through this one."""
        self._signin_gate(dev)
        if d.get("cleanup_protocol") != 1:
            raise Err("cleanup_failed", "Update the phone app before moving a sign-in. Older cleanup cannot protect a later login.")
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        login = self.logins.get(a.id)
        if login is not None and not login.done:
            raise Err("cleanup_failed", "Finish the source sign-in before moving it.")
        await asyncio.to_thread(acct.refresh, a)
        if not a.logged_in:
            raise Err("no_credentials", "that account is not signed in on this computer")
        blob, token = await asyncio.to_thread(acct.export_transfer, a)
        log.warning("sign-in exported: account=%s provider=%s device=%s",
                    a.id, a.provider, dev.name)
        return {"provider": a.provider, "label": a.label, "detail": a.detail, "credentials": blob,
                "cleanup_protocol": 1, "cleanup_token": token}

    @account_operation
    async def h_account_import(self, dev: Device, d: dict) -> dict:
        self._signin_gate(dev)
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        previous_identity = self._quota_identity(a)
        await asyncio.to_thread(acct.invalidate_transfers, a)
        await self._cancel_account_login(a.id)
        blob = d.get("credentials")
        async with self._credential_write(a):
            a, ok, why = await asyncio.to_thread(acct.verified_import, a, blob)
            if ok:
                self.accounts[a.id] = a
                self._replace_account_quota(a.id, previous_identity)
                self._save_accounts()
                await self._refresh_account_chats(a.id)
                await self._discard_staged_signins(a)
        if ok:
            log.warning("sign-in imported: account=%s provider=%s device=%s",
                        a.id, a.provider, dev.name)
        return {**a.public(), "verified": ok, "verify_error": None if ok else why}

    async def h_account_forget(self, dev: Device, d: dict) -> dict:
        # Old mobile deployments must not turn a delayed retry into a sign-out.
        raise Err("cleanup_failed", "Update the phone app and daemon. Review legacy source cleanup manually; do not sign out a newly signed-in account.")

    @account_operation
    async def h_account_transfer_cleanup(self, dev: Device, d: dict) -> dict:
        """A distinct RPC makes downgrades safe: old daemons cannot ignore a guard."""
        self._signin_gate(dev)
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        token = d.get("cleanup_token")
        if await asyncio.to_thread(acct.check_transfer, a, token):
            return {"cleaned": True}
        login = self.logins.get(a.id)
        if login is not None and not login.done:
            raise Err("cleanup_failed", "The source sign-in changed. Finish its current login and review the old transfer manually.")
        await asyncio.to_thread(acct.check_transfer, a, token, start=True)
        await self._cancel_account_login(a.id)
        await self._release_chats(a.id)
        await asyncio.to_thread(acct.finish_transfer, a, token)
        log.warning("sign-in moved away: account=%s provider=%s device=%s",
                    a.id, a.provider, dev.name)
        return {"cleaned": True}

    @account_operation
    async def h_account_logout(self, dev: Device, d: dict) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be changed in demo mode")
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        await asyncio.to_thread(acct.invalidate_transfers, a)
        await self._cancel_account_login(a.id)
        await self._release_chats(a.id)
        await asyncio.to_thread(acct.logout, a)
        self._save_accounts()          # a key signed out stays signed out after a restart
        return a.public()

    @account_operation
    async def h_account_delete(self, dev: Device, d: dict) -> dict:
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be changed in demo mode")
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        if not a.home:
            raise Err("default_account", "this computer's own account cannot be removed")
        everyone = await self._mac_people(fresh=True) if a.shared_with else None
        if everyone is not None:
            # Gone from here, it could no longer be taken back from them. Who
            # has left the Mac has nothing left to take back; where the helper
            # cannot be run at all, nothing can be, and the delete goes on.
            done, failed = await self._person_accounts(
                [p for p in a.shared_with if p in everyone], "--remove", a.id)
            a.shared_with = [p for p in a.shared_with if p in everyone and p not in done]
            if failed:
                self._save_accounts()
                raise Err("still_shared", "could not take it back from "
                          + ", ".join(f"{p} ({why})" for p, why in failed.items()))
        await asyncio.to_thread(acct.invalidate_transfers, a)
        await self._cancel_account_login(a.id)
        await self._release_chats(a.id)
        await self._release_residents(a.id)
        await asyncio.to_thread(acct.delete_account_dir, a)
        self.accounts.pop(a.id, None)
        self._save_accounts()
        return {}

    # ── a sign-in for everyone on a shared Mac ─────────────────────────────
    def _admin_device(self, dev: Device) -> bool:
        """Whether `dev` is the admin's: config.people's first name, and with
        nobody listed every device is the owner's (`cfg.person_of`)."""
        names = self.cfg.person_names()
        return not names or self.cfg.person_of(dev.id) == names[0]

    async def _mac_people(self, fresh: bool = False) -> list[str] | None:
        """`acct.mac_people`, asked again only now and then: the account list
        asks on every reconnect, and on a person's daemon each answer is a
        sudo refusal written to the system's log. Being able to share comes
        and goes with the admin installing the helper, so a no is believed
        for longer than a yes."""
        now = time.monotonic()
        at, people = self.__dict__.get("_mac_people_seen", (None, None))
        if fresh or at is None or now - at > (SHARE_RECHECK_S if people is not None else SHARE_RECHECK_S * 6):
            people = await acct.mac_people()
            self._mac_people_seen = (now, people)
        return people

    async def _share_request(self, dev: Device, d: dict) -> tuple[acct.Account, list[str]]:
        """The account and the people an `account.share`/`unshare` is about,
        once the asker is the admin and this daemon may run the helper."""
        if not self._admin_device(dev):
            raise Err("not_allowed", "only the admin shares a sign-in")
        people = await self._mac_people(fresh=True)
        if people is None:
            raise Err("not_allowed", "only the admin's daemon on a shared Mac shares a sign-in")
        a = self.accounts.get(d.get("account_id", ""))
        if a is None:
            raise Err("account_gone", "that account was removed")
        asked = d.get("people")
        if asked is not None:
            if not isinstance(asked, list) or any(p not in people for p in asked):
                raise Err("no_person", "nobody by that name has a Divan on this Mac")
            people = list(dict.fromkeys(asked))
        return a, people

    async def _person_accounts(self, people: list[str], *args: str,
                               stdin: str | None = None) -> tuple[list[str], dict[str, str]]:
        """`divan-person account NAME <args>` for each person at once: who it
        worked for, and why not for the others."""
        results = await asyncio.gather(*(acct.person_tool("account", p, *args, stdin=stdin)
                                         for p in people), return_exceptions=True)
        done, failed = [], {}
        for person, r in zip(people, results):
            if isinstance(r, BaseException):
                failed[person] = str(r)[:200]
            elif r[0] != 0:
                # The helper's own last line only says it failed; the line
                # before it, from that person's daemon, says why.
                said = (r[2].strip() or r[1].strip()).splitlines()
                why = [s for s in said if not s.startswith("divan-person:")] or said
                failed[person] = (why[-1] if why else f"divan-person exited {r[0]}")[:200]
            else:
                done.append(person)
        if stdin:
            failed = {p: why.replace(stdin.strip(), "[token]") for p, why in failed.items()}
        return done, failed

    @account_operation
    async def h_account_share(self, dev: Device, d: dict) -> dict:
        """Give this sign-in to the people of this Mac: each one's own daemon
        gets an account by the same id, signed in with its token."""
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be shared in demo mode")
        a, people = await self._share_request(dev, d)
        if not a.home:
            raise Err("default_account", "share an account you added, not this computer's own")
        # Copies of a browser sign-in log each other out: its refresh token is
        # good for one use (see "moving a sign-in" in accounts). Google's is
        # not, so a Gemini sign-in goes as its refresh token.
        secret = (acct.google_refresh_token(a) if a.provider == "gemini"
                  else a.api_key if a.provider == "claude" else None)
        if not secret:
            raise Err("needs_token", "only a token sign-in can be shared; sign this account in with a token first")
        done, failed = await self._person_accounts(
            people, "--add", a.id, acct.person_label(a.label, a.id), stdin=secret + "\n")
        a.shared_with = sorted({*a.shared_with, *done})
        self._save_accounts()
        log.warning("sign-in shared: account=%s with=%s failed=%s device=%s",
                    a.id, done, sorted(failed), dev.name)
        return {"account": a.public(), "failed": failed}

    @account_operation
    async def h_account_unshare(self, dev: Device, d: dict) -> dict:
        """Take this sign-in back from the people of this Mac."""
        if _is_demo(self):
            raise Err("forbidden", "sign-ins cannot be shared in demo mode")
        a, people = await self._share_request(dev, d)
        done, failed = await self._person_accounts(people, "--remove", a.id)
        # Somebody who has left the Mac is not somebody it is shared with.
        everyone = await self._mac_people() or []
        a.shared_with = [p for p in a.shared_with if p in everyone and p not in done]
        self._save_accounts()
        log.warning("sign-in unshared: account=%s from=%s failed=%s device=%s",
                    a.id, done, sorted(failed), dev.name)
        return {"account": a.public(), "failed": failed}

    # ── the ustabasi wall ──────────────────────────────────────────────────
    async def h_ustabasi_list(self, dev: Device, d: dict) -> dict:
        """The ticket queue, for the panel's second wall. Reading someone
        else's SQLite file is a blocking read, and so is the git log behind each
        card, so the whole snapshot goes to a thread.

        The same snapshot feeds the board's mirror on the way past: a ticket
        this computer has not filed a card for becomes one, and every ticket
        already on a card has its status written onto it. Nothing here moves a
        card — that is the whole point of the mirror being a separate field —
        and nothing here writes to the queue.

        Every open ticket goes out, but only the newest `closed_limit` finished
        ones (done or cancelled). The whole history, each ticket with its goal,
        criteria, notes and verdict, came to 6.7 MB for 714 tickets on 29 Nov
        2026; the phone asked for it on every connect and once a minute for its
        badge, stopped reading its socket while it parsed, and was dropped as a
        slow client ten times in a day. `closed_total` says how many there are.
        """
        snap = await self._mirrored_queue()
        return ustabasimod.trim_closed(snap, d.get("closed_limit"))

    async def _mirrored_queue(self, git: bool = True) -> dict:
        """The queue's snapshot, with the board brought up to date from it.

        Reality on a Divan card — running, asking, failed, verified — is written
        here and nowhere else, so a read of the board that is meant to be
        current has to come through this. Both requests that draw work do:
        `ustabasi.list` for the wall and `divan.snapshot` for the boards. A
        dashboard that only ever polled the board would show a worker that
        finished in the night as still running.

        `git=False` is for the caller that only needs the statuses written: what
        has landed on each branch is a subprocess per worktree, and the mirror
        does not draw commits.
        """
        # One at a time, and the second caller gets the first one's answer.
        #
        # Every device polls this: the panel draws the board from it, the phone
        # draws the wall from it, and both do so every few seconds. Two of them
        # landing in the same second used to run two mirrors over one database
        # connection, which is how the board came to sit there with a card in
        # the wrong column and a mark two rounds old — the pass died on a
        # unique index and wrote nothing at all. Waiting is also cheaper than
        # running it twice: a mirror is a subprocess per worktree.
        # One at a time, and no answer served out of a cache: a poll that waits
        # for the one in front of it is a poll that is a second late, which is
        # nothing; a poll answered from the last pass is a poll that never
        # mirrored, and a ticket that changed in between stays unmirrored until
        # somebody polls again.
        async with self._mirror_lock:
            snap = await asyncio.to_thread(ustabasimod.snapshot, self.policy.project_for, git)
            # A question Hermes still has is no question to the owner yet: the
            # board writes it as work in progress, and the clients get it so.
            held = await self._holds(snap)
            try:
                await asyncio.to_thread(self.db.divan.sync_ustabasi, snap,
                                        self.cfg.host_name, self.policy.project_for)
            except Exception as exc:
                # The wall is older than the board and does not depend on it. A
                # mirror that cannot write is a board that is a poll behind, not
                # a terminal tab that has stopped showing what the workers are
                # doing.
                log.warning("divan mirror: %s", exc)
            self._held_for_clients(snap, held)
            return snap

    async def h_ustabasi_notifications(self, dev: Device, d: dict) -> dict:
        """The queue's messages to the owner, kept: the inbox behind the bell on both clients.
        `after` is the newest id the asker has; only what is newer comes back.

        Only what is his is in it (`_his_since`), and `ts` is when it became his,
        which is what both clients order it and count it as new by. `last` stays
        below whatever may still become his, so that it is fetched when it does."""
        try:
            after = int(d.get("after") or 0)
        except (TypeError, ValueError):
            after = 0
        got = await asyncio.to_thread(ustabasimod.notifications, after,
                                      ustabasimod.INBOX_LIMIT, self.policy.project_for)
        questions = (await asyncio.to_thread(ustabasimod.asks)
                     if any(i["kind"] == "blocked" for i in got["items"]) else {})
        his, asked = [], set()
        for item in got["items"]:                # newest first
            since = self._his_since(item, questions)
            if since == 0:
                got["last"] = item["id"] - 1
            if not since:
                continue
            if item["kind"] == "blocked" and item["ticket"]:
                if item["ticket"] in asked:      # `ustabasi escalate` sent the question again
                    continue
                asked.add(item["ticket"])
            # Each one carries the chat it was put in, so pressing it opens the
            # conversation about it rather than the wall.
            origin = item.pop("origin", None)
            cid = self.notice_chat_of(nid=item["id"])
            if not cid and origin and item["kind"] in ustabasimod.FOLLOW_KINDS and self.db.get_chat(origin):
                cid = origin
            if not cid:
                cid = self.notice_chat_of(ticket=item["ticket"])
            his.append({**item, "ts": since, "chat": cid})
        return {**got, "items": his}

    def _his_since(self, item: dict, questions: dict[int, dict]) -> float | None:
        """Since when a queue notification is the owner's; None when it is not,
        0 while it may still become his.

        The owner, 24 Dec 2026: what is not for him is not to reach him, nor to
        raise the bell's number. His are a question handed over to him, how a
        ticket ended whose chat is in his list or was, and what the agent of a
        hidden queue chat could not settle without him. A red CI is not: the
        agent told of it has it to fix.
        """
        kind, nid, ticket = item["kind"], item["id"], int(item["ticket"] or 0)
        if not ustabasimod.wants_chat(kind):
            return None
        state = self._notices()
        q = questions.get(ticket) if kind == "blocked" else None
        if q and nid >= (q.get("nid") or 0):
            rec = state["asks"].get(str(ticket))
            return 0 if self._is_held(q, rec) else ustabasimod.owners_since(q, rec)
        if str(nid) in state["his"]:
            since = state["his"][str(nid)]
            return None if since == 0 and not self.notice_chat_of(nid=nid) else since
        if kind in ustabasimod.OUTCOMES and item["origin"]:
            origin = self.db.get_chat(item["origin"])
            if origin and not origin.get("background"):
                return item["ts"]
        return 0 if nid > self._follow_cursor() else None

    async def h_ustabasi_report(self, dev: Device, d: dict) -> dict:
        """What a ticket came back with: summary, verdict and the documents it wrote."""
        try:
            return await asyncio.to_thread(ustabasimod.report, self._ticket_id(d))
        except LookupError:
            raise Err("bad_ticket", "no such ticket")

    async def h_ustabasi_run(self, dev: Device, d: dict) -> dict:
        """What the agent on a ticket has printed, a page at a time.

        The queue's runs write the model's stream-json to a file that is
        hundreds of kilobytes long by the time a worker is done, so this hands
        out the end of it and then whatever has been appended since, keeping
        the place in a cursor. A page is capped in records and in bytes both:
        the whole file has no business crossing a phone's connection, and a
        poll that finds nothing new is two hundred bytes."""
        try:
            tid = int(d.get("id"))
        except (TypeError, ValueError):
            raise Err("bad_ticket", "no such ticket")
        return await asyncio.to_thread(ustabasimod.run, tid, d.get("cursor"))

    def _ticket_id(self, d: dict) -> int:
        try:
            return int(d.get("id"))
        except (TypeError, ValueError):
            raise Err("bad_ticket", "no such ticket")

    async def h_ustabasi_cancel(self, dev: Device, d: dict) -> dict:
        """Stop a ticket, wherever it had got to.

        The panel could watch a queue and answer a question on it and nothing
        else: a worker going the wrong way could be read at length and not
        stopped, which is the one thing a person watching it wants to do. The
        queue's own CLI owns what stopping means — it kills the process group
        and writes the status — and this only reports what it said.
        """
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        try:
            return await ustabasimod.cancel(self._ticket_id(d))
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))

    async def h_ustabasi_restart(self, dev: Device, d: dict) -> dict:
        """…and put it back in the queue afterwards."""
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        try:
            return await ustabasimod.restart(self._ticket_id(d))
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))

    async def h_ustabasi_priority(self, dev: Device, d: dict) -> dict:
        """Which one the supervisor takes next."""
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        try:
            n = int(d.get("priority", 1))
        except (TypeError, ValueError):
            raise Err("bad_priority", "a priority is a number")
        try:
            return await ustabasimod.prioritise(self._ticket_id(d), n)
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))

    async def h_ustabasi_edit(self, dev: Device, d: dict) -> dict:
        """Rewrite a ticket's card: the goal, what done means, the test.

        Refused by the queue while a worker is on it — the card is what that
        worker was handed, and changing it underneath would be a brief nobody
        agreed to.
        """
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        criteria = d.get("done_criteria")
        if criteria is not None and not isinstance(criteria, list):
            raise Err("bad_card", "done criteria are a list of sentences")
        try:
            return await ustabasimod.edit(
                self._ticket_id(d),
                title=(str(d["title"]) if d.get("title") is not None else None),
                goal=(str(d["goal"]) if d.get("goal") is not None else None),
                done_criteria=([str(c) for c in criteria] if criteria is not None else None),
                verify_cmd=(str(d["verify_cmd"]) if d.get("verify_cmd") is not None else None))
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))

    async def h_ustabasi_delete(self, dev: Device, d: dict) -> dict:
        """Take a ticket off the queue for good.

        A branch with work nobody merged is kept unless the caller says
        otherwise, and the queue says which it did: commits are the one thing
        in here that cannot be written again.
        """
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        try:
            return await ustabasimod.delete(self._ticket_id(d), bool(d.get("force")))
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))

    async def h_ustabasi_add(self, dev: Device, d: dict) -> dict:
        """File a ticket in this computer's own queue: the spec `ustabasi add
        --json` takes, as another computer hands one over (`divan ticket
        forward`). The queue's CLI files it and owns every rule; a card with
        no definition of done is refused here as well, before anything runs."""
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        card = d.get("card")
        if not isinstance(card, dict) or not isinstance(card.get("done_criteria"), list) \
                or not any(str(c).strip() for c in card["done_criteria"]):
            raise Err("bad_card", "a ticket needs card.done_criteria")
        repo = self._checked_repo(d.get("repo"))
        try:
            return {"id": await ustabasimod.add({**d, "repo": repo})}
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))

    async def h_ustabasi_note(self, dev: Device, d: dict) -> dict:
        """Answer a ticket that stopped to ask. The only write this daemon
        makes to that queue, and it goes through the queue's own CLI."""
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        try:
            tid = int(d.get("id"))
        except (TypeError, ValueError):
            raise Err("bad_ticket", "no such ticket")
        try:
            return await ustabasimod.note(tid, str(d.get("text") or ""))
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))

    # ── the Divan board ────────────────────────────────────────────────────
    #
    # The column is the human's intent and the status is reality, and the two
    # are kept apart here as strictly as they are in the tables: exactly one
    # request writes a column, and it is the one a finger does.

    def _checked_repo(self, path) -> str:
        """A repository path that arrived over the wire, or the refusal.

        A card's repository is where an autonomous coding agent gets started
        with a shell, so it goes through exactly the fence a chat's `cwd` goes
        through and for exactly the same reason: allowed roots minus denied
        paths is the whole of what a paired device may point this computer at.
        Without it, `divan.project.create {repos: ["/"]}` followed by one drag
        is a worker loose in the home directory.

        The policy's own codes come back rather than this handler's, because
        "that folder is not there" and "that folder is out of bounds" are
        different mistakes and a client that cannot tell them apart sends
        somebody looking through the roots for a folder they only renamed.
        """
        path = str(path or "").strip()
        if err := self.policy.cwd_error(path):
            raise Err(err, "a card cannot be worked in that folder")
        return path

    async def h_divan_snapshot(self, dev: Device, d: dict) -> dict:
        """Everything this computer has to say about Divan, in one answer.

        One request per machine, asked by a phone that is paired with several of
        them and draws all of them at once: the boards, the agents at work, what
        is left of the plans the agents run on, and this computer's own name so
        that a merged view can say which machine each line came from. The clock
        is here too — `at` is when this answer was true, which is what the phone
        ages a silent machine against.

        The mirror runs first. A dashboard that read the board without it would
        draw a worker that finished at four in the morning as still running.
        """
        # Without the commit counts: the mirror writes statuses, nothing in this
        # answer draws a branch, and a `git log` per worktree is what turned it
        # from milliseconds into seconds — long enough for a phone's own timeout
        # to give up on a computer that was answering perfectly well.
        queue = await self._mirrored_queue(git=False)
        board = await asyncio.to_thread(self.db.divan.snapshot, self.cfg.host_name)
        # Each product's board is a Plane page: where it opens travels with the
        # product, empty where this machine has no Plane.
        self.cfg.refresh_tunnel()
        board["projects"] = [{**p, "plane": self.cfg.plane_url(str(p.get("slug") or ""))}
                             for p in board["projects"]]
        # The sign-in the asker's chats open on, where it named one: that
        # subscription's week is the figure the bar shows, asked for fresh.
        usage_for = str(d.get("usage_for") or "")
        if usage_for:
            await self._fresh_usage(usage_for)
        return {**board, "at": time.time(),
                # This computer's own board, whatever products it has: the
                # workspace's page. A computer with a Plane and no product on
                # it yet has a board all the same, and an empty one.
                "plane": self.cfg.plane_url(""),
                # Whether this computer keeps a door for the people of a shared
                # Mac (config.toml `board_door`): the one place a product's
                # audience (`admins_only`) means anything, so the one place a
                # client offers to change it.
                "door": bool(self.cfg.board_door),
                "os": platform.system(), "os_version": _os_version(),
                "daemon_version": __version__,
                # Per machine, because the sign-ins are: this is the one number
                # that decides whether an agent can start here at all.
                "quota": {**self.pool.quota(),
                          "weekly": self._weekly(usage_for) if usage_for else None},
                # The queue is the coding executor and the mirror has just read
                # it, so its two facts come along rather than being asked for a
                # second time: is it installed here, and is it paused.
                "queue": {"available": bool(queue.get("available")),
                          **(queue.get("queue") or {})}}

    async def h_divan_projects(self, dev: Device, d: dict) -> dict:
        """Every product, with its branches and one line saying where it stands.

        `unfiled` comes along beside them and is not one of them: it is the
        holding place, the board every card whose folder no product owns waits
        on. It is listed separately because it must never be counted as a
        product — and it is listed at all because the way a card leaves it is
        somebody creating the product it belongs to, which needs to be seen
        first.
        """
        board = self.db.divan
        return {"projects": [board.project_view(p) for p in board.list_projects()],
                "unfiled": board.project_view(board.unfiled_project()),
                # What a client offers when it asks what kind of thing a product
                # is. A list and not a fence: `kind` takes any word, and this is
                # the vocabulary, sent from here so that one computer's suggestions
                # are every client's.
                "kinds": list(divanmod.PROJECT_KINDS),
                "machine": self.cfg.host_name}

    async def h_divan_project_create(self, dev: Device, d: dict) -> dict:
        """A product. The only thing on this computer that makes one.

        Not a folder: it is given the repositories it owns, and it may own
        several or none at all. Nothing else creates a project — the mirror that
        reads the coding queue used to, from the name of whatever folder a ticket
        was in, and that is exactly what made products nobody had decided on.

        Everything but the name is optional, and the four products that predate
        these fields keep working without them: `kind` is what sort of thing it
        is, `purpose` (or `summary`) is what it is for in a sentence or two, and
        `started_at` is the day the product actually began — a date a person
        writes, `2026-03-01`, not the moment this row was written.
        """
        repos = [self._checked_repo(r) for r in (d.get("repos") or [])]
        try:
            project = self.db.divan.create_project(
                str(d.get("name") or ""), repos=repos,
                branches=[str(b) for b in (d.get("branches") or [])],
                slug=d.get("slug"), kind=d.get("kind") or "",
                summary=str(d.get("purpose") or d.get("summary") or ""),
                started_at=d.get("started_at"))
        except ValueError as exc:
            raise Err("bad_project", str(exc))
        return self.db.divan.project_view(project)

    async def h_divan_project_update(self, dev: Device, d: dict) -> dict:
        """Change a product: its name, its kind, what it is for, when it began,
        the repositories it owns, where it sits, whether it is still on the
        board.

        The other half of the entrance, and it is the whole of it: there is no
        project form in either client and none is planned, so a product is
        created and edited by saying so to the agent in a chat. Which is why a
        field this does not know is an error naming the ones it does rather than
        a silent no-op, and why the product can be named by id, by slug or by the
        name on the screen.

        `repos` replaces the list rather than adding to it, and every path in it
        goes through the same fence a chat's `cwd` does. `slug` cannot be
        changed: it is what two computers match the same product by, so a rename
        moves the name and leaves the key.
        """
        board = self.db.divan
        ref = str(d.get("project_id") or d.get("project") or "")
        project = board.find_project(ref)
        if project is None:
            raise Err("no_such_project", "no such project")
        if project["company"]:
            raise Err("company_project", "this is the company's product: it is changed"
                                         " on the admin's computer")
        fields = {k: v for k, v in d.items() if k not in ("project_id", "project")}
        if "admins_only" in fields and (self.cfg.board_home
                                        or hermes.among_people(self.cfg.board_group)):
            # Who may know a product is there is the admin's to say, on the
            # admin's board; a person's daemon only holds copies of it.
            raise Err("bad_project", "who may see a product is set on the admin's computer")
        if "repos" in fields:
            # Outside the `try`, as on the card handlers: `Err` is a `ValueError`
            # and a fence refusal raised in there would come back as
            # `bad_project` having lost which folder problem it was.
            sent = fields["repos"] or []
            sent = [sent] if isinstance(sent, str) else list(sent)
            fields["repos"] = [self._checked_repo(r) for r in sent]
        try:
            return board.project_view(board.update_project(project["id"], **fields))
        except ValueError as exc:
            raise Err("bad_project", str(exc))

    async def h_divan_project_milestones(self, dev: Device, d: dict) -> dict:
        """What has happened to a product, dated — read it, or write the lot.

        Written whole rather than one at a time, because of how a history is
        actually made: it is read off the repositories a product owns — the first
        commit, the first tag, the deploy that put it in front of somebody — and
        read again whenever anything about the product changes. Appending would
        mean a duplicate line for every re-reading, and a history nobody dared
        run twice. `set` absent is a read; `set: []` empties it.

        A date in the future is allowed and is the point of the `target` kind:
        what is promised next is on the same line as what already happened, and
        a page that split them would have to decide which list "next" was in.
        """
        board = self.db.divan
        ref = str(d.get("project_id") or d.get("project") or "")
        project = board.find_project(ref)
        if project is None:
            raise Err("no_such_project", "no such project")
        try:
            if "set" in d:
                rows = [dict(x) for x in (d.get("set") or [])]
                return {"project_id": project["id"],
                        "milestones": board.set_milestones(project["id"], rows)}
        except (ValueError, TypeError) as exc:
            raise Err("bad_milestone", str(exc))
        return {"project_id": project["id"],
                "milestones": board.milestones(project["id"])}

    async def h_divan_project_open(self, dev: Device, d: dict) -> dict:
        """What a product is still waiting on: read it, add one, write one, say
        something under one, or drop one.

        One handler and not five because they are one thing from the panel's
        side — a card that is read, pressed and typed into — and every one of
        them answers with the whole list, so a panel never has to work out what
        a change did to the order. The order is the board's (`open_items`), not
        the caller's.

        `who` on a comment is passed through rather than guessed: the two
        writers are a person and the assistant, and a note from the assistant
        read as the person's is how a finding becomes an instruction.
        """
        board = self.db.divan
        ref = str(d.get("project_id") or d.get("project") or "")
        project = board.find_project(ref)
        if project is None:
            raise Err("no_such_project", "no such project")
        item_id = str(d.get("item_id") or "")
        try:
            if d.get("add"):
                fields = dict(d["add"])
                board.add_open_item(project["id"], str(fields.pop("title", "")), **fields)
            elif d.get("set") and item_id:
                board.update_open_item(item_id, **dict(d["set"]))
            elif d.get("comment") and item_id:
                board.comment_open_item(item_id, str(d["comment"]),
                                        str(d.get("who") or "you"))
            elif d.get("remove") and item_id:
                board.delete_open_item(item_id)
        except (ValueError, TypeError) as exc:
            raise Err("bad_open_item", str(exc))
        return {"project_id": project["id"], "open_items": board.open_items(project["id"])}

    async def h_divan_board(self, dev: Device, d: dict) -> dict:
        """One project's board: four columns, each in the order somebody put it in."""
        try:
            return self.db.divan.board(str(d.get("project_id") or ""))
        except ValueError as exc:
            raise Err("no_such_project", str(exc))

    async def h_divan_card_create(self, dev: Device, d: dict) -> dict:
        """A card, from the human face alone.

        A title and, if there is one, two or three sentences. No agent face is
        required and none is invented: a card written down mid-conversation is
        a line, and it lands in the Ice Box, which starts nothing.
        """
        # Outside the `try`: `Err` is a `ValueError`, so a fence refusal raised
        # in there would come back out as `bad_card` and lose which folder
        # problem it was.
        repo = self._checked_repo(d["repo"]) if d.get("repo") else None
        try:
            return self.db.divan.create_card(
                str(d.get("project_id") or ""),
                title=str(d.get("title") or ""),
                summary=str(d.get("summary") or ""),
                branch=str(d.get("branch") or "engineering"),
                column=str(d.get("column") or "ice_box"),
                executor=d.get("executor"),
                machine=d.get("machine") or self.cfg.host_name,
                repo=repo,
                agent=d.get("agent") if isinstance(d.get("agent"), dict) else None)
        except ValueError as exc:
            raise Err("bad_card", str(exc))

    async def h_divan_card_move(self, dev: Device, d: dict) -> dict:
        """Move a card to a column, and place it within that column.

        Dragging into In Progress with the coding executor on it is what starts
        work: the card is filed as an ustabasi ticket and the number comes back
        onto the card. The move itself has already happened by then — a queue
        that is not installed, or that refuses, leaves the card where the finger
        put it and says so in `error`, because the alternative is a card that
        springs back under your thumb.
        """
        card_id = str(d.get("card_id") or "")
        try:
            card = self.db.divan.move(card_id, str(d.get("column") or ""),
                                      d.get("position"))
        except ValueError as exc:
            raise Err("bad_move", str(exc))
        # What the move starts, if anything: one rule for this request and
        # `board.item.move` (`divan.after_move`).
        card, error, code = await divanmod.after_move(
            self.db.divan, card, is_allowed=self.policy.is_allowed_cwd,
            warn=log.warning, demo=_is_demo(self))
        return {"card": card, "error": error, "code": code}

    async def h_divan_card_update(self, dev: Device, d: dict) -> dict:
        """Rewrite a card's faces. Only the fields sent are touched.

        This is where a card that was one line grows an agent face — a goal,
        done criteria, a test — some time after somebody wrote the line. It
        cannot write a column, an executor or anything the mirror owns: each of
        those has a request of its own, and a field writable from two places is
        how a status update ends up dragging a card.
        """
        if self.db.divan.get_card(str(d.get("card_id") or "")) is None:
            raise Err("no_such_card", "no such card")
        agent = d.get("agent") if isinstance(d.get("agent"), dict) else {}
        fields = {k: v for k, v in d.items()
                  if k in ("title", "summary", "repo", "machine")}
        if fields.get("repo"):
            fields["repo"] = self._checked_repo(fields["repo"])
        fields.update({k: v for k, v in agent.items()
                       if k in ("goal", "done_criteria", "verify_cmd",
                                "constraints", "paths", "notes")})
        try:
            return self.db.divan.update_card(str(d["card_id"]), **fields)
        except ValueError as exc:
            raise Err("bad_card", str(exc))

    async def h_divan_card_executor(self, dev: Device, d: dict) -> dict:
        """Set or clear who does this one. Clearing is a value, not an omission."""
        try:
            return self.db.divan.set_executor(
                str(d.get("card_id") or ""), d.get("executor"),
                machine=d.get("machine"))
        except ValueError as exc:
            raise Err("bad_executor", str(exc))

    async def h_divan_card_get(self, dev: Device, d: dict) -> dict:
        """One card: both faces, and what the run on it is doing right now.

        `run` is the live half and is only there for a card the coding executor
        has a ticket for — a page of what that worker has printed, with the
        cursor to ask for the next one. Everything else on the card is the same
        answer whether anything is running or not.
        """
        card = self.db.divan.get_card(str(d.get("card_id") or ""), agent=True)
        if card is None:
            raise Err("no_such_card", "no such card")
        out = {"card": card, "project": self.db.divan.get_project(card["project_id"]),
               "run": None, "ticket": None, "usage": None}
        if card["ustabasi_id"]:
            snap = await asyncio.to_thread(ustabasimod.snapshot, self.policy.project_for)
            self._held_for_clients(snap, await self._holds(snap))
            out["ticket"] = next((t for t in snap["tickets"]
                                  if t["id"] == card["ustabasi_id"]), None)
            out["run"] = await asyncio.to_thread(
                ustabasimod.run, card["ustabasi_id"], d.get("cursor"))
            out["usage"] = await asyncio.to_thread(
                ustabasimod.telemetry, card["ustabasi_id"])
        return out

    # ── the company board ──────────────────────────────────────────────────
    #
    # The same Board as `divan.*`, under names of its own: a person's daemon
    # has a local `divan.*` board, so the company's must be asked for by names
    # a relay can forward whole. Every request here asks `divan.may` before it
    # reads or writes anything, and a refusal is the daemon's, never only a
    # button a client hid.

    def _board_admin(self) -> dict:
        """The admin: the first name in config.people (`owner` where there is
        none), called what `owner_name` says, else by that key."""
        names = self.cfg.person_names()
        key = names[0] if names else "owner"
        return {"key": key, "name": (self.cfg.owner_name or "").strip() or key}

    def _board_home(self) -> str:
        """The socket this daemon's `board.*` requests go through, as
        config.toml says now; empty when the board is its own."""
        self.cfg.refresh_tunnel()
        return self.cfg.board_home

    async def sync_company(self) -> None:
        """On a person's daemon (`board_home` set): the company's products,
        brought up to date as this board's read-only copies
        (`Board.adopt_company`), with this person's clones of their
        repositories as their folders; and the chats whose product was only a
        guess filed again when that changed. A socket that does not answer
        leaves the copies as they were last seen."""
        home = self._board_home()
        if not home:
            self._company = None
            return
        rev = self._company[0] if self._company else None
        try:
            answer = await boarddoor.forward(home, "board.snapshot",
                                             {} if rev is None else {"since": rev})
        except Err as exc:
            if str(exc) != self._company_said:
                self._company_said = str(exc)
                log.warning("the company's products: %s", exc)
            if self._company is None:
                return
        else:
            self._company_said = ""
            if not answer.get("same"):
                self._company = (answer.get("rev"), boarddoor.products(answer))
        if self._company is None:
            return
        found = await asyncio.to_thread(boarddoor.clones, list(self.cfg.allowed_roots))
        if await asyncio.to_thread(self.db.divan.adopt_company, self._company[1], found):
            log.info("the company's products: %s",
                     ", ".join(p["slug"] for p in self._company[1]) or "none")
            await asyncio.to_thread(self.db._file_unfiled)

    async def company_loop(self) -> None:
        """`sync_company` and `sync_minutes` every `COMPANY_EVERY_S`, for as
        long as the daemon runs."""
        while True:
            try:
                await self.sync_company()
            except Exception:
                log.exception("the company's products could not be brought up to date")
            try:
                await self.sync_minutes()
            except Exception:
                log.exception("the meetings shared with this Divan could not be brought in")
            await asyncio.sleep(COMPANY_EVERY_S)

    def _board_actor(self, dev: Device | boarddoor.Caller | None) -> dict:
        """Who is asking, as `divan.may` reads it: `{key, name, admin}`.

        Every device paired with this daemon is its owner's, and the owner is
        the admin. The people who reach the company board from daemons of
        their own come through a socket each, and the socket says who they are
        (`boarddoor.Caller`); nothing below asks anything else of the caller.
        """
        if isinstance(dev, boarddoor.Caller):
            return dev.actor
        return {**self._board_admin(), "admin": True}

    def _board_people(self) -> list[dict]:
        """Everyone the board can name, admin first: config.people, then anyone
        a card or its history names (who has it, who wrote it down, who said
        something under it, who sent a request)."""
        admin = self._board_admin()
        out, seen = [admin], {admin["key"]}
        for key in self.cfg.person_names():
            if key not in seen:
                seen.add(key)
                out.append({"key": key, "name": key})
        # Called as their socket calls them (`boarddoor.Caller`).
        for key in self.door_people:
            if key not in seen:
                seen.add(key)
                out.append({"key": key, "name": key.capitalize()})
        for key in sorted(self.db.divan.people_keys()):
            if key not in seen:
                seen.add(key)
                out.append({"key": key, "name": key})
        return out

    async def _board_fresh(self) -> None:
        """What a board read runs first: the queue mirror, at most every
        `BOARD_MIRROR_EVERY_S`, so an agent's card moves with nothing open but
        the board; and the production requests, at most every
        `golive.READ_EVERY_S`. Neither can fail the read."""
        now = self._board_clock()
        if (self._board_mirrored_at is None
                or now - self._board_mirrored_at >= BOARD_MIRROR_EVERY_S):
            self._board_mirrored_at = now
            await self._mirrored_queue(git=False)
        await self.golive.read()

    def _board_card(self, d: dict, actor: dict, action: str) -> dict:
        """The card a request names, once `action` on it is allowed."""
        card = self.db.divan.get_card(str(d.get("item_id") or ""), agent=True)
        # An item of a product this caller may not know of is no item: said
        # before `may`, so the two refusals cannot tell a hidden one from none.
        if card is None or not divanmod.sees(actor, self.db.divan.get_project(card["project_id"]), card):
            raise Err("no_such_item", "no such item")
        if not divanmod.may(actor, action, card):
            raise Err("not_allowed", f"you may not {action} this item")
        return card

    def _board_write(self, actor: dict) -> None:
        """Count a write by `actor`, or refuse it with `rate_limited` once they
        have sent `BOARD_WRITES_PER_MIN` in the last minute. Asked after the
        rights, so what somebody may not do is `not_allowed` at any speed, and
        a refused write does not push the next one further away."""
        key, now = str(actor.get("key") or ""), self._board_clock()
        recent = [t for t in self._board_writes.get(key, []) if now - t < 60]
        if len(recent) >= BOARD_WRITES_PER_MIN:
            self._board_writes[key] = recent
            raise Err("rate_limited", "too many changes to the board in a minute; try again shortly")
        self._board_writes[key] = recent + [now]

    def _board_known(self, key: str) -> None:
        """Refuse an assignee who is not one of the people: config.people and
        the admin, exactly as written there. Not `_board_people`, which also
        lists whoever a card already names: a key nobody has is how an item
        comes to say it is the admin's."""
        if key and key not in (self._board_admin()["key"], *self.cfg.person_names(),
                               *self.door_people):
            raise Err("no_person", "nobody by that name is on this board")

    def _board_item(self, card: dict) -> dict:
        """One card as the company board draws it."""
        names = {p["key"]: p["name"] for p in self._board_people()}
        request = self.db.divan.request_state(card["id"]) if card.get("request_ref") else None
        return divanmod.item_view(card, names, request)

    async def h_board_snapshot(self, dev: Device, d: dict) -> dict:
        """The whole company board, or `{rev, same: true}` when nothing on it
        changed since the `since` the caller holds."""
        actor = self._board_actor(dev)
        await self._board_fresh()
        if isinstance(dev, boarddoor.Caller):
            # The audience is read again here, from the same config as `said`
            # below, so the view built and the revision it is stamped with are
            # one audience's: a person taken out of `board_admins` while the
            # mirror ran would otherwise be handed the admin's view as the
            # newest, and told `same` ever after.
            actor = {**actor, "admin": dev.key in self.cfg.board_admins}
        board = self.db.divan
        people = self._board_people()
        # The people are not in the board's tables, so a change in them is a
        # new revision said by hand. Not the caller: two people polling the
        # same board must not make each other's `since` stale.
        said = json.dumps([people, self.cfg.host_name, self.cfg.board_admins], sort_keys=True)
        if said != self._board_said:
            self._board_said = said
            board.touch()
        rev = board.rev
        since = d.get("since")
        if since is not None and str(since) == str(rev):
            return {"rev": rev, "same": True}
        names = {p["key"]: p["name"] for p in people}

        def build() -> dict:
            projects, cards = board.company(self.golive.projects, admin=bool(actor.get("admin")))
            states = board.request_states()
            progress = board.epic_progress()
            items = []
            for c in cards:
                if divanmod.may(actor, "read", c):
                    item = divanmod.item_view(c, names, states.get(c["id"]))
                    if item["kind"] == "epic":
                        item["progress"] = progress.get(c["id"], {"done": 0, "total": 0})
                    items.append(item)
            ids = {p["id"] for p in projects}
            return {"projects": projects, "items": items,
                    "sprints": [s for s in board.sprints() if s["project_id"] in ids],
                    "meetings": [m for m in board.meetings() if m["project_id"] in ids],
                    "open_items": [{k: o[k] for k in ("id", "project_id", "title", "state", "owner")}
                                   for p in projects if not p["hidden"]
                                   for o in board.open_items(p["id"], include_done=False)]}

        built = await asyncio.to_thread(build)
        told = tuple(p["slug"] for p in built["projects"] if not p["hidden"])
        if self._board_told.get(actor["key"]) != told:
            self._board_told[actor["key"]] = told
            log.info("the company board tells %s of: %s", actor["key"], ", ".join(told) or "no product")
        return {"rev": rev, "home": self.cfg.host_name, "you": actor,
                "admin": self._board_admin(), "people": people, **built}

    async def h_board_item_get(self, dev: Device, d: dict) -> dict:
        """One item: its description, the agent's face, the question it is
        asking, the request it is, and what happened to it."""
        actor = self._board_actor(dev)
        await self._board_fresh()
        card = self._board_card(d, actor, "read")
        board = self.db.divan
        agent = divanmod.is_agent_item(card)
        activity = await asyncio.to_thread(board.events, card["id"])
        if agent and card["ustabasi_id"]:
            # The ticket's steps, read off the queue now and never copied:
            # the queue is where they are true.
            steps = await asyncio.to_thread(ustabasimod.ticket_steps, card["ustabasi_id"])
            activity += [{"id": None, "at": step.get("at"), "kind": "step", "who": "",
                          "data": step} for step in steps]
        activity.sort(key=lambda e: (e["at"] or 0))
        recorded = board.request_state(card["id"]) if card["request_ref"] else None
        return {
            "item": self._board_item(card),
            "summary": card["summary"],
            "ticket_title": card["ticket_title"],
            "agent": ({"goal": card["agent"]["goal"],
                       "done_criteria": card["agent"]["done_criteria"]} if agent else None),
            "question": ({"text": card["agent_detail"], "since": card["agent_status_at"]}
                         if card["agent_status"] == divanmod.ASKING else None),
            "request": (self.golive.block(card, recorded) if card["request_ref"] else None),
            "activity": activity[-divanmod.MAX_ACTIVITY:],
        }

    async def h_board_item_create(self, dev: Device, d: dict) -> dict:
        """An item, for a person or for the agent. Anyone may write one down;
        one written by somebody who is not the admin lands in the Backlog
        whatever column was asked for."""
        actor = self._board_actor(dev)
        board = self.db.divan
        project = self._board_project(d, actor)
        self._board_write(actor)
        try:
            executor, assignee = divanmod.item_assignee(d.get("assignee"))
            self._board_known(assignee)
            column = str(d.get("column") or "ice_box")
            draft = {"column": column, "executor": executor, "assignee": assignee,
                     "created_by": actor["key"]}
            if not divanmod.may(actor, "create", draft):
                column = "ice_box"
            card = board.create_card(
                project["id"], title=" ".join(str(d.get("title") or "").split()),
                summary=str(d.get("summary") or ""), column=column, executor=executor,
                machine=self.cfg.host_name, assignee=assignee,
                priority=d.get("priority"), labels=d.get("labels"),
                created_by=actor["key"], ticket_title=d.get("ticket_title"),
                plan={k: d[k] for k in divanmod.PLAN_FIELDS if k in d})
        except Err:                     # a code of its own, not `bad_card`
            raise
        except ValueError as exc:
            raise Err("bad_card", str(exc))
        return {"item": self._board_item(card)}

    async def h_board_item_update(self, dev: Device, d: dict) -> dict:
        """Change an item's title, description, ticket title, assignee,
        priority or labels. Only what is sent is touched. Handed to the agent
        by anybody but the admin, it goes to the Backlog, where one they create
        for the agent lands."""
        actor = self._board_actor(dev)
        card = self._board_card(d, actor, "edit")
        self._board_write(actor)
        fields = {k: d[k] for k in ("title", "summary", "ticket_title", "assignee",
                                    "priority", "labels", *divanmod.PLAN_FIELDS) if k in d}
        try:
            if "assignee" in fields:
                _, key = divanmod.item_assignee(fields["assignee"], card["executor"])
                if key != card["assignee"]:     # who has it already may keep it
                    self._board_known(key)
            card = self.db.divan.edit_item(card["id"], actor["key"],
                                           admin=bool(actor.get("admin")), **fields)
        except Err:                     # a code of its own, not `bad_card`
            raise
        except ValueError as exc:
            raise Err("bad_card", str(exc))
        return {"item": self._board_item(card)}

    async def h_board_item_move(self, dev: Device, d: dict) -> dict:
        """Move an item to a column, at a place in it. Into In Progress on the
        agent, it is filed with the queue, by the same rule as
        `divan.card.move`: a change of column files it, putting In Progress in
        order does not. That half failing leaves the move standing and says
        why in `error`."""
        actor = self._board_actor(dev)
        card = self._board_card(d, actor, "move")
        self._board_write(actor)
        column = str(d.get("column") or "")
        try:
            card = self.db.divan.move(card["id"], column, d.get("position"),
                                      who=actor["key"])
        except (ValueError, TypeError) as exc:
            raise Err("bad_move", str(exc))
        card, error, _ = await divanmod.after_move(
            self.db.divan, card, is_allowed=self.policy.is_allowed_cwd,
            warn=log.warning, demo=_is_demo(self))
        return {"item": self._board_item(card), "error": error}

    async def h_board_comment(self, dev: Device, d: dict) -> dict:
        """A comment under an item. Anyone who can read it may say something."""
        actor = self._board_actor(dev)
        card = self._board_card(d, actor, "comment")
        text = str(d.get("text") or "").strip()[:divanmod.MAX_COMMENT]
        if not text:
            raise Err("bad_card", "a comment needs something in it")
        self._board_write(actor)
        event = self.db.divan.add_event(card["id"], "comment", actor["key"], {"text": text})
        return {"event": event}

    async def h_board_item_plan(self, dev: Device, d: dict) -> dict:
        """Put an item in a sprint or in the backlog (`sprint_id` ''), in front
        of `before` there or last: the backlog's drag. Moving it, by right."""
        actor = self._board_actor(dev)
        card = self._board_card(d, actor, "move")
        self._board_write(actor)
        before = d.get("before")
        try:
            card = self.db.divan.plan(card["id"], str(d.get("sprint_id") or ""),
                                      str(before) if before else None, who=actor["key"])
        except ValueError as exc:
            raise Err("bad_card", str(exc))
        return {"item": self._board_item(card)}

    def _board_project(self, d: dict, actor: dict) -> dict:
        project = self.db.divan.get_project(str(d.get("project_id") or ""))
        if (project is None or project["hidden"] or project["archived"]
                or not divanmod.sees(actor, project)):
            raise Err("no_such_project", "no such project")
        return project

    def _board_sprint(self, d: dict, actor: dict) -> dict:
        """The sprint a request names, once the caller may plan."""
        if not divanmod.may(actor, "plan", None):
            raise Err("not_allowed", "only the admin plans sprints")
        sprint = self.db.divan.get_sprint(str(d.get("sprint_id") or ""))
        if sprint is None:
            raise Err("no_such_sprint", "no such sprint")
        return sprint

    async def h_board_sprint_create(self, dev: Device, d: dict) -> dict:
        """A planned sprint on a product. The admin's."""
        actor = self._board_actor(dev)
        project = self._board_project(d, actor)
        if not divanmod.may(actor, "plan", None):
            raise Err("not_allowed", "only the admin plans sprints")
        self._board_write(actor)
        try:
            sprint = self.db.divan.create_sprint(project["id"], d.get("name"), d.get("goal"),
                                                 d.get("start_at"), d.get("end_at"))
        except ValueError as exc:
            raise Err("bad_sprint", str(exc))
        return {"sprint": sprint}

    async def h_board_sprint_update(self, dev: Device, d: dict) -> dict:
        """A sprint's name, goal and days: only what is sent. The admin's."""
        actor = self._board_actor(dev)
        sprint = self._board_sprint(d, actor)
        self._board_write(actor)
        try:
            sprint = self.db.divan.update_sprint(
                sprint["id"], **{k: d[k] for k in ("name", "goal", "start_at", "end_at") if k in d})
        except ValueError as exc:
            raise Err("bad_sprint", str(exc))
        return {"sprint": sprint}

    async def h_board_sprint_start(self, dev: Device, d: dict) -> dict:
        actor = self._board_actor(dev)
        sprint = self._board_sprint(d, actor)
        self._board_write(actor)
        try:
            return {"sprint": self.db.divan.start_sprint(sprint["id"])}
        except ValueError as exc:
            raise Err("bad_sprint", str(exc))

    async def h_board_sprint_complete(self, dev: Device, d: dict) -> dict:
        """Close the active sprint; what is not done goes to `to`, a planned
        sprint, or to the backlog."""
        actor = self._board_actor(dev)
        sprint = self._board_sprint(d, actor)
        self._board_write(actor)
        try:
            return {"sprint": self.db.divan.complete_sprint(sprint["id"], str(d.get("to") or ""),
                                                            who=actor["key"])}
        except ValueError as exc:
            raise Err("bad_sprint", str(exc))

    async def h_board_sprint_delete(self, dev: Device, d: dict) -> dict:
        actor = self._board_actor(dev)
        sprint = self._board_sprint(d, actor)
        self._board_write(actor)
        try:
            self.db.divan.delete_sprint(sprint["id"], who=actor["key"])
        except ValueError as exc:
            raise Err("bad_sprint", str(exc))
        return {}

    def _board_meeting(self, d: dict, actor: dict) -> dict:
        meeting = self.db.divan.get_meeting(str(d.get("meeting_id") or ""))
        if meeting is None or not divanmod.sees(actor, self.db.divan.get_project(meeting["project_id"])):
            raise Err("no_such_meeting", "no such meeting")
        if not divanmod.may(actor, "meeting", meeting):
            raise Err("not_allowed", "you may not change this meeting")
        return meeting

    def _meeting_people(self, d: dict) -> None:
        for key in d.get("attendees") or []:
            self._board_known(str(key))
        if d.get("who"):
            self._board_known(str(d["who"]))

    async def h_board_meeting_create(self, dev: Device, d: dict) -> dict:
        """A meeting on a product: anyone may write one down."""
        actor = self._board_actor(dev)
        project = self._board_project(d, actor)
        self._board_write(actor)
        self._meeting_people(d)
        try:
            meeting = self.db.divan.create_meeting(
                project["id"], actor["key"],
                **{k: d[k] for k in ("title", "at", "sprint_id", "attendees") if k in d})
        except ValueError as exc:
            raise Err("bad_meeting", str(exc))
        return {"meeting": meeting}

    async def h_board_meeting_update(self, dev: Device, d: dict) -> dict:
        actor = self._board_actor(dev)
        meeting = self._board_meeting(d, actor)
        self._board_write(actor)
        self._meeting_people(d)
        try:
            meeting = self.db.divan.update_meeting(
                meeting["id"], **{k: d[k] for k in ("title", "at", "sprint_id", "attendees") if k in d})
        except ValueError as exc:
            raise Err("bad_meeting", str(exc))
        return {"meeting": meeting}

    async def h_board_meeting_entry(self, dev: Device, d: dict) -> dict:
        """Add, change or remove one talking point or decision of a meeting."""
        actor = self._board_actor(dev)
        meeting = self._board_meeting(d, actor)
        self._board_write(actor)
        self._meeting_people(d)
        try:
            meeting = self.db.divan.meeting_entry(
                meeting["id"], str(d.get("list") or ""), str(d.get("op") or ""),
                str(d.get("entry_id") or ""), **{k: d[k] for k in ("text", "done", "who") if k in d})
        except ValueError as exc:
            raise Err("bad_meeting", str(exc))
        return {"meeting": meeting}

    async def h_board_meeting_card(self, dev: Device, d: dict) -> dict:
        """A decision of a meeting, made a card on its product: written down as
        `board.item.create` writes one (in `ice_box`), and the decision says
        which card it became."""
        actor = self._board_actor(dev)
        meeting = self._board_meeting(d, actor)
        entry = next((e for e in meeting["decisions"] if e.get("id") == d.get("entry_id")), None)
        if entry is None:
            raise Err("bad_meeting", "no such decision")
        if entry.get("item_id") and self.db.divan.get_card(entry["item_id"]):
            raise Err("bad_meeting", "this decision is a card already")
        self._board_write(actor)
        try:
            card = self.db.divan.create_card(
                meeting["project_id"], title=entry["text"], summary=entry["text"],
                column="ice_box", executor="human", machine=self.cfg.host_name,
                created_by=actor["key"], ticket_title=d.get("ticket_title"))
        except Err:
            raise
        except ValueError as exc:
            raise Err("bad_card", str(exc))
        meeting = self.db.divan.meeting_entry(meeting["id"], "decisions", "update", entry["id"],
                                              item_id=card["id"])
        return {"meeting": meeting, "item": self._board_item(card)}

    async def h_board_meeting_delete(self, dev: Device, d: dict) -> dict:
        actor = self._board_actor(dev)
        meeting = self._board_meeting(d, actor)
        self._board_write(actor)
        self.db.divan.delete_meeting(meeting["id"])
        return {}

    def _divan_people(self) -> list[dict]:
        """The people of this Divan who have one of their own to read what is
        shared with them: the admin, and everyone with a socket to the board.
        Not whoever a card names (`_board_people`)."""
        known = {self._board_admin()["key"], *self.door_people}
        return [p for p in self._board_people() if p["key"] in known]

    async def h_board_people(self, dev: Device | None, d: dict) -> dict:
        """Who can be in a meeting recorded in a panel and be sent its minutes."""
        return {"you": self._board_actor(dev)["key"], "people": self._divan_people()}

    async def h_board_minutes_share(self, dev: Device | None, d: dict) -> dict:
        """A meeting's minutes, from whoever asks, for some of the people; each
        one's Divan reads them (`h_board_minutes_inbox`)."""
        actor = self._board_actor(dev)
        to = d.get("to")
        if not isinstance(to, list) or not 0 < len(to) <= meetingmod.MAX_PEOPLE:
            raise Err("bad_minutes", "minutes are shared with a list of people")
        to = list(dict.fromkeys(str(k) for k in to))
        if actor["key"] in to:
            raise Err("bad_minutes", "minutes are not shared with the one who sends them")
        known = {p["key"] for p in self._divan_people()}
        if any(k not in known for k in to):
            raise Err("no_person", "nobody by that name has a Divan here")
        try:
            minutes = meetingmod.minutes_shape(d.get("minutes"))
        except ValueError as exc:
            raise Err("bad_minutes", str(exc))
        self._board_write(actor)
        await asyncio.to_thread(self.db.divan.share_minutes, actor["key"], to, minutes)
        log.info("minutes shared: from=%s with=%s", actor["key"], to)
        return {"shared": to}

    async def h_board_minutes_inbox(self, dev: Device | None, d: dict) -> dict:
        """The minutes shared with whoever asks, after the `since` they hold."""
        actor = self._board_actor(dev)
        since = d.get("since") or 0
        if not isinstance(since, int) or since < 0:
            raise Err("bad_request", "since is a number")
        rows = await asyncio.to_thread(self.db.divan.minutes_for, actor["key"], since)
        if not rows:
            return {"minutes": []}
        names = {p["key"]: p["name"] for p in self._board_people()}
        return {"minutes": [{"seq": r["seq"], "from": {"key": r["from"], "name": names.get(r["from"], r["from"])},
                             "minutes": r["minutes"]} for r in rows]}

    async def h_board_answer(self, dev: Device, d: dict) -> dict:
        """Answer the agent on an item whose ticket is asking: the queue's
        note, then an `answer` event. The admin's alone."""
        actor = self._board_actor(dev)
        card = self._board_card(d, actor, "answer")
        if _is_demo(self):
            raise Err("forbidden", "the ticket queue is not available in demo mode")
        text = str(d.get("text") or "").strip()
        if not text:
            raise Err("bad_card", "an answer needs something in it")
        self._board_write(actor)
        if not card["ustabasi_id"]:
            raise Err("not_asking", "this item has no ticket asking anything")
        # Asked of the queue as it is now, not as the last board read saw it:
        # a ticket answered a second ago from the wall is no longer asking.
        await self._mirrored_queue(git=False)
        card = self.db.divan.get_card(card["id"]) or card
        if card["agent_status"] != divanmod.ASKING:
            raise Err("not_asking", "the agent is not asking anything now")
        try:
            await ustabasimod.note(int(card["ustabasi_id"]), text)
        except ValueError as exc:
            raise Err("ustabasi_refused", str(exc))
        event = self.db.divan.add_event(card["id"], "answer", actor["key"], {"text": text})
        return {"item": self._board_item(self.db.divan.get_card(card["id"]) or card),
                "event": event}

    async def h_board_request_decide(self, dev: Device, d: dict) -> dict:
        """Approve or reject the production request an item is, through
        `divan-people requests`; the tool's own words when it says no."""
        actor = self._board_actor(dev)
        card = self._board_card(d, actor, "decide")
        if _is_demo(self):
            raise Err("forbidden", "production requests cannot be decided in demo mode")
        if not card["request_ref"]:
            raise Err("bad_card", "this item is not a production request")
        decision = str(d.get("decision") or "")
        if decision not in golivemod.DECISIONS:
            raise Err("bad_card", "a decision is approve or reject")
        note = " ".join(str(d.get("note") or "").split())
        if decision == "reject" and not note:
            raise Err("bad_card", "say why: the person reads the note")
        # The request as the admin was shown it (`request.digest`).
        digest = d.get("digest") or ""
        if not (isinstance(digest, str) and (not digest or golivemod.DIGEST_RE.match(digest))):
            raise Err("bad_card", "digest is the one board.item.get gave with the request")
        self._board_write(actor)
        try:
            await self.golive.decide(card["request_ref"], decision, note, digest)
        except golivemod.Refused as exc:
            raise Err("request_refused", str(exc))
        # Read straight away, so the card moves now and its activity says who
        # decided, rather than whoever's board read comes next.
        await self.golive.read(force=True, decided_by={card["request_ref"]: actor["key"]})
        return {"item": self._board_item(self.db.divan.get_card(card["id"]) or card)}

    @staticmethod
    def _quota_identity(account: acct.Account) -> str | None:
        # Labels and plan names are not identity. A verified email or the exact
        # same explicit key can prove that a new login still spends the same plan.
        if account.api_key:
            return "key:" + hashlib.sha256(account.api_key.encode()).hexdigest()
        email = account.detail.strip().casefold()
        return "email:" + email if "@" in email else None

    def _replace_account_quota(self, account_id: str, previous_identity: str | None) -> None:
        generation = self.db.quota_generation(account_id)
        same = previous_identity is not None and previous_identity == self._quota_identity(self.accounts[account_id])
        slot = self.limits.setdefault(account_id, {})
        retired = getattr(self, "_retired_limits", {})
        retired[account_id, generation] = dict(slot)
        aliases = getattr(self, "_quota_aliases", {})
        # Fresh readings still govern old providers of the same identity,
        # but their delayed reports can only update their retired snapshot.
        aliases[account_id, generation] = slot
        # Pinned providers also retain their own readings, though the pool
        # never interrupts them. No retired rows survive a daemon restart.
        owners = {(s._provider_quota_owner.split(":", 1)[1], s._provider_quota_generation)
                  for s in self.sessions.sessions.values() if s._provider_quota_owner}
        self._retired_limits = {k: v for k, v in retired.items() if k in owners}
        self._quota_aliases = {k: v for k, v in aliases.items() if k in owners}
        self.db.replace_quota(account_id, clear=not same)
        if not same:
            self.limits.pop(account_id, None)
        self._usage_asked.pop(account_id, None)

    async def _discard_staged_signins(self, account: acct.Account) -> None:
        try:
            await asyncio.to_thread(acct.discard_staged_signins, account)
        except (Err, OSError):
            # The replacement is already persisted. Leftover recovery markers
            # name the previous destination, so they cannot restore that login.
            log.exception("could not remove superseded sign-in staging for %s", account.id)

    def _credential_users(self, account: acct.Account) -> list:
        """Every chat session that runs on this sign-in, or would next."""
        live_map = getattr(getattr(self, "sessions", None), "sessions", None)
        if not live_map:
            return []
        db = getattr(self, "db", None)
        owner = f"{account.provider}:{account.id}"
        affected = []
        for live in live_map.values():
            chat = db.get_chat(live.chat_id) if db is not None else None
            if (live._provider_owner == owner or live._provider_quota_owner == owner
                    or (chat is not None and live._session_owner(chat) == owner)):
                affected.append(live)
        return affected

    REPLACING = "This sign-in is already being replaced."
    CHATS_BUSY = "Finish or stop this account's active chats before replacing its sign-in."

    @staticmethod
    def _credential_busy(affected: list) -> bool:
        """Whether anything is working on these sessions' sign-in: a turn, or
        a chat's naming, recap, review or note."""
        return any((live.is_busy() and live._wake is None)
                   or any(task is not None and not task.done() for task in
                          (live._renaming, live._recapping, live._reviewing, live._noting))
                   for live in affected)

    @asynccontextmanager
    async def _credential_write(self, account: acct.Account):
        """No CLI may write an old identity over a newly installed sign-in."""
        writing = self.__dict__.setdefault("_credential_writes", set())
        if account.id in writing:
            raise Err("busy", self.REPLACING)
        writing.add(account.id)
        affected = []
        try:
            affected = self._credential_users(account)
            if self._credential_busy(affected):
                raise Err("busy", self.CHATS_BUSY)
            for live in affected:
                async with live.lock:
                    if live.is_busy() and live._wake is None:
                        raise Err("busy", self.CHATS_BUSY)
                    await live._rebuild()
                    live.dirty = True
            yield
        finally:
            writing.discard(account.id)
            for live in affected:
                live.recheck_pool()

    async def _refresh_account_chats(self, account_id: str) -> None:
        """Keep bindings and replay each chat's own history under a fresh identity."""
        self._live_checked.pop(account_id, None)
        owner = f"{self.accounts[account_id].provider}:{account_id}"
        for chat in self.db.list_chats(include_archived=True):
            provider = chat.get("provider") or "claude"
            active = self.pool.key(chat.get("account_id"), provider) == account_id
            ids = json.loads(chat.get("session_ids") or "{}")
            cached = owner in ids
            if active or cached:
                ids.pop(owner, None)
                fields = {"session_ids": json.dumps(ids)}
                if active:
                    fields["provider_session_id"] = None
                # Bookkeeping, not news: `updated_at` stays, so the lists keep
                # their order however many chats the account is bound to.
                chat = self.db.set_sessions(chat["id"], **fields)
            live = self.sessions.peek(chat["id"])
            if live and (active or live._provider_owner == owner):
                await live.reconfigure(invalidated_owner=owner)
            if (active or cached) and not chat.get("archived"):
                await self.broadcast({"seq": None, "chat_id": chat["id"], "event": "chat.updated",
                                      "data": chat, "ts": time.time()})
                await _pace_outbox(self)
        # A newly usable fallback can release waits on other slots too. Wake
        # means ask the pool again; it never grants permission to bypass it.
        for cid, live in self.sessions.sessions.items():
            chat = self.db.get_chat(cid) or {}
            if (self._pool_on(chat) and chat.get("provider") == self.accounts[account_id].provider):
                live.recheck_pool()

    async def _release_chats(self, account_id: str) -> None:
        """Free every chat bound to this account: a running turn is interrupted,
        the CLI session is dropped and the chat moved to the best subscription
        sign-in left — a resume id from one account is meaningless under
        another. Unbound, it would fall to the computer's own account, which
        may be a key that bills per call, and that is never chosen for the
        person: with no subscription left the chat keeps the released id and
        refuses to run until one is chosen."""
        moved_to: dict[str, str | None] = {}
        for chat in self.db.list_chats(include_archived=True):
            if chat.get("account_id") != account_id:
                continue
            live = self.sessions.peek(chat["id"])
            if live and live.is_busy():
                await live.interrupt()
            await self.sessions.drop(chat["id"])
            provider = chat.get("provider") or "claude"
            if provider not in moved_to:
                to = await self._unmetered_account(provider, {account_id})
                moved_to[provider] = to or (account_id if self._default_metered(provider) else None)
            to = moved_to[provider]
            updated = self.db.set_sessions(chat["id"], account_id=to, provider_session_id=None)
            if not chat.get("archived"):
                await self.broadcast({"seq": None, "chat_id": chat["id"], "event": "chat.updated",
                                      "data": updated, "ts": time.time()})
                await _pace_outbox(self)

    async def _release_residents(self, account_id: str) -> None:
        """Rebind every resident on a deleted account to the best subscription
        sign-in left, without silently moving unattended work onto a metered key."""
        residents = getattr(getattr(self, "db", None), "residents", None)
        if residents is None:
            return
        moved_to: dict[str, str | None] = {}
        for res in residents.residents_on_account(account_id):
            provider = res.get("provider") or "claude"
            if provider not in moved_to:
                to = await self._unmetered_account(provider, {account_id})
                moved_to[provider] = to or (account_id if self._default_metered(provider) else None)
            to = moved_to[provider]
            if to != res.get("account_id"):
                residents.put_resident(res["agent_id"], account_id=to)
            if hasattr(self, "_alerts"):
                try:
                    self.resident_changed(res["agent_id"])
                except RuntimeError:
                    pass

    async def _usable_resident_account(self, res: dict) -> str | None:
        """The sign-in a resident can open on, resolving an account deleted earlier."""
        provider = res.get("provider") or "claude"
        aid = res.get("account_id")
        if not aid or aid in self.accounts:
            return aid
        to = await self._unmetered_account(provider, {aid})
        if to is None and self._default_metered(provider):
            raise Err("no_account", "Choose an account for this agent: there is no subscription sign-in to run it on.")
        residents = getattr(getattr(self, "db", None), "residents", None)
        if residents is not None:
            residents.put_resident(res["agent_id"], account_id=to)
        return to

    # ── info ───────────────────────────────────────────────────────────────
    def catalog(self) -> dict:
        if self.cfg.demo:
            # Only what a chat here can actually run.
            return {DemoProvider.name: DemoProvider.catalog()}
        cat = {name: cls.catalog() for name, cls in PROVIDERS.items()}
        for name, models in self._models.items():
            if models and name in cat:
                cat[name]["models"] = models
        # What a picker shows first, ranked here for both clients, over the list
        # that is actually sent; `models` keeps its own order, because its
        # first row is what a new chat opens on.
        for name, c in cat.items():
            c.update(strength.rank(c["models"] + c.get("older_models", []), PROVIDERS[name].strength))
        return cat

    async def catalog_async(self) -> dict:
        """The catalog, with each provider's live model list once it has arrived.

        Neither list is typed out anywhere: Codex reports its models over the
        app-server, and Claude's are read from the CLI binary the chats run. A
        fetch that fails leaves the hand-written fallback showing and is tried
        again on a later call, rather than once per daemon."""
        await self.warm_models()
        return self.catalog()

    async def warm_models(self, only: str | None = None, wait: float = 3) -> None:
        """Both live model lists, fetched side by side. Called at startup as well
        as from hello, so a chat that nobody opened a picker for still resolves
        its model the way the picker would have shown it."""
        if self.cfg.demo:
            return          # no CLI to ask, and none in the catalog
        # agy lists models only for a signed-in account.
        signed = next((a for a in self.accounts.values() if a.provider == "gemini" and a.logged_in), None)
        fetches = {"codex": codex_live_models, "claude": claude_live_models,
                   "gemini": lambda: geminimod.live_models(signed)}
        await asyncio.gather(*(self._warm_models(name, fetch, wait) for name, fetch in fetches.items()
                               if only in (None, name)))

    async def _catalog_knowing(self, provider: str, model: str | None) -> dict:
        """The tool's catalog for a model about to be checked against it.

        Right after a restart a tool's live list may not have arrived yet, and the
        fallback names only the default: on 14 Dec 2026 four tries to open a chat
        on gemini-4-neon-xhigh were refused as "not in this tool's catalog" in the
        half minute after an update. A model the catalog does not name waits for
        that list once before it is refused."""
        cat = self.catalog()[provider]
        rows = cat["models"] + cat.get("older_models", [])
        if model and not any(model in (m["id"], m.get("model_id")) for m in rows):
            await self.warm_models(provider, wait=30)
            cat = self.catalog()[provider]
        return cat

    async def _warm_models(self, name: str, fetch, wait: float = 3) -> None:
        """One provider's model fetch: at most one in flight, waited on only
        briefly, and forgotten when it comes back empty so the next call retries.

        A list that arrived is kept for MODELS_TTL_S and then fetched again. The
        CLIs on this machine update themselves on a schedule, so a list read once
        per daemon lifetime would go stale under a daemon that runs for weeks —
        which is the whole failure this reading-from-the-CLI was meant to end."""
        fresh = time.time() - self._models_at.get(name, 0.0) < MODELS_TTL_S
        if self._models.get(name) and fresh:
            return
        task = self._model_tasks.get(name)
        if task is None:
            task = self._model_tasks[name] = asyncio.create_task(fetch())
        if not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=wait)
            except Exception:
                pass
        if not task.done():
            return
        try:
            models = task.result()
        except Exception:
            models = None
        self._model_tasks.pop(name, None)
        if models:
            self._models[name] = models
            self._models_at[name] = time.time()

    async def host_info_async(self) -> dict:
        """`host_info` for async code. The first call after a start or an
        install asks each CLI its version, a subprocess apiece: that runs in a
        thread, so the event loop answers the phone's pings meanwhile."""
        if self._versions is None and not self.cfg.demo:
            versions = {p: await tools.version_async(p) for p in PROVIDERS}
            if self._versions is None:
                self._versions = versions
        return self.host_info()

    def host_info(self) -> dict:
        # `terminal` below is the file's answer, not one read at startup.
        self.cfg.refresh_tunnel()
        if self._versions is None:
            # A demo machine starts no CLI, not even to ask its version — the
            # SDK carries a claude binary of its own that would answer.
            self._versions = ({p: None for p in PROVIDERS} if self.cfg.demo
                              else {p: tools.version(p) for p in PROVIDERS})
        return {
            "name": self.cfg.host_name, "os": platform.system(), "os_version": _os_version(),
            "daemon_version": __version__, "uptime_s": int(time.time() - self.started),
            # The version above is a constant that ships with the package and
            # says the same thing on every computer. These are what is actually
            # running here: a commit, and a version counted from the last tag.
            "revision": self.updater.state.get("local"),
            "release": self.updater.state.get("release"),
            "started_at": self.started, "restarts": self.restarts,
            "draining": bool(self.draining),
            "last_update": self.updater.state.get("last_update"),
            "update": {**{k: self.updater.state.get(k) for k in
                          ("behind", "ahead", "auto", "repo", "error", "checked_at",
                           "web", "latest")},
                       "restart_owed": _update_restart_owed(self),
                       "running_commit": _running_commit(self)},
            "screen": {**screenmod.available(), "enabled": self.cfg.remote_control and not _is_demo(self)},
            # Whether `term.*` is answered here (config.toml's `terminal`).
            "terminal": self.cfg.terminal and not _is_demo(self),
            # Hours a chat may be quiet before it is archived; 0 is off.
            "auto_archive_h": self.cfg.auto_archive_h,
            # Who the empty chat greets by name (config.toml `owner_name`).
            "owner_name": self.cfg.owner_name.strip(),
            # Where `board.*` is answered from: this daemon's own board, or the
            # company's on the admin's daemon (config.toml `board_home`).
            "board": "relay" if self.cfg.board_home else "home",
            # The language a client opens in when its person picked none
            # (config.toml `default_lang`); null, it follows the device.
            "default_lang": self.cfg.default_lang if self.cfg.default_lang in DEVICE_LANGS else None,
            "active_sessions": self.sessions.active_count(),
            "connected_devices": len(self.clients),
            "total_chats": (totals := self.db.chat_totals() if hasattr(getattr(self, "db", None), "chat_totals") else (0, 0.0))[0],
            "total_cost_usd": totals[1],
            "lan": list(self.lan_addrs),
            "versions": self._versions, "roots": self.cfg.allowed_roots,
            # Where a new chat opens when nothing more specific was chosen —
            # what both clients send, and what chat.create uses without one.
            # `default_cwd_chosen` is whether somebody set it in settings.
            "default_cwd": self.new_chat_cwd(),
            "default_cwd_chosen": bool(self.cfg.default_cwd),
            # Never the import itself: host_info runs on the loop on every
            # connect. False until learn_transcription has the answer.
            "transcription": bool(transcribe_known()),
            # The realtime call (`/talk`): true only where it was switched on
            # (`talk = true`) and can run; anything else hides its button.
            "talk": self.cfg.talk and talk_can_run(self.cfg.talk_engine),
            # For a phone from before it: that app draws its old call button
            # unless told `call: false`, and the old call is gone.
            "call": False,
            "npm": tools.npm_available(),
            # On AC or battery, and how full (`pmset -g batt`): what a computer
            # handing it a ticket asks first (`divan ticket forward`). Null
            # where there is no such reading.
            "power": _power(),
            # Every device is told, every time it asks and every time it
            # changes. A computer that can be driven from a pocket does not get
            # to be discreet about it.
        }

    async def reaper(self) -> None:
        # Started here because it starts with the daemon: Starlette 1.x has no
        # on_startup, and the office has to be listening before anybody looks.
        await self._start_office()
        self._warm_talk()
        await self._keep_secret_values()
        while True:
            await asyncio.sleep(60)
            await self._start_office()
            self._warm_talk()
            await self._keep_secret_values()
            try:
                await self.sessions.reap_idle()
            except Exception as exc:
                log.warning("reaper: %s", exc)
            try:
                await self.sessions.settle_stale()
            except Exception as exc:
                log.warning("stale chat status: %s", exc)
            try:
                await self.archive_quiet()
            except Exception as exc:
                log.warning("auto-archive: %s", exc)
            try:
                await self.drop_empty()
            except Exception as exc:
                log.warning("empty chats: %s", exc)
            try:
                await self.signin_countdown()
            except Exception as exc:
                log.warning("sign-in countdown: %s", exc)
            try:
                self.arm_digest()
            except Exception as exc:
                log.warning("memory digest: %s", exc)
            if (_update_restart_owed(self) and not self.draining
                    and not getattr(self, "restart_requested", asyncio.Event()).is_set()
                    and not self.sessions.pending() and not transcribe_busy()):
                self.begin_restart("update")
            # Its own task: a curator pass can take minutes, and the reaper's
            # other chores do not wait for it.
            if self._hermes_upkeep is None or self._hermes_upkeep.done():
                self._hermes_upkeep = asyncio.create_task(self.hermes_upkeep())

    def _warm_talk(self) -> None:
        """The talk engine loaded before anybody taps the mic (`talk_resident`):
        its own task, because a start that loads models takes seconds."""
        task = getattr(self, "_talk_warm", None)
        if task is not None and not task.done():
            return

        async def warm() -> None:
            try:
                did = await self.talk.warm()
                if did in ("started",):
                    log.info("talk engine: started to keep the speech model warm")
            except Exception as exc:
                log.warning("talk engine warm-up: %s", exc)
        self._talk_warm = asyncio.create_task(warm())

    async def _keep_secret_values(self) -> None:
        """Follow `sudo_secret` (askpass.py) and read the watched keychain items
        again when it is time (secret_values.py), off the loop. The first time,
        the items chats shared before this start are watched again: the
        watched set lives in memory only, and a share outlives a restart."""
        try:
            self.cfg.refresh_tunnel()
            await asyncio.to_thread(askpass.configure, self.cfg)
            if not self._shares_seeded:
                shared = await asyncio.to_thread(self.db.shared_services, secret_values.MAX_WATCHED)
                secret_values.seed(shared)
                self._shares_seeded = True
                if shared:
                    log.info("secret values: %d shared keychain item(s) watched again", len(shared))
            if secret_values.due():
                await asyncio.to_thread(secret_values.refresh)
        except Exception as exc:
            log.warning("secret values: %s", type(exc).__name__)

    async def hermes_upkeep(self) -> None:
        """Hermes Agent's own upkeep, once an hour: the chats taken into its
        session store (`hermes.sync_sessions`), then its curator, asked for as
        `hermes serve` asks for it: never while a turn runs, and with the time
        since anything last happened in a chat as its idle time. Hermes
        decides whether a pass is due (`hermes.upkeep`)."""
        try:
            mono = time.monotonic()
            sync = mono - self._hermes_upkeep_at >= hermes.UPKEEP_EVERY_S
            curate = mono - self._hermes_curator_at >= hermes.UPKEEP_EVERY_S
            if not (sync or curate):
                return
            # Only where this app's Hermes is in use (archived chats count: a
            # long quiet spell is when the curator is due): a person with
            # Hermes Agent of their own and no Hermes chat here keeps theirs.
            chats = self.db.list_chats(include_archived=True)
            if hermes.launcher() is None or not any(hermes.is_agent(c.get("agent_id")) for c in chats):
                self._hermes_upkeep_at = self._hermes_curator_at = mono
                return
            busy = {cid for cid, s in self.sessions.sessions.items() if s.is_busy()}
            if sync:
                # The chats into Hermes's session store, for its session
                # search; a chat in the middle of a turn waits for the next hour.
                self._hermes_upkeep_at = mono
                n = await asyncio.to_thread(hermes.sync_sessions, chats, self._hermes_home, busy)
                if n:
                    log.info("hermes: %d chat session(s) taken into Hermes's session store", n)
            # The curator never while a turn runs, as `hermes serve` does it:
            # asked again at the next tick rather than the next hour.
            if curate and not busy:
                self._hermes_curator_at = mono
                last = self.db.last_event_ts()
                idle = time.time() - last if last else 10 ** 9
                out = await asyncio.to_thread(hermes.upkeep, idle)
                if out and (out.get("ran") or out.get("why")):
                    log.info("hermes upkeep: %s", out)
        except Exception as exc:
            log.warning("hermes upkeep: %s", exc)

    def arm_digest(self) -> dict | None:
        """The nightly memory digest as a routine of the scheduler
        (`agent_memory.arm`): on the sign-in of the newest chat, at the time
        the config says, and only with Hermes Agent installed."""
        last = {} if self.db.residents.resident(agent_memory.DIGEST_ID) else (
            next(iter(self.db.list_chats()), None) or {})
        return agent_memory.arm(self.db.residents, None if self.cfg.demo else self.cfg.memory_digest,
                                hermes.launcher() is not None, last.get("provider") or "claude",
                                last.get("account_id"), self.new_chat_cwd())

    def _hermes_home(self, provider: str, account_id: str | None) -> str | None:
        """The home of the sign-in a chat's session ran on (raises for one that
        is gone)."""
        return self._resolve_account_home({"provider": provider, "account_id": account_id})[0]

    async def archive_quiet(self, now: float | None = None) -> list[dict]:
        """Archive the chats that have been quiet longer than `auto_archive_h`.

        Done here and not on the phone so that every client agrees: each one
        hears `chat.updated` with `archived` set and drops the chat from its
        list. A chat whose session is still busy is skipped even if the row
        says idle — the row is written a moment after the turn starts.
        """
        hours = float(self.cfg.auto_archive_h or 0)
        if hours <= 0:
            return []
        busy = {cid for cid, s in self.sessions.sessions.items() if s.is_busy()}
        before = (time.time() if now is None else now) - hours * 3600
        chats = self.db.archive_stale(before, busy)
        for chat in chats:
            await self.broadcast({"seq": None, "chat_id": chat["id"], "event": "chat.updated",
                                  "data": chat, "ts": time.time()})
        if chats:
            log.info("auto-archived %d chat(s) quiet for over %gh", len(chats), hours)
        return chats

    # How long a chat may sit with nothing written in it before it is deleted.
    # The lists hide it at once (`chat-list.ts`, `isEmpty`); this is only how
    # long the person may stay on the empty screen before sending the first line.
    EMPTY_CHAT_S = 3600

    async def drop_empty(self, now: float | None = None) -> list[str]:
        """Delete the chats nobody wrote in, an hour after they were opened.

        Since 5 Nov 2026 an empty chat is not kept. Deleted the way
        `chat.delete` does it, so every client hears `chat.deleted`.
        """
        busy = {cid for cid, s in self.sessions.sessions.items() if s.is_busy()}
        before = (time.time() if now is None else now) - self.EMPTY_CHAT_S
        ids = self.db.empty_chats(before, busy)
        for cid in ids:
            await self.h_chat_delete(None, {"chat_id": cid})
        if ids:
            log.info("deleted %d empty chat(s)", len(ids))
        return ids

    # The longest a person can ask for: a year. Anything past it is a typo.
    AUTO_ARCHIVE_MAX_H = 24 * 365

    # ── resident agents ─────────────────────────────────────────────────────
    # The protocol half of `residents.py`: an agent's home chat, its routines
    # and runs, and what it is doing now. See docs/RESIDENTS.md.

    def _resident_err(self, exc: "residentsmod.ResidentError") -> Err:
        return Err(exc.code, str(exc))

    def _not_from_a_run(self, d: dict) -> None:
        """A routine's run neither makes nor changes routines, whichever agent
        or chat it names: `from_chat` is the chat the command ran in."""
        for key in ("from_chat", "chat_id"):
            chat = self.db.get_chat(str(d[key])) if d.get(key) else None
            if chat and chat.get("background"):
                raise Err("background_chat", "a routine's run does not make or change routines")

    def _settling_in(self, d: dict) -> dict | None:
        """The agent whose settling-in run this request comes from. None for
        any other chat, and for a run that names another agent."""
        if not d.get("chat_id") or d.get("agent_id"):
            return None
        key = next((a for a, c in self.db.residents.settling().items() if c == d["chat_id"]), None)
        return self.db.residents.resident(key) if key else None

    async def _resident_for(self, d: dict, create: bool = False) -> dict:
        """The resident a request is about: by `agent_id`, or by `chat_id` —
        the chat an agent is talking in, which becomes its home when it has
        none. A routine's own run never makes routines."""
        store = self.db.residents
        if d.get("chat_id"):
            chat = self.db.get_chat(str(d["chat_id"]))
            if chat is None:
                raise Err("no_chat", "no such chat")
            if chat.get("background"):
                raise Err("background_chat", "a routine's run does not make or change routines")
            # A chat with no agent is its own resident: two such chats in two
            # projects are not one agent, and each hears from its own routines.
            key = chat.get("agent_id") or f"chat:{chat['id']}"
            res = store.resident(key)
            home = self.db.get_chat(res["home_chat_id"]) if res and res.get("home_chat_id") else None
            if res is None or home is None or home.get("background"):
                if not create and res is None:
                    raise Err("no_resident", "this agent has no routines yet")
                res = store.put_resident(
                    key, home_chat_id=chat["id"], provider=chat["provider"],
                    account_id=chat.get("account_id"), model=chat.get("model"),
                    effort=chat.get("effort"), cwd=chat.get("cwd"),
                    perm_mode=_stricter_perm_mode(
                        self, chat["provider"], (res or {}).get("perm_mode"), chat.get("perm_mode"))
                    or chat.get("perm_mode"))
                if not _agentless(key):
                    self.db.update_chat(chat["id"], pinned=1, title_by="user")
                log.info("agent %s lives in chat %s from now on", key, chat["id"])
            return res
        key = str(d.get("agent_id") or "")
        if not key:
            raise Err("no_resident", "say which agent, or which chat")
        res = store.resident(key)
        if res is None:
            if not create:
                raise Err("no_resident", "this agent has no routines yet")
            res = store.put_resident(key, provider=d.get("provider") or "claude",
                                     account_id=d.get("account_id"),
                                     perm_mode=d.get("perm_mode"))
        return res

    async def resident_home(self, res: dict) -> str:
        """The agent's home chat, opened the first time it is needed."""
        cid = res.get("home_chat_id")
        chat = self.db.get_chat(cid) if cid else None
        if chat is not None and not chat.get("background"):
            return cid
        key = res["agent_id"]
        provider = res.get("provider") or "claude"
        account_id = await self._usable_resident_account(res)
        label = key
        try:
            found = agents.find(key, self._account(account_id, provider).home, res.get("cwd"))
            label = (found or {}).get("label") or ("Routines" if _agentless(key) else key.split(":", 1)[-1])
        except Exception:
            pass
        if key == agent_memory.DIGEST_ID:
            # Where a digest that failed says so: a plain chat, never one
            # given every agent's memory to write.
            label = agent_memory.DIGEST_TITLE
        perm_mode = _stricter_perm_mode(self, provider, res.get("perm_mode"), (chat or {}).get("perm_mode"))
        spec = {"provider": provider, "title": label, "model": res.get("model"),
                "effort": res.get("effort"), "cwd": res.get("cwd"), "account_id": account_id,
                "perm_mode": perm_mode}
        if not _agentless(key) and key != agent_memory.DIGEST_ID:
            spec["agent_id"] = key
        chat = await self.open_as_agent(spec)
        # Named after its agent for good: the chat is the agent's, whatever it talks about.
        if not _agentless(key):
            self.db.update_chat(chat["id"], pinned=1, title_by="user")
        # The resident's own model and effort stay; the chat's only fill a gap.
        self.db.residents.put_resident(key, home_chat_id=chat["id"], provider=chat["provider"],
                                       account_id=chat.get("account_id"),
                                       model=res.get("model") or chat.get("model"),
                                       effort=res.get("effort") or chat.get("effort"),
                                       cwd=chat.get("cwd"),
                                       perm_mode=res.get("perm_mode") or chat.get("perm_mode"))
        log.info("opened home chat %s for agent %s", chat["id"], key)
        return chat["id"]

    async def open_as_agent(self, spec: dict) -> dict:
        """`chat.create` for a resident's home or run. A chat may carry an agent
        its account cannot find (an agent installed on another sign-in): such a
        chat runs without the agent's prompt, and so does its routine, rather
        than not at all."""
        spec = {k: v for k, v in spec.items() if v}
        provider = spec.get("provider", "claude")
        cat = self.catalog().get("demo" if _is_demo(self) else provider)
        if cat is None:
            raise Err("unknown_provider", "unknown tool")
        if not spec.get("model") or not any(spec["model"] in (m["id"], m.get("model_id")) for m in cat["models"]):
            spec["model"] = cat["models"][0]["id"]
        spec["effort"] = model_effort(cat, spec["model"], spec.get("effort"))
        if spec.get("perm_mode") and spec["perm_mode"] not in cat["perm_modes"]:
            spec["perm_mode"] = _mapped_perm_mode(self, provider, spec["perm_mode"], list(cat["perm_modes"]))
        try:
            return await self.h_chat_create(None, spec)
        except Err as exc:
            if exc.code != "no_agent" or "agent_id" not in spec:
                raise
            log.warning("agent %s is not on account %s; opening its chat without it",
                        spec["agent_id"], spec.get("account_id") or "default")
            return await self.h_chat_create(None, {k: v for k, v in spec.items() if k != "agent_id"})

    def _resident_home_dir(self, res: dict) -> str | None:
        aid = res.get("account_id")
        if aid and aid not in self.accounts:
            return None
        return self._account(aid, res.get("provider") or "claude").home

    def _resident_row(self, res: dict) -> dict:
        n = sum(1 for r in self.db.residents.routines(res["agent_id"])
                if r["enabled"] and r["created_by"] not in residentsmod.HIDDEN)
        home = self.db.get_chat(res["home_chat_id"]) if res.get("home_chat_id") else None
        if home is not None and home.get("background"):
            home = None
        look: dict = {}
        if not _agentless(res["agent_id"]):
            try:
                found = agents.find(res["agent_id"], self._resident_home_dir(res), res.get("cwd")) or {}
            except Exception:
                found = {}
            look = {k: found.get(k) for k in ("label", "description", "about_id", "character", "color", "glyph")}
        # The roster's own choice, for an agent whose file is not ours.
        for k in ("label", "character"):
            if res.get(k):
                look[k] = res[k]
        if not look.get("label"):
            look["label"] = (home or {}).get("title") or (res["agent_id"] or "").split(":", 1)[-1]
        # A home that is gone is no home: a screen that opened the id held
        # would open a chat that is not there. `resident.home` opens a new one.
        return {**residentsmod.public(res), **look, "routines": n,
                "home_chat_id": home["id"] if home is not None else None,
                # Deciding on its own routines right now.
                "settling": res["agent_id"] in self.db.residents.settling(),
                "last": (home or {}).get("last_preview") or "",
                "presence": self._presence.get(res["agent_id"]) or self._presence_of(res)}

    def _resident_agent(self, agent_id: str) -> tuple[dict, str | None]:
        """The resident, and the agents folder its definition is looked up from:
        the sign-in's, which also reads this app's own (`agents._dirs`)."""
        res = self.db.residents.resident(agent_id)
        if res is None:
            raise Err("no_resident", "no such agent")
        return res, self._resident_home_dir(res)

    async def h_agent_get(self, dev: Device, d: dict) -> dict:
        """`{agent_id}` -> `{agent_id, label, description, character, color, persona, editable}`:
        what an agent's sheet edits."""
        res, home = self._resident_agent(str(d.get("agent_id") or ""))
        a = agents.find(res["agent_id"], home, res.get("cwd")) if not _agentless(res["agent_id"]) else None
        if not a:
            return {"agent_id": res["agent_id"], "editable": False}
        own = (not Path(a["path"]).is_symlink()
               and Path(a["path"]).parent.resolve() == agents.PANEL_AGENTS.resolve())
        return {"agent_id": res["agent_id"], "label": res.get("label") or a.get("label"),
                "description": a.get("description"),
                "character": res.get("character") or a.get("character"), "color": a.get("color"),
                "persona": agents.persona_of(a["path"]) if own else "", "editable": own}

    async def h_agent_update(self, dev: Device, d: dict) -> dict:
        """`{agent_id, label?, description?, character?, color?, persona?}` -> the resident row.
        Only an agent made here; its home chat takes the new definition on its next turn."""
        res, home = self._resident_agent(str(d.get("agent_id") or ""))
        found = agents.find(res["agent_id"], home, None) if not _agentless(res["agent_id"]) else None
        if not found and not _agentless(res["agent_id"]):
            raise Err("no_agent", "that agent is not on this computer")
        if not found or Path(found["path"]).parent.resolve() != agents.PANEL_AGENTS.resolve():
            # Not made here (or a chat with no agent): its definition stays as
            # it is; its name and look on the roster are the roster's.
            if any(d.get(k) is not None for k in ("description", "persona", "color")):
                raise Err("agent_not_yours", "only the name and look of an agent not made here are changed")
            if d.get("character") and not agent_art.has(d["character"]):
                raise Err("bad_agent", "unknown character")
            if d.get("character"):
                self._free_character(d["character"], besides=res["agent_id"])
            fields = {k: agents._one_line(d[k])[:40] for k in ("label", "character") if d.get(k)}
            res = self.db.residents.put_resident(res["agent_id"], **fields)
            self.resident_changed(res["agent_id"])
            return {"resident": self._resident_row(res)}
        if d.get("character"):
            self._free_character(d["character"], besides=res["agent_id"])
        await asyncio.to_thread(agents.update_own, home, res["agent_id"], d.get("label"), d.get("description"),
                                d.get("character"), d.get("color"), d.get("persona"))
        if d.get("character"):
            # The look is the definition's now: the roster's own earlier choice
            # would otherwise go on hiding it.
            self.db.residents.put_resident(res["agent_id"], character=None)
        if res.get("home_chat_id") and (s := self.sessions.peek(res["home_chat_id"])):
            await s.reconfigure()
        self.resident_changed(res["agent_id"])
        return {"resident": self._resident_row(self.db.residents.resident(res["agent_id"]))}

    async def h_agent_remove_resident(self, dev: Device, d: dict) -> dict:
        """`{agent_id}` -> `{removed}`: an agent off the roster, with its routines.
        A panel-made agent's definition goes too; its home chat stays, as a chat,
        so nothing said there is lost."""
        res, home = self._resident_agent(str(d.get("agent_id") or ""))
        for r in self.db.residents.routines(res["agent_id"]):
            self.db.residents.remove_routine(r["id"])
        found = agents.find(res["agent_id"], home, None) if not _agentless(res["agent_id"]) else None
        if (found and found["id"] == res["agent_id"]
                and Path(found["path"]).parent.resolve() == agents.PANEL_AGENTS.resolve()):
            Path(found["path"]).unlink(missing_ok=True)
        if res.get("home_chat_id") and self.db.get_chat(res["home_chat_id"]):
            chat = self.db.update_chat(res["home_chat_id"], pinned=0)
            await self.broadcast({"seq": None, "chat_id": chat["id"], "event": "chat.updated", "data": chat, "ts": time.time()})
        self.db.residents.drop_resident(res["agent_id"])
        self._presence.pop(res["agent_id"], None)
        log.info("agent %s taken off the roster by %s", res["agent_id"], dev.name if dev else "-")
        self.resident_changed(res["agent_id"])
        return {"removed": True}

    async def h_agent_create(self, dev: Device, d: dict) -> dict:
        """`{name, label?, description?, character?, color?, prompt, proactivity?,
        quiet_hours?, provider?, account_id?, cwd?}` -> `{resident, chat_id}`.

        A new agent, as a person makes one on the panel: its definition is
        written into the folder of the sign-in its home chat will run on, so
        the chat finds it, and it becomes a resident with a home at once."""
        provider = d.get("provider") or "claude"
        if provider not in PROVIDERS:
            raise Err("unknown_provider", "unknown tool")
        # Checked before anything is written: a folder its home chat could not
        # open would leave an agent on disk with no home.
        if d.get("cwd") and (err := self.policy.cwd_error(str(d["cwd"]))):
            raise Err(err, "that folder cannot be opened")
        account_id = d.get("account_id") or None
        if not account_id and not self.cfg.demo:
            account_id = await self._live_account({"provider": provider, "account_id": None}) or None
            if not account_id and self._default_metered(provider):
                # Nobody chose this computer's own key for the agent.
                account_id = await self._unmetered_account(provider)
                if not account_id:
                    raise Err("no_account", "Choose an account for this agent: there is no subscription sign-in to run it on.")
        quiet = None
        if d.get("quiet_hours"):
            try:
                quiet = residentsmod.parse_quiet(d["quiet_hours"])
            except residentsmod.ResidentError as exc:
                raise self._resident_err(exc)
        # Into the panel's own agents folder, which every sign-in reads
        # (agents._dirs): the agent outlives a change of account.
        home = None
        name = str(d.get("name") or d.get("label") or "")
        stem = agents._slug(name)
        # A resident of that id already lives here (an agent removed from disk
        # but still on the roster): never this one's home and routines.
        if stem and self.db.residents.resident(f"user:{stem}"):
            raise Err("agent_exists", "an agent with that name is already here")
        persona = str(d.get("prompt") or "").strip()
        label = str(d.get("label") or name).strip()
        prompt = (agents.PERSONA_LEAD.format(label=label) + "\n\n"
                  + (persona or "Help the owner with whatever they bring to you.")).strip()
        # One at a time: two made at once must not both take the last free look.
        async with self._creating:
            character = self._free_character(d.get("character"))
            a = await asyncio.to_thread(agents.write_own, home, name, label, str(d.get("description") or ""),
                                        character, d.get("color"), prompt)
        res = self.db.residents.put_resident(
            a["id"], provider=provider, account_id=account_id,
            cwd=d.get("cwd") or self.new_chat_cwd(),
            proactivity=d.get("proactivity") if d.get("proactivity") in residentsmod.PROACTIVITY else "normal",
            **({"quiet_start": quiet[0], "quiet_end": quiet[1]} if quiet else {}))
        try:
            cid = await self.resident_home(res)
        except Exception:
            # No home, no agent: nothing half made stays behind to be refused
            # as a duplicate on the next try.
            self.db.residents.drop_resident(a["id"])
            Path(a["path"]).unlink(missing_ok=True)
            raise
        log.info("agent %s made on %s by %s, home %s", a["id"], account_id or "default",
                 dev.name if dev else "-", cid)
        try:
            self.residents.tick()           # settles in at once, while its owner is there
        except Exception:
            log.exception("agent %s: the first tick failed", a["id"])
        self.resident_changed(a["id"])
        return {"resident": self._resident_row(self.db.residents.resident(a["id"])), "chat_id": cid}

    def _drawn_as(self, res: dict) -> str | None:
        """The character a resident is drawn as: the roster's own choice, else
        its definition's."""
        if res.get("character"):
            return res["character"]
        if _agentless(res["agent_id"]):
            return None
        try:
            found = agents.find(res["agent_id"], self._resident_home_dir(res), res.get("cwd")) or {}
        except Exception:
            found = {}
        return found.get("character")

    def _defined(self, res: dict) -> bool:
        try:
            return bool(agents.find(res["agent_id"], self._resident_home_dir(res), res.get("cwd")))
        except Exception:
            return False

    def _characters_taken(self, besides: str | None = None) -> dict[str, str]:
        """character -> the resident drawn as it, every resident but `besides`."""
        out: dict[str, str] = {}
        for r in self.db.residents.residents():
            if r["agent_id"] != besides and (c := self._drawn_as(r)):
                out.setdefault(c, r["agent_id"])
        return out

    def _distinct_characters(self) -> None:
        """No two agents look alike: one with no character, or with one an
        earlier agent already has, is given the first free one. Oldest first,
        so the agent that had a look keeps it."""
        seen: set[str] = set()
        looks = agent_art.ids()
        for r in self.db.residents.residents():
            if not r["agent_id"]:
                continue                    # nobody's row: no look to give
            c = self._drawn_as(r)
            if c and c not in seen:
                seen.add(c)
                continue
            if not c and not r.get("character") and not _agentless(r["agent_id"]) and not self._defined(r):
                # Its definition could not be read just now (a sign-in away):
                # not a reason to give it a look for good.
                continue
            free = next((x for x in looks if x not in seen), None)
            if free is None:
                return                      # more agents than characters
            self.db.residents.put_resident(r["agent_id"], character=free)
            seen.add(free)

    def _free_character(self, wanted: str | None, besides: str | None = None) -> str:
        taken = self._characters_taken(besides)
        if wanted:
            if wanted in taken:
                raise Err("character_taken", "another agent already looks like that")
            return wanted
        free = next((x for x in agent_art.ids() if x not in taken), None)
        if free is None:
            raise Err("character_taken", "every character is taken")
        return free

    async def h_agent_looks(self, dev: Device, d: dict) -> dict:
        """`{}` -> `{version, looks}`: every look an agent can be drawn as, the
        defaults with this computer's own pack over them (agent_art.py)."""
        return await asyncio.to_thread(agent_art.catalogue)

    async def h_resident_list(self, dev: Device, d: dict) -> dict:
        # Agent files are read for every row: off the loop.
        def rows() -> list[dict]:
            self._distinct_characters()
            # Routines set from a plain chat are not an agent: no roster row.
            return [self._resident_row(r) for r in self.db.residents.residents()
                    if not _agentless(r["agent_id"])]
        return {"residents": await asyncio.to_thread(rows)}

    async def h_resident_home(self, dev: Device, d: dict) -> dict:
        """`{agent_id, account_id?, provider?}` -> `{resident, chat_id}`: the
        agent's home chat, made a resident and given one if it had neither."""
        res = await self._resident_for(d, create=d.get("create", True) is not False)
        had = res.get("home_chat_id")
        cid = await self.resident_home(res)
        if cid != had:
            self.resident_changed(res["agent_id"])
        self._presence_soon()
        return {"resident": self._resident_row(self.db.residents.resident(res["agent_id"])), "chat_id": cid}

    async def h_resident_set(self, dev: Device, d: dict) -> dict:
        """`{agent_id | chat_id, proactivity?, quiet_hours?, paused?, model?, effort?}`."""
        self._not_from_a_run(d)
        res = await self._resident_for(d, create=True)
        fields: dict = {}
        if d.get("proactivity") is not None:
            if d["proactivity"] not in residentsmod.PROACTIVITY:
                raise Err("bad_proactivity", "proactivity is one of " + ", ".join(residentsmod.PROACTIVITY))
            fields["proactivity"] = d["proactivity"]
        if "quiet_hours" in d:
            try:
                fields["quiet_start"], fields["quiet_end"] = residentsmod.parse_quiet(d["quiet_hours"])
            except residentsmod.ResidentError as exc:
                raise self._resident_err(exc)
        if d.get("paused") is not None:
            fields["paused"] = 1 if d["paused"] else 0
        if "model" in d or "effort" in d:
            fields.update(self._resident_model(res, d))
        res = self.db.residents.put_resident(res["agent_id"], **fields)
        self.resident_changed(res["agent_id"])
        return {"resident": self._resident_row(res)}

    def _resident_model(self, res: dict, d: dict) -> dict:
        """The model and effort a resident's runs open with, checked against
        the catalog `chat.create` uses. An empty value clears it: the run then
        opens on the tool's default."""
        cat = self.catalog().get(res.get("provider") or "claude")
        if cat is None:
            raise Err("unknown_provider", "unknown tool")
        out: dict = {}
        model = res.get("model")
        if "model" in d:
            model = d["model"] or None
            if model:
                model_effort(cat, model, None, strict=True)
            out["model"] = model
        effort = res.get("effort")
        if "effort" in d:
            effort = d["effort"] or None
            if effort:
                model_effort(cat, model or cat["models"][0]["id"], effort, strict=True)
            out["effort"] = effort
        elif model and effort and model_effort(cat, model, effort) != effort:
            # A new model that has no such effort would refuse every run.
            out["effort"] = None
        return out

    async def h_routine_list(self, dev: Device, d: dict) -> dict:
        """`{agent_id? | chat_id?}` -> `{routines, runs}`: every routine (of one
        agent when named) and the newest runs, each run with its routine's title."""
        agent = None
        if d.get("agent_id") or d.get("chat_id"):
            agent = (await self._resident_for(d))["agent_id"]
        routines = [r for r in self.db.residents.routines(agent) if r["created_by"] not in residentsmod.HIDDEN]
        runs = self._titled(self.db.residents.runs(agent_id=agent, limit=int(d.get("limit") or 20),
                                                   own=agent is not None))
        out = []
        for r in routines:
            row = residentsmod.routine_public(r)
            res = self.db.residents.resident(r["agent_id"]) or {}
            row["held"], row["next_effective"] = residentsmod.held(r, res)
            out.append(row)
        return {"routines": out, "runs": runs}

    def _titled(self, runs: list[dict]) -> list[dict]:
        of = {r["id"]: r for r in self.db.residents.routines()}
        return [{**r, **{k: (of.get(r["routine_id"]) or {}).get(k) for k in ("title", "created_by")}} for r in runs]

    async def h_routine_add(self, dev: Device, d: dict) -> dict:
        """`{chat_id | agent_id, title, prompt, schedule, kind?, model?, gate?, max_minutes?}` -> the routine."""
        if _is_demo(self) and str(d.get("gate") or "").strip():
            raise Err("forbidden", "gate commands are not available in demo mode")
        # The one run that may: the agent settling in, for itself.
        own = self._settling_in(d)
        if own is None:
            self._not_from_a_run(d)
        res = own or await self._resident_for(d, create=True)
        asking = self.db.get_chat(str(d["chat_id"])) if d.get("chat_id") else None
        home = self.db.get_chat(res["home_chat_id"]) if res.get("home_chat_id") else None
        perm_mode = _stricter_perm_mode(
            self,
            res.get("provider") or "claude",
            (asking or {}).get("perm_mode"), res.get("perm_mode"), (home or {}).get("perm_mode"))
        who = "self" if own else "agent" if dev is not None and dev.name == "cli" else "person"
        try:
            r = self.residents.add(res["agent_id"], d.get("title"), d.get("prompt"), d.get("schedule"),
                                   kind=d.get("kind") or "check", model=d.get("model"),
                                   cwd=(asking or {}).get("cwd") or d.get("cwd"),
                                   gate=d.get("gate"), max_minutes=d.get("max_minutes"),
                                   created_by=who, perm_mode=perm_mode)
        except residentsmod.ResidentError as exc:
            raise self._resident_err(exc)
        log.info("routine %s (%s, %s) added for %s", r["id"], r["title"], r["schedule"], res["agent_id"])
        return residentsmod.routine_public(r)

    async def h_routine_update(self, dev: Device, d: dict) -> dict:
        """`{id, title?, prompt?, schedule?, kind?, model?, gate?, max_minutes?, enabled?}` -> the routine."""
        if _is_demo(self) and str(d.get("gate") or "").strip():
            raise Err("forbidden", "gate commands are not available in demo mode")
        self._not_from_a_run(d)
        try:
            r = self.residents.update(str(d.get("id") or ""), **{k: d.get(k) for k in (
                "title", "prompt", "schedule", "kind", "model", "gate", "max_minutes", "enabled") if k in d})
        except residentsmod.ResidentError as exc:
            raise self._resident_err(exc)
        return residentsmod.routine_public(r)

    async def h_routine_remove(self, dev: Device, d: dict) -> dict:
        self._not_from_a_run(d)
        try:
            self.residents.remove(str(d.get("id") or ""))
        except residentsmod.ResidentError as exc:
            raise self._resident_err(exc)
        return {"removed": True}

    async def h_routine_run(self, dev: Device, d: dict) -> dict:
        """`{id}` -> `{run_id}`: one run now, beside the schedule."""
        self._not_from_a_run(d)
        try:
            return {"run_id": self.residents.run_now(str(d.get("id") or ""))}
        except residentsmod.ResidentError as exc:
            raise self._resident_err(exc)

    async def h_routine_runs(self, dev: Device, d: dict) -> dict:
        runs = self.db.residents.runs(routine_id=d.get("routine_id"), agent_id=d.get("agent_id"),
                                      limit=min(100, int(d.get("limit") or 20)))
        return {"runs": self._titled(runs)}

    #: How long a notice waits for a turn in the home chat to end before it
    #: goes in anyway. Well under the two minutes `divan`'s commands wait for
    #: an answer: a caller that hears nothing says the notice again.
    NOTICE_WAIT_S = 60.0

    async def h_resident_notice(self, dev: Device, d: dict) -> dict:
        """`{agent_id, title, text, key?}` -> `{chat_id, seq, posted}`: words this
        computer has for the owner (a new production request, from `divan-people
        requests notify`), said by the agent in its home chat as a message of
        its own, without a turn: drawn on the agent's side, never as the
        owner's, and taken the way a routine's report is (the list's light, a
        push that names the chat, a note in front of the agent's next turn
        there). Answered once it is written. The same `key` again in that chat
        posts nothing and answers `posted: false` with the first one's `seq`,
        so a caller that lost the answer may simply ask again."""
        self._not_from_a_run(d)
        agent = str(d.get("agent_id") or "")
        if not agent:
            raise Err("no_resident", "say which agent")
        text = d.get("text")
        title = d.get("title") or "Notice"
        key = d.get("key")
        if not isinstance(text, str) or not text.strip() or len(text) > residentsmod.NOTICE_CHARS:
            raise Err("bad_notice", f"a notice is text of 1-{residentsmod.NOTICE_CHARS} characters")
        if key is not None and (not isinstance(key, str) or not key or len(key) > 200):
            raise Err("bad_notice", "a notice's key is text of 1-200 characters")
        # Controls (in the text, but line breaks and tabs), and format
        # characters (bidi overrides among them) that hide or reorder what the
        # owner reads.
        hidden = ("Cc", "Cf", "Zl", "Zp")
        if (not isinstance(title, str) or not title.strip() or len(title) > 120
                or any(unicodedata.category(c) in hidden for c in title + (key or ""))):
            raise Err("bad_notice", "a notice's title is one line of at most 120 characters")
        if any(unicodedata.category(c) in hidden and c not in "\n\t" for c in text):
            raise Err("bad_notice", "a notice has no control or format characters")
        text, title = text.strip(), title.strip()
        res = await self._resident_for({"agent_id": agent}, create=True)
        home = await self.resident_home(res)
        async with self._noticing:
            said = self.db.notice_event(home, key) if key else None
            if said is not None:
                return {"chat_id": home, "seq": said["seq"], "posted": False}
            await self.after_turn(home, self.NOTICE_WAIT_S)
            mark = int(hashlib.sha256((key or text).encode()).hexdigest()[:8], 16) % residentsmod.DELIVERED_SEGMENT
            ev = await self.say_at_home(
                home, text, residentsmod.NOTICE_SEGMENT + mark,
                {"kind": "notice", "title": title, **({"key": key} if key else {})},
                {"kind": "notice", "title": title}, push=True)
        if ev is None:
            raise Err("no_chat", "the agent's home chat went away")
        self._presence_soon()
        log.info("notice %r said by %s in %s", title, res["agent_id"], home)
        return {"chat_id": home, "seq": ev.get("seq"), "posted": True}

    async def after_turn(self, chat_id: str, wait_s: float) -> None:
        """Wait, at most `wait_s`, for a turn running in a chat to end. What is
        said there without a turn goes in after the answer being written, not
        through it: that answer would be split around it, and the turn's
        closing preview would be it."""
        loop = asyncio.get_running_loop()
        until = loop.time() + wait_s
        while (s := self.sessions.peek(chat_id)) and s.is_busy() and loop.time() < until:
            await asyncio.sleep(2.0)

    async def say_at_home(self, home: str, text: str, segment: int, origin: dict, note: dict,
                          failed: bool = False, push: bool = False) -> dict | None:
        """Something an agent says in its home chat without a turn: a routine's
        report, or a notice. A durable `message.assistant` carrying `origin`;
        the home chat's "not seen" light; a push when `push` (a notice, a
        report its run marked `[PUSH]`); and `note` (with the text) in front of the agent's
        next turn there. The event as written, or None when the chat is gone."""
        now = time.time()
        ev = await self.sessions.get(home).emit("message.assistant", {
            "segment": segment, "text": text, "origin": origin}, True)
        self.db.update_chat(home, last_preview=plain(text)[:200])
        chat = self.db.mark_chat(home, done_at=now, done_failed=1 if failed else 0)
        await self.broadcast({"seq": None, "chat_id": home, "event": "chat.updated", "data": chat, "ts": now})
        residentsmod.push_note(self.db, home, {"at": now, **note, "text": text})
        if push and chat is not None:
            await self.notify("report", {**chat, "title": note.get("title") or chat.get("title")})
        return ev

    # presence
    def _presence_of(self, res: dict) -> dict:
        home = self.db.get_chat(res["home_chat_id"]) if res.get("home_chat_id") else None
        runs = self._titled(self.db.residents.runs(agent_id=res["agent_id"], limit=10))
        chats = {r["chat_id"]: self.db.get_chat(r["chat_id"]) or {}
                 for r in runs if r["status"] == "running" and r.get("chat_id")}
        p = residentsmod.presence(res, home, runs, chats)
        # What it is on right now, in words: the step its chat is taking.
        where = (home or {}).get("id") if p["state"] == "thinking" else None
        if p["state"] == "working":
            where = next((r["chat_id"] for r in runs if r["status"] == "running" and r.get("chat_id")), None)
        if where:
            step = residentsmod.doing(self.db.tail_events(where, ("tool.use", "tool.result"), limit=6))
            if step:
                p["step"] = step
        return p

    def resident_changed(self, agent_id: str | None = None) -> None:
        """Routines moved: tell the screens, and look at presence again."""
        task = asyncio.create_task(self.broadcast({"seq": None, "chat_id": None, "event": "routines.changed",
                                                   "data": {"agent_id": agent_id}, "ts": time.time()}))
        self._alerts.add(task)
        task.add_done_callback(self._alerts.discard)
        self._presence_soon()

    def _presence_soon(self) -> None:
        """Work presence out again in a moment: a turn sends several
        `chat.updated` in a row, and one look after them is enough."""
        if self._presence_task and not self._presence_task.done():
            self._presence_again = True
            return

        async def later() -> None:
            while True:
                self._presence_again = False
                await asyncio.sleep(0.4)
                await self.presence_refresh()
                if not self._presence_again:
                    return
        self._presence_task = asyncio.create_task(later())

    async def presence_refresh(self) -> None:
        for res in self.db.residents.residents():
            try:
                p = self._presence_of(res)
            except Exception:
                log.exception("presence of %s", res["agent_id"])
                continue
            old = self._presence.get(res["agent_id"])
            if old and {k: v for k, v in old.items() if k != "since"} == \
                    {k: v for k, v in p.items() if k != "since"}:
                continue
            self._presence[res["agent_id"]] = p
            await self.broadcast({"seq": None, "chat_id": p.get("home_chat_id"), "event": "agent.presence",
                                  "data": p, "ts": time.time()})

    def seed_residents(self) -> None:
        """The agent every computer starts with is on the roster from the first
        day: a roster that is empty until somebody makes a routine says
        nothing about what it is for. Hermes, where it is installed, with no
        home yet (opened when it is first picked)."""
        if self.cfg.demo or self.db.residents.residents():
            return
        try:
            found = agents.find("hermes", None, None)
        except Exception:
            found = None
        if found:
            # Hermes as the engineer: the agent that is always there, drawn in
            # the character whose pose shows what it is doing.
            self.db.residents.put_resident(found["id"], provider="claude", cwd=self.new_chat_cwd(),
                                           label=found.get("label") if found.get("label") != found["name"]
                                           else found["name"].capitalize(),
                                           character=found.get("character") or "engineer")
            log.info("agent %s put on the roster", found["id"])

    async def residents_loop(self) -> None:
        """The scheduler, and presence looked at again each minute (quiet
        hours begin and end without any chat moving)."""
        self.seed_residents()
        async def clock() -> None:
            while True:
                await self.presence_refresh()
                await asyncio.sleep(60)
        tick = asyncio.create_task(clock())
        try:
            await self.residents.loop()
        finally:
            tick.cancel()
            await self.residents.close()

    async def h_chat_autoarchive(self, dev: Device, d: dict) -> dict:
        """Read, or with `hours`, set how long a chat may be quiet before it is
        archived. 0 turns it off. Written to config.toml, and the sweep runs at
        once so a shorter threshold shows on the phones without waiting."""
        if "hours" in d:
            try:
                hours = float(d["hours"])
            except (TypeError, ValueError):
                raise Err("bad_hours", "hours must be a number") from None
            if not 0 <= hours <= self.AUTO_ARCHIVE_MAX_H:
                raise Err("bad_hours", f"hours must be between 0 and {self.AUTO_ARCHIVE_MAX_H}")
            if hours != self.cfg.auto_archive_h:
                self.cfg.auto_archive_h = int(hours) if hours.is_integer() else hours
                self.cfg.save()
                log.info("auto-archive set to %gh by device %s", hours, dev.name)
                await self.broadcast({"seq": None, "chat_id": None, "event": "host.status",
                                      "data": await self.host_info_async(), "ts": time.time()})
            await self.archive_quiet()
        return {"hours": self.cfg.auto_archive_h}


def parse_pmset(text: str) -> dict | None:
    """`pmset -g batt` as {"ac": bool, "percent": int|None}; None when it says
    nothing about a power source. A desktop Mac has no battery line, so no
    percent."""
    src = re.search(r"drawing from '([^']+)'", text or "")
    if not src:
        return None
    pct = re.search(r"(\d+)%", text)
    return {"ac": src[1] == "AC Power", "percent": int(pct[1]) if pct else None}


def _power() -> dict | None:
    if sys.platform != "darwin":
        return None
    try:
        r = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_pmset(r.stdout)


def _os_version() -> str:
    if sys.platform == "darwin":
        return platform.mac_ver()[0] or platform.release()
    if sys.platform == "win32":
        return platform.version()          # "10.0.26200" (release() says "10" on Windows 11)
    return platform.release()


def _ver(cmd: list[str]) -> str | None:
    exe = shutil.which(cmd[0])          # resolves .cmd/.exe shims on Windows
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=5)
        return (r.stdout or r.stderr).strip().splitlines()[0][:40]
    except Exception:
        return None


#: The order looks are handed out in: the two drawn in a pose per state first.
def _agentless(agent_id: str | None) -> bool:
    """A resident that is a chat with no agent rather than an agent; one with
    no agent id at all is not an agent either."""
    return not agent_id or agent_id == "default" or agent_id.startswith("chat:")


class ResidentHost(residentsmod.Host):
    """What the routine scheduler does through the daemon: a run is a chat
    like any other, on the agent's own account and through the session layer,
    so its approvals reach the phone and its CLI survives a restart."""

    #: A run's chat that sits idle with no turn finished this long has lost its
    #: turn (a restart it did not survive) and is counted as failed.
    LOST_S = 120.0
    #: How long a report waits for the home chat's turn to end before it goes
    #: in anyway.
    DELIVER_WAIT_S = 600.0

    #: How often a tool with no sign-in is asked again while a run waits on it.
    RECHECK_S = 60.0

    def __init__(self, server: "Server"):
        self.s = server
        self._rechecked: dict[str, float] = {}

    def allow_gate(self) -> bool:
        return not _is_demo(self.s)

    def can_run(self, resident: dict) -> bool:
        # Any sign-in of the tool will do, or another tool's subscription when
        # the pool is on and can carry this resident (`_pool_other_tool`).
        if _is_demo(self.s):
            return True
        provider = resident.get("provider") or "claude"
        aid = resident.get("account_id")
        missing_account = bool(aid and aid not in self.s.accounts)
        if any(a.provider == provider and a.logged_in
               and not (missing_account and acct.is_metered(a))
               for a in self.s.accounts.values()):
            return True
        pool = getattr(self.s, "pool", None)
        if pool is None or not pool.settings.enabled:
            return False
        agent_id = resident.get("agent_id")
        if agent_id == agents.CREATOR_ID:
            return False
        need_agent = bool(agent_id and not _agentless(agent_id) and agent_id != agent_memory.DIGEST_ID)
        cwd = resident.get("cwd")
        return any(
            a.provider in ("claude", "codex", "gemini") and a.provider != provider
            and a.logged_in and pool.allows_fallback(a.id)
            and (not need_agent or agents.find(agent_id, a.home, cwd))
            for a in self.s.accounts.values()
        )

    async def recheck(self, providers: set[str]) -> None:
        now = time.time()
        wanted = set(providers)
        pool = getattr(self.s, "pool", None)
        if pool is not None and pool.settings.enabled:
            wanted.update(p for p in ("claude", "codex", "gemini")
                          if any(a.provider == p for a in self.s.accounts.values()))
        for provider in wanted:
            if now - self._rechecked.get(provider, 0.0) >= self.RECHECK_S:
                self._rechecked[provider] = now
                await self.s._first_signed_in(provider, set())

    async def discard(self, chat_id: str) -> None:
        # Only one nobody touched: still archived (an approval or a person's
        # word brings a run's chat forward) and no message in it from anyone;
        # the run's own prompt is sent silent and leaves none.
        chat = self.s.db.get_chat(chat_id)
        if chat is None or not chat.get("archived"):
            return
        if not self.s.db.tail_events(chat_id, ("message.user",), 1):
            await self.s.h_chat_delete(None, {"chat_id": chat_id})

    async def start(self, resident: dict, routine: dict, prompt: str, opened) -> str:
        srv = self.s
        provider = resident.get("provider") or "claude"
        account_id = await srv._usable_resident_account(resident)
        home = srv.db.get_chat(resident["home_chat_id"]) if resident.get("home_chat_id") else None
        if resident.get("agent_id") == agent_memory.DIGEST_ID:
            perm_mode = "suggest" if provider == "codex" else "ask"
        else:
            perm_mode = _stricter_perm_mode(
                srv, provider, routine.get("perm_mode"), resident.get("perm_mode"), (home or {}).get("perm_mode"))
        spec = {"provider": provider, "model": routine.get("model") or resident.get("model"),
                "effort": resident.get("effort"), "account_id": account_id,
                "cwd": routine.get("cwd") or resident.get("cwd"), "title": routine["title"],
                "perm_mode": perm_mode, "background": True}
        if not _agentless(resident["agent_id"]):
            spec["agent_id"] = resident["agent_id"]
        chat = await srv.open_as_agent(spec)
        cid = chat["id"]
        opened(cid)
        await srv.sessions.get(cid).send(prompt, None, silent=True)
        # Filed with the jobs that run out of sight; an approval it stops on
        # still brings it back to the list.
        srv.db.update_chat(cid, archived=1)
        if s := srv.sessions.peek(cid):
            s.archived_by_hand()
        return cid

    async def wait(self, chat_id: str, timeout: float) -> residentsmod.Outcome:
        srv = self.s
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        idle_since: float | None = None
        while True:
            chat = srv.db.get_chat(chat_id)
            if chat is None:
                return residentsmod.Outcome(error="its chat was deleted")
            s = srv.sessions.peek(chat_id)
            # Only an agent left running will come back with more to say; a
            # shell left in the background (a server, a tail) will not.
            agents_out = any((b or {}).get("kind") in ("local_agent", "local_workflow")
                             for b in chat.get("bg") or [])
            busy = bool(s and s.is_busy()) or chat.get("status") != "idle" or agents_out
            if busy:
                idle_since = None
            else:
                ends = srv.db.tail_events(chat_id, ("turn.done", "turn.error"), limit=1)
                idle_since = idle_since or loop.time()
                # Idle twice in a row: a turn that hands over to a background
                # agent's continuation is idle for a moment in between.
                if ends and loop.time() - idle_since >= 2.0:
                    if ends[0]["event"] == "turn.error":
                        return residentsmod.Outcome(error=str((ends[0]["data"] or {}).get("message") or "error"))
                    said = srv.db.tail_events(chat_id, ("message.assistant",), limit=1)
                    text = str((said[0]["data"] or {}).get("text") or "") if said else ""
                    self._file_away(chat_id)
                    return residentsmod.Outcome(text=text)
                if not ends and loop.time() - idle_since > self.LOST_S:
                    return residentsmod.Outcome(error="the run stopped without finishing")
            if loop.time() > deadline:
                if s:
                    await s.interrupt()
                return residentsmod.Outcome(error=f"it took longer than {int(timeout // 60)} minutes")
            await asyncio.sleep(1.0)

    async def digest(self, routine: dict, since: float | None, now: float) -> tuple[str | None, float]:
        srv = self.s
        if hermes.runtime() is None:
            raise agent_memory.Unarmed("Hermes Agent is not installed, so the agents have no memory to keep")
        wanted: list[dict] = []
        seen: set[str] = set()
        # Each agent with the folder it runs in: a repository's agent has one store per folder.
        pairs = [(r["agent_id"], r.get("cwd")) for r in srv.db.residents.residents()]
        pairs += [(c.get("agent_id"), c.get("cwd")) for c in srv.db.list_chats(include_archived=True)]
        for aid, cwd in pairs:
            if not aid or _agentless(aid):
                continue
            where = agent_memory.store_of(aid, cwd)
            if where is None or where in seen:
                continue
            seen.add(where)
            res = srv.db.residents.resident(aid) or {}
            try:
                found = agents.find(aid, srv._resident_home_dir(res), cwd) or {}
            except Exception:
                found = {}
            wanted.append({"id": aid, "cwd": cwd, "label": res.get("label") or found.get("label"),
                           "about": found.get("description") or ""})
        d = await asyncio.to_thread(agent_memory.digest_prompt, srv.db, wanted, since, now)
        log.info("memory digest: %d chat(s) since %s for %d agent(s)%s", d.chats,
                 time.strftime("%Y-%m-%d %H:%M", time.localtime(since or now - agent_memory.FIRST_LOOKBACK_S)),
                 d.agents, "" if d.prompt else "; nothing to read")
        if d.prompt is not None:
            # Whether the install can give the run the agents' memory, asked
            # before its chat is opened: one it cannot fails here, with the
            # reason, and leaves no failed chat behind beside the notice
            # (`agent_memory.Unarmed`). The run's start asks again, for an
            # install that changed in between.
            res = srv.db.residents.resident(routine["agent_id"]) or {}
            await asyncio.to_thread(agent_memory.attach_digest, None, routine.get("cwd") or res.get("cwd"))
        return d.prompt, d.until

    def digest_failed(self, why: str) -> str:
        # In the language of the phone the owner used last.
        return agent_memory.failed_text(next((d.lang for d in self.s._phones()), "en"), why)

    def describe(self, resident: dict) -> tuple[str, str, str]:
        row = self.s._resident_row(resident)
        return (row.get("label") or resident["agent_id"], (row.get("description") or "").strip().rstrip("."),
                resident.get("cwd") or "~")

    def _file_away(self, chat_id: str) -> None:
        chat = self.s.db.get_chat(chat_id)
        if chat and not chat.get("archived"):
            self.s.db.update_chat(chat_id, archived=1)

    async def deliver(self, resident: dict, routine: dict, run: dict, text: str, status: str) -> None:
        srv = self.s
        home = await srv.resident_home(srv.db.residents.resident(resident["agent_id"]) or resident)
        await srv.after_turn(home, self.DELIVER_WAIT_S)
        # The run decides (`[PUSH]`); a routine that keeps failing is the
        # owner's to fix, and is pushed whatever it said.
        text, push = residentsmod.pushed(text)
        push = push or status == "failed"
        await srv.say_at_home(
            home, text, residentsmod.DELIVERED_SEGMENT + int(run["id"]),
            {"kind": "routine", "routine_id": routine["id"], "run_id": run["id"],
             "title": routine["title"], "status": status, "chat_id": run.get("chat_id")},
            {"title": routine["title"], "status": status, "run_id": run["id"]}, failed=status == "failed",
            push=push)
        log.info("routine %s run %s: delivered to %s (%s)", routine["id"], run["id"], home, status)

    def changed(self, agent_id: str) -> None:
        try:
            self.s.resident_changed(agent_id)
        except RuntimeError:            # no running loop: a test driving the store alone
            pass
