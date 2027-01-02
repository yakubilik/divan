"""Config + device registry at ~/.divan/config.toml.

Tokens are stored as sha256 hashes; the plaintext only ever leaves via the
pairing QR. Nothing here is logged.
"""
from __future__ import annotations

import copy
import os
import re
import hashlib
import ipaddress
import logging
import secrets
import shutil
import socket
import subprocess
import sys
import time
import tempfile
import tomllib
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import tomli_w

from . import legacy

log = logging.getLogger("rac.config")

# DIVAN_HOME lets a machine host a second, fully separate daemon (own config,
# database, uploads and port) — used for testing and for per-user installs.
HOME_NAME = ".divan"


def resolve_home(env=None, home: Path | None = None) -> Path:
    """Where this daemon keeps its state: DIVAN_HOME when it is set, else
    ~/.divan — and the pre-rename folder only while ~/.divan does not exist."""
    env = os.environ if env is None else env
    if env.get("DIVAN_HOME"):
        return Path(env["DIVAN_HOME"]).expanduser()
    home = Path.home() if home is None else home
    new = home / HOME_NAME
    if not new.exists():
        return legacy.fallback_home(home) or new
    return new


# The variable that names another folder for a tool. Gemini has none: its CLI
# is pointed at the folder *above* its own (GEMINI_CLI_HOME), so a second
# daemon of one login shares the computer's Gemini sign-in, and each person of
# a shared Mac is a login of their own anyway.
NAMED_HOME = {"claude": "DIVAN_CLAUDE_HOME", "codex": "DIVAN_CODEX_HOME"}


def machine_home(provider: str, env=None) -> Path:
    """The folder a tool keeps its own things in on this computer — its
    instructions, skills, memory and the computer's own sign-in: ~/.claude,
    ~/.codex or ~/.gemini.

    DIVAN_CLAUDE_HOME and DIVAN_CODEX_HOME name another. Beside DIVAN_HOME that
    is what makes a second daemon a second *person's*: without them her chats
    would still read the first person's instructions and notes, and run on the
    first person's sign-in, because both daemons belong to one login."""
    env = os.environ if env is None else env
    named = env.get(NAMED_HOME.get(provider, ""))
    if named:
        return Path(named).expanduser()
    return Path.home() / f".{provider}"


def machine_home_moved(provider: str, env=None) -> str | None:
    """That folder, when it was named rather than left where the tool puts it.
    The tool then has to be told, as it is for an account that was added."""
    env = os.environ if env is None else env
    if env.get(NAMED_HOME.get(provider, "")):
        return str(machine_home(provider, env).resolve())
    return None


CONFIG_DIR = resolve_home()
CONFIG_PATH = CONFIG_DIR / "config.toml"
DB_PATH = CONFIG_DIR / "db.sqlite"
LOG_DIR = CONFIG_DIR / "logs"
UPLOAD_DIR = CONFIG_DIR / "uploads"
# One scratch folder per chat, the chat's TMPDIR (5 Nov 2026, Yakup: a chat leaves the Mac
# clean like a ticket). mac-bekci deletes a folder nothing used for a day.
SCRATCH_DIR = CONFIG_DIR / "scratch"


def private_home() -> None:
    """The home, made if missing, and this user's alone (0700) however it was
    made: it holds every chat. `mkdir(mode=...)` does not change a folder that
    is already there, and the installer or the first log line may have made
    this one with the umask's mode."""
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    owner_only(CONFIG_DIR, 0o700)


def owner_only(path: Path, mode: int) -> None:
    """Give `path` `mode` when it lets anybody but its owner in. A path this
    user does not own is left as it is, and so is one on a system without
    such modes."""
    try:
        if os.stat(path).st_mode & 0o077:
            os.chmod(path, mode)
    except OSError:
        pass


def private_tmp() -> Path:
    """A temp folder only this daemon's user can enter, for the CLIs it asks
    one short question in an empty folder. Not the shared temp folder: a CLI
    reads settings and MCP files from the folders above the one it runs in."""
    private_home()
    d = CONFIG_DIR / "tmp"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    owner_only(d, 0o700)
    return d


def chat_scratch_name(chat_id: str) -> str:
    """The name of the chat's folder under the scratch root: one path part, never `..`."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", chat_id).strip(".") or "chat"


def chat_scratch(chat_id: str, root: Path | None = None) -> Path:
    """The chat's own temp folder, made if missing; its TMPDIR."""
    d = (SCRATCH_DIR if root is None else root) / chat_scratch_name(chat_id)
    d.mkdir(parents=True, exist_ok=True)
    return d

DEFAULT_PORT = 8790
# The people's group of a shared Mac, as ops/people names it unless told otherwise.
BOARD_GROUP = "divanpeople"


#: The language codes `Config.language` is usually written as, by the name a
#: prompt calls them; anything else is used as written ("Swedish").
LANGUAGES = {"en": "English", "tr": "Turkish", "de": "German", "fr": "French", "es": "Spanish",
             "it": "Italian", "nl": "Dutch", "pt": "Portuguese", "ru": "Russian", "ar": "Arabic",
             "ja": "Japanese", "zh": "Chinese", "ko": "Korean"}


def make_home(home: Path | None = None) -> Path:
    """The data home (`CONFIG_DIR`, or `home`), made private (0700) when it is
    made. It keeps the chats' database, the logs and the keys' pointers; a
    folder made inside it first (`logs`, with `parents=True`) would bring it
    into being with the umask's mode instead, and a later mkdir with a mode
    does not change a folder that is already there."""
    home = CONFIG_DIR if home is None else home
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    return home


def language_name(code: str | None) -> str:
    """"tr" -> "Turkish"; empty for no language set."""
    code = (code or "").strip()
    return LANGUAGES.get(code.lower(), code)

def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


@contextmanager
def _writing():
    """Hold config.toml for one writer at a time, across processes.

    `save()` reads the file, folds in what changed there, and writes its own
    picture back. Two processes doing that at once lose one of the two: a
    daemon that had read just before `divan revoke` replaced the file wrote
    the revoked device back, with the revoked hash gone from the list, and
    the CLI had already printed "revoked". So every save takes this lock for
    the whole read-and-write; a reader needs none, as the file is only ever
    replaced whole.
    """
    make_home()
    fd = os.open(CONFIG_DIR / "config.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if sys.platform == "win32":
            import msvcrt
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    break
                except OSError:     # LK_LOCK gives up after ten seconds; keep waiting
                    continue
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        if sys.platform == "win32":
            import msvcrt
            try:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        os.close(fd)


@dataclass
class Device:
    id: str
    name: str
    token_hash: str
    created_at: float
    push_token: str | None = None
    # A second token, for a second APNs topic. A phone that can take a banner
    # cannot necessarily take a call: this one only exists on an iPhone, and
    # only in a build that carries the call module.
    voip_token: str | None = None
    last_seen: float | None = None
    push_approval: bool = True
    push_done: bool = True
    # The phone's UI language, sent at pairing and on every reconnect. Push
    # text is written in it; a device from before this field spoke English.
    lang: str = "en"
    # Made by `web --at` for a browser behind the tunnel (docs/TUNNEL.md). The
    # two kinds of token do not cross: this one is answered only through the
    # tunnel, and every other one only off it. A row from before the field is
    # a device that was never the tunnel's.
    tunnel: bool = False
    # The sha256 of the certificate this device was given when it paired
    # through the link door (link.py). The door lets a connection through only
    # for a certificate found here, so removing the device closes that too.
    link_fp: str | None = None
    # Where a tunnel device last connected from, and every address it has
    # connected from before — a new one is worth telling the phone about, and
    # only once. The second is a list of `tunnel_key`s: a v6 address is its /64.
    last_addr: str | None = None
    seen_addrs: list[str] = field(default_factory=list)
    # "<mail> <hostname>" for the browser device a tunnel sign-in paired by
    # itself (`access_device`): the one every later sign-in of that mail at
    # that hostname is given again.
    access_for: str | None = None
    # Set by the phone app's `hello` ("iPhone", or push / VoIP / reconnect
    # metadata — never by a helper script naming itself): fallback for
    # non-socket sends (`Session._surface_note`).
    app: bool = False
    # Greeted by a browser at least once (`h_hello`), and one for good: what a
    # socket says of itself afterwards cannot make it a phone again, which is
    # what `VaultLock.check` goes by.
    web: bool = False
    # Made by a command on this computer for its own one call (`_protocol` in
    # __main__.py). Written in the file by whoever may write the file, and
    # never set by anything a socket says; `name` is, so "cli" proves nothing.
    cli: bool = False


# How many addresses a tunnel device is remembered at. A browser that has been
# in more places than this is told about the oldest of them again.
SEEN_ADDRS_MAX = 32

# How many revoked tokens are remembered, by hash. Only so that a refusal can
# say "revoked" to a browser that still holds one, rather than "unknown"; the
# oldest are forgotten and then simply read as unknown.
REVOKED_MAX = 64


def _device(did: str, d: dict) -> "Device":
    """A device row from disk, minus anything this version does not know about.

    A config.toml outlives the daemon that wrote it — downgrade, or a field
    retired between releases — and a stray key must not stop the daemon from
    starting. Unknown keys are dropped; the next save writes the current shape.
    """
    fields = Device.__dataclass_fields__
    return Device(id=did, **{k: v for k, v in d.items() if k in fields and k != "id"})


def _terminal_setting(raw: dict) -> bool:
    """`terminal` as config.toml says it. No key at all is a file written
    before the switch existed, when the terminal was simply there: on. A key
    that is not a boolean is a typo, and a typo closes this door, never opens it."""
    if "terminal" not in raw:
        return True
    return raw["terminal"] is True


@dataclass
class Config:
    host_name: str = field(default_factory=socket.gethostname)
    port: int = DEFAULT_PORT
    bind: list[str] = field(default_factory=lambda: ["auto", "127.0.0.1"])
    # Who may come in through a Cloudflare tunnel. `bind` is the tailnet's door
    # and this is the tunnel's: a request that arrived through `cloudflared`
    # carries the browser's own address in `CF-Connecting-IP`, and is served
    # only if that address is listed here. Addresses or CIDR blocks, IPv4 or
    # IPv6. Empty means nobody, which is the point — starting a tunnel opens
    # nothing by itself, and a tailnet client never meets this list at all.
    # The link door (link.py): TLS on its own port, on every interface, for a
    # phone that is not on the tailnet. Both ends are pinned at pairing, and a
    # connection that passes is handed to the port above. Off until somebody
    # turns it on by hand: it is a listener the tailnet does not guard.
    # `link_port` 0 means two above `port` (one above is the board's).
    # DIVAN_LINK_PORT and DIVAN_LINK_TUNNEL open it for one process without a
    # line in the file (`_link_from_env`): how a shared Mac gives each
    # person's daemon a door of its own (docs/MULTIUSER.md).
    link: bool = False
    link_port: int = 0
    # A relay for the link door, `host:port` (relay/divan_relay.py, on a server
    # of your own): where a phone finds this computer when it cannot dial it.
    # The relay joins two connections and reads neither. Empty is no relay.
    link_relay: str = ""
    # A tunnel for the link door: the public name a tunnel on this machine
    # (`cloudflared`) answers to, for when there is no server to put a relay
    # on. The phone dials `wss://<name>/`, the tunnel hands that to a carrier
    # on loopback, one port above the door, and the carrier to the door: the
    # phone's own TLS is inside, and the tunnel reads none of it. Empty is none.
    link_tunnel: str = ""
    tunnel_allow_ips: list[str] = field(default_factory=list)
    # The loopback ports `/preview/<port>/` may reach (preview.py,
    # docs/PREVIEW.md), "LO-HI". Empty is this macOS user's own hundred on a
    # shared Mac: 20000 + (uid - 500) * 100 and the 99 after it. Written by
    # hand and re-read like the tunnel's settings; a typo allows no port.
    preview_ports: str = ""
    # The hostname previews are served on, and the only thing served there
    # (preview.HostGate): a second name for this same daemon, so a previewed
    # page never shares an origin with the panel and the device tokens it
    # keeps. Empty is no previews at all. Re-read like `preview_ports`.
    preview_host: str = ""
    # The keychain item sudo's password is kept in, by its name after
    # `rac-secret-` (`password-eda746de` is the item `rac-secret-password-eda746de`).
    # Set, every chat's agent gets SUDO_ASKPASS, a script that reads that item
    # for sudo alone (askpass.py), and the item's value is blanked wherever the
    # daemon stores or sends text (secret_values.py). Empty is off. Written by
    # hand and re-read like `preview_host`.
    sudo_secret: str = ""
    # Cloudflare Access in front of the tunnel's hostname: a sign-in at the
    # edge, which then puts a signed token on every request it lets through.
    # The team is the name in `<team>.cloudflareaccess.com` and the aud is the
    # application's Audience tag; with either set, a tunnelled request has to
    # carry a token that verifies against both. The mail list, if there is
    # one, is who the token may belong to. All empty is no Access at all.
    tunnel_access_team: str = ""
    tunnel_access_aud: str = ""
    tunnel_access_emails: list[str] = field(default_factory=list)
    # More Access applications the same daemon is reached through, each
    # "team:aud" — one person's daemon behind two hostnames on two
    # Cloudflare accounts. Held to the same mail list.
    tunnel_access_doors: list[str] = field(default_factory=list)
    # The people who share this computer, and which devices are whose: a name,
    # and the ids of that person's devices. A chat belongs to whoever's device
    # opened it, and the list of chats can be read one person at a time. The
    # first name is whose everything else is — a phone nobody listed, a chat an
    # agent opened. Empty is a computer with one person on it, and no picker.
    # Written by hand and re-read like the tunnel's settings.
    people: dict = field(default_factory=dict)
    allowed_roots: list[str] = field(default_factory=lambda: [str(Path.home() / "projects")])
    # The folder a new chat opens in when nothing more specific was chosen: no
    # product page, no folder picked. One answer for every client, set from
    # either one's settings (`host.default_cwd`); empty is the first root.
    default_cwd: str = ""
    # Subtracted from allowed_roots. Anything that holds a credential, plus this
    # daemon's own state — a chat has no business opening in its own token store.
    denied_paths: list[str] = field(default_factory=lambda: [
        str(Path.home() / ".ssh"),
        str(Path.home() / ".aws"),
        str(Path.home() / ".gnupg"),
        str(Path.home() / ".docker"),
        str(Path.home() / "AppData"),          # Windows: creds, tokens, browser profiles
        str(Path.home() / ".config" / "gh"),
        str(CONFIG_DIR),
    ])
    idle_disconnect_s: int = 1800
    approval_timeout_s: int = 900
    # A chat nobody has touched for this many hours is archived by itself
    # (see Server.archive_quiet): never deleted, never while it is running or
    # waiting on an answer, and any new message brings it back. 0 is off.
    auto_archive_h: float = 6
    # When the nightly memory digest runs (agent_memory.py), local time,
    # "HH:MM"; "off" turns it off. Only with Hermes Agent installed.
    memory_digest: str = "23:00"
    # Whether a bypass chat still puts the destructive list to the phone. Off
    # is bypass meaning bypass: nothing at all asks.
    bypass_asks: bool = True
    # Which of security.CATEGORIES still go to the phone: "money", "exposure",
    # "destruction". A category left out runs without asking, in every mode.
    ask_for: list[str] = field(default_factory=lambda: ["money", "exposure", "destruction"])
    # Letting a paired device drive the mouse and keyboard. Off until somebody
    # turns it on, and stored here rather than in memory so that "off" survives
    # a restart — a switch this size should never come back on by accident.
    remote_control: bool = False
    # A login shell on this computer for any paired device (`term.*`, term.py),
    # the tunnel's browsers included. Off on a new install; a config.toml from
    # before the switch existed reads as on, so a computer whose terminal is in
    # use keeps it (see load). Only ever set here, by hand: no request on the
    # wire turns it on. Re-read when the file changes, like `ask_for`.
    terminal: bool = False
    # Speech recognition for voice notes and dictation. Off means their
    # Whisper model is never loaded, which is gigabytes of GPU memory a daemon
    # otherwise keeps for its whole life. A file without the key is on. The
    # call has a switch and models of its own (`talk`).
    voice: bool = True
    # The realtime call (divan/talk, docs/TALK.md). Off unless the file says
    # `talk = true` or names an engine: a call loads gigabytes of models, and
    # nobody should find that out by pressing a button. `voice = false` (no
    # speech at all) and the old `voice_call = false` still mean off.
    # `talk_engine` is the socket of an engine somebody else runs for the
    # whole computer; empty, the daemon starts its own on the first call.
    talk: bool = False
    talk_engine: str = ""
    talk_voice_tr: str = "female-01"
    talk_voice_en: str = "af_heart"
    # Keep what was said on a call (both sides' captions) in its talk.jsonl
    # line. Off: a call keeps no words unless whoever runs it asks.
    talk_transcript: bool = False
    # Keep the talk engine and its models (Whisper large-v3-turbo first of
    # all) loaded for as long as the daemon runs, so a dictation from the
    # phone opens on a warm model instead of waiting seconds for a load.
    # About 4 GB of memory while calls are on (docs/TALK.md, "Dictation");
    # `false` starts the engine on the first call or dictation and lets it
    # leave fifteen idle minutes later.
    talk_resident: bool = True
    # The office (office.py): this computer's agents as a pixel office, from
    # the hook lines of pixtuoid's shim. Off unless set by hand: the socket is
    # per macOS user, so a second daemon under the same user (another person's
    # Divan) would otherwise show this person's agents.
    office: bool = False
    # The company board on a shared Mac (boarddoor.py, docs/MULTIUSER.md). On
    # the admin's daemon: `board_door` is the folder it keeps one socket in for
    # every member of the macOS group `board_group`; empty, there is no door.
    # On a person's daemon: `board_home` is the path of their own socket there,
    # and every `board.*` request is forwarded through it; empty, the board is
    # this daemon's own. Written by hand or by `divan-person board`, and
    # re-read like the tunnel's settings.
    board_door: str = ""
    board_group: str = BOARD_GROUP
    board_admins: list[str] = field(default_factory=list)
    board_home: str = ""
    # Shared project memory on a shared Mac (docs/MULTIUSER.md): the inbox
    # folder (the site pack's `paths.memory_inbox`) the admin's memory keeper
    # works every night into the brain. Set, a memory review of a chat on one
    # of the company's products may leave a note there for everybody on that
    # product (`hermes.shared_notes`); empty, it is never offered. Written by
    # hand on the admin's daemon; on a person's by `divan-person add`, `board`
    # and `inbox`, only ever together with `board_home`. Re-read like the
    # board's settings.
    memory_inbox: str = ""
    # What the person this daemon answers is called, for the empty chat's
    # greeting. Set by hand; empty, the greeting goes without a name.
    owner_name: str = ""
    # The language the panel and the app open in for a person who has not
    # picked one (`en`, `tr`); empty, they follow the device. Set by hand.
    default_lang: str = ""
    # The language this daemon's agents speak (`tr`, `en`): every line to the
    # person, the cards and tickets they file and the messages they send to
    # other chats and other Divans (preamble.build, the Claude reminder hooks),
    # and the queue's own lines on a card. Code, commits and repository files
    # keep their repository's rule. Empty, an agent follows the language of
    # the person's own messages. Not the panel's language (`default_lang`).
    # Set by hand.
    language: str = ""
    # Follow origin/main by itself. Safe to leave on even where the code is
    # written: a checkout with uncommitted work is never touched (see updater).
    auto_update: bool = True
    update_interval_s: int = 900
    # Calling the phone. Only the pointers live here — the key itself is a file
    # under CONFIG_DIR, which denied_paths already keeps chats out of. Empty
    # until somebody configures it, and a daemon without it simply cannot call.
    apns_key_path: str = str(CONFIG_DIR / "apns")
    apns_key_id: str = ""
    apns_team_id: str = ""
    apns_bundle_id: str = ""
    # A development build's device tokens only exist in Apple's sandbox, and a
    # production push to one comes back BadDeviceToken.
    apns_sandbox: bool = False
    devices: dict[str, Device] = field(default_factory=dict)
    # The token hashes of removed devices — see REVOKED_MAX. Not a key to
    # anything: a hash in here opens no door, it only names the refusal.
    revoked_tokens: list[str] = field(default_factory=list)
    accounts: dict[str, dict] = field(default_factory=dict)   # id -> stored fields
    # Several sign-ins of one tool, driven as one: see pool.Settings. Off until
    # somebody turns it on — a machine with one account has nothing to pool.
    pool: dict = field(default_factory=dict)
    # A demo machine: every chat runs the scripted demo provider, whatever tool
    # it names, and no CLI is ever started. For lending a computer to somebody
    # who has no subscription of their own — App Review. See daemon/README.md.
    demo: bool = False
    # More directories for `python -m divan.scrub` to look for keys in,
    # beside the daemon's own and the CLIs' transcripts: wherever this machine
    # keeps session notes. Absolute, or starting with `~`. Empty by default.
    scrub_extra_paths: list[str] = field(default_factory=list)
    # The board lives in Plane (plane.so), not in Divan. `url` is where this
    # machine's Plane answers (`http://thinkpad:8090`), `workspace` its slug,
    # and `projects` maps a product's slug here to its Plane project id. A
    # product with no entry opens the workspace's project list; no `url` and
    # there is no board at all. `bot_label` and `human_label` name the board's
    # two who-does-it labels (plane_sync.labels; `bot` and `human` when
    # unset). `via` is where this machine itself dials Plane when it cannot
    # reach `url`: a local port that leads there. Written by hand.
    plane: dict = field(default_factory=dict)
    # The person's passwords: a Vaultwarden account this daemon signs in to
    # (vault.py). `url`, `email`, and `password_item`, the keychain item that
    # holds the account's master password; `code_to`, `code_from` and
    # `code_mail`, the code a browser is asked for (vault_lock.py). Written by
    # hand.
    vault: dict = field(default_factory=dict)
    # Where a ticket filed here may be handed instead (`divan ticket forward`):
    # `peer`, a paired computer's name, and `keep_local`, repo folders that
    # never leave. Written by hand; kept here so a save does not drop it.
    executor: dict = field(default_factory=dict)

    # ── persistence ────────────────────────────────────────────────────────
    @classmethod
    def load(cls) -> "Config":
        if not CONFIG_PATH.exists():
            cfg = cls()
            if os.environ.get("DIVAN_PORT"):
                cfg.port = int(os.environ["DIVAN_PORT"])
            cfg.save()
            cfg._link_from_env()
            return cfg
        return cls._read()

    @classmethod
    def _read(cls) -> "Config":
        """The file as it is now. Unlike `load`, a missing file is an error here
        (FileNotFoundError), never a default written in its place: this is also
        read with the write lock held, which a save would wait on forever."""
        raw = tomllib.loads(CONFIG_PATH.read_text())
        devices = {
            did: _device(did, d) for did, d in raw.pop("devices", {}).items()
        }
        accounts = raw.pop("accounts", {})
        pool = raw.pop("pool", {})
        cfg = cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__})
        cfg.terminal = _terminal_setting(raw)
        # A listener the tailnet does not guard: only `link = true` opens it. A
        # quoted "false", or any other typo, is a closed door.
        cfg.link = raw.get("link") is True
        if not isinstance(cfg.link_port, int) or isinstance(cfg.link_port, bool):
            cfg.link_port = 0
        if not isinstance(cfg.link_relay, str):
            cfg.link_relay = ""
        if not isinstance(cfg.link_tunnel, str):
            cfg.link_tunnel = ""
        cfg._link_from_env()
        if not isinstance(cfg.owner_name, str):
            cfg.owner_name = ""
        if not isinstance(cfg.default_lang, str):
            cfg.default_lang = ""
        if not isinstance(cfg.language, str):
            cfg.language = ""
        if not isinstance(cfg.preview_host, str):
            cfg.preview_host = ""
        if not isinstance(cfg.sudo_secret, str):
            cfg.sudo_secret = ""
        cfg._read_board(raw)
        cfg._preview_host_mtime = _mtime(CONFIG_PATH)
        cfg.voice = raw.get("voice") is not False
        cfg.talk_engine = raw.get("talk_engine") if isinstance(raw.get("talk_engine"), str) else ""
        cfg.talk = cls._talk_on(raw)
        cfg._talk_file = cls._talk_said(raw)
        for key in ("talk_voice_tr", "talk_voice_en"):
            if isinstance(raw.get(key), str) and raw[key]:
                setattr(cfg, key, raw[key])
        cfg.talk_transcript = raw.get("talk_transcript") is True
        cfg.talk_resident = raw.get("talk_resident") is not False
        cfg._hand_seen = cfg._hand_values()
        cfg.devices = devices
        cfg.accounts = accounts
        cfg.pool = pool if isinstance(pool, dict) else {}
        if not isinstance(cfg.plane, dict):
            cfg.plane = {}
        if not isinstance(cfg.vault, dict):
            cfg.vault = {}
        cfg._devices_mtime = _mtime(CONFIG_PATH)
        cfg._disk_ids = set(devices)
        # The port of a second daemon on the same machine, beside DIVAN_HOME.
        if os.environ.get("DIVAN_PORT"):
            cfg.port = int(os.environ["DIVAN_PORT"])
        # What a later save compares with, to tell this process's changes from
        # the file's (`_merged`).
        cfg._synced = copy.deepcopy(cfg._data())
        return cfg

    def save(self) -> None:
        make_home()
        LOG_DIR.mkdir(exist_ok=True)
        with _writing():
            self._save()

    def _change_file(self, change: Callable[["Config"], bool]) -> None:
        """Make one change to config.toml as the file is now, and write only that.

        `save()` writes this process's whole picture of the file. A command
        that read it long ago and saves now puts back every setting written
        since. On 15 Dec 2026 a helper that loaded config.toml once and called
        the daemon every 20 s for eight hours did that on every call: what had
        been written meanwhile (the pool switched from the phone, an account's
        key expiry, an `[executor]` table) was gone again within seconds.

        So `change` gets a copy read fresh, under the lock every save holds for
        its own read and write, and that copy is what is written: a save from
        another process cannot land between the read and the write and be
        lost. `change` returns False when it found nothing to do, and then
        nothing is written.

        With no file yet there is nothing to write over, and this process's
        own picture becomes the file, as `save()` would make it.
        """
        make_home()
        LOG_DIR.mkdir(exist_ok=True)
        with _writing():
            try:
                fresh = type(self)._read()
            except FileNotFoundError:
                fresh = self
            if change(fresh):
                fresh._save()

    def _unreadable(self) -> bool:
        """Whether config.toml is there but is not TOML, said once per state of
        the file. Every step of a save reads the file back to keep what was
        written in it by hand, and cannot from a file it cannot read: writing
        this process's copy over it would put every line back as it was before
        the edit, the ones typed right with the one typed wrong. So a save waits
        until the file reads again, and this process keeps its settings."""
        try:
            tomllib.loads(CONFIG_PATH.read_text())
        except FileNotFoundError:
            return False
        except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as exc:
            seen = _mtime(CONFIG_PATH)
            if seen != getattr(self, "_unreadable_seen", None):
                self._unreadable_seen = seen
                log.error("config.toml cannot be read (%s); it is left as it is, and nothing is written "
                          "to it until it can", exc)
            return True
        self._unreadable_seen = None
        return False

    def _save(self) -> None:
        if self._unreadable():
            return
        # The tunnel's settings are only ever written by hand, so the file is
        # right and this process's copy may be stale. Written back unread, a
        # push token arriving would undo an edit nobody had asked the tunnel
        # about yet — and an undone `tunnel_access_*` is a sign-in turned off.
        self.refresh_tunnel()
        self._keep_hand_switches()
        self._keep_link()
        # A `pair` or `revoke` from the CLI since this process last read the
        # file is folded in before writing over it. 27 Nov 2026: the daemon
        # saves every few seconds, and each save wrote its old device list back,
        # so a peer pairing link was dead before the other computer could use it.
        self.reload_devices()
        own = self._data()
        data = self._merged(own)
        # A temporary file of this write's own, made 0600: one fixed name
        # shared by every process was a file another writer could replace or
        # remove under this one.
        fd, tmp = tempfile.mkstemp(dir=CONFIG_DIR, prefix="config.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(tomli_w.dumps(data))
            os.replace(tmp, CONFIG_PATH)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self._devices_mtime = _mtime(CONFIG_PATH)
        self._disk_ids = set(self.devices)
        self._hand_seen = self._hand_values()
        # Only once the file has it: a write that failed (a full disk) leaves
        # this process's changes to be written by the next save.
        self._synced = copy.deepcopy(own)

    #: Written from this process's own picture, whatever the file says: the
    #: devices are folded in by `reload_devices` before every save.
    _OWN_KEYS = ("devices", "revoked_tokens")

    def _merged(self, data: dict) -> dict:
        """What a save writes: for each setting, this process's value where
        this process changed it since it last read or wrote the file, or where
        the file has no line for it; the file's as it is now everywhere else,
        a line added or changed by hand included. A process that changed
        nothing of a setting has no business writing over it, however long
        ago it read the file."""
        base = getattr(self, "_synced", None)
        if base is None:
            return data
        try:
            raw = tomllib.loads(CONFIG_PATH.read_text())
        except (OSError, ValueError):
            return data
        missing = object()
        out: dict = {}
        for key in dict.fromkeys([*data, *raw]):
            if key in self._OWN_KEYS:
                if key in data:
                    out[key] = data[key]
                continue
            ours, was = data.get(key, missing), base.get(key, missing)
            value = ours if ours != was or key not in raw else raw[key]
            if value is not missing:
                out[key] = value
        # `talk` says what the rest of the file would not: worked out again
        # from the engine and the voice switch as they are written, and the
        # old `voice_call` switch is folded into it.
        out.pop("voice_call", None)
        talk = self._talk_written(out.get("talk_engine"), out.get("voice"), self._talk_said(raw))
        if talk is None:
            out.pop("talk", None)
        else:
            out["talk"] = talk
        return out

    def _data(self) -> dict:
        """This process's picture of config.toml."""
        # What the file says of the door, not what the environment opened.
        link, link_port, link_relay, link_tunnel = getattr(self, "_link_file", None) or (
            self.link, self.link_port, self.link_relay, self.link_tunnel)
        data = {
            "host_name": self.host_name,
            "port": self.port,
            "bind": self.bind,
            "link": link,
            "link_port": link_port,
            "link_relay": link_relay,
            "link_tunnel": link_tunnel,
            "tunnel_allow_ips": self.tunnel_allow_ips,
            "tunnel_access_team": self.tunnel_access_team,
            "tunnel_access_aud": self.tunnel_access_aud,
            "tunnel_access_emails": self.tunnel_access_emails,
            "tunnel_access_doors": self.tunnel_access_doors,
            # Only when somebody wrote one: the default is a formula, not a value.
            **({"preview_ports": self.preview_ports} if self.preview_ports else {}),
            **({"preview_host": self.preview_host} if self.preview_host else {}),
            **({"sudo_secret": self.sudo_secret} if self.sudo_secret else {}),
            "people": self.people,
            "allowed_roots": self.allowed_roots,
            "default_cwd": self.default_cwd,
            "denied_paths": self.denied_paths,
            "idle_disconnect_s": self.idle_disconnect_s,
            "approval_timeout_s": self.approval_timeout_s,
            "auto_archive_h": self.auto_archive_h,
            "memory_digest": self.memory_digest,
            # Written back, not just read: every pairing calls save(), so a
            # setting left out here is one somebody turns off by hand and finds
            # back on the next time they add a device.
            "auto_update": self.auto_update,
            "remote_control": self.remote_control,
            "terminal": self.terminal,
            "voice": self.voice,
            # What the file said, not what it works out to (`_talk_on`): a
            # `talk = false` written for a file that named no engine, or while
            # voice was off, would keep calls off after either changed.
            **({"talk": talk} if (talk := self._talk_written()) is not None else {}),
            "talk_engine": self.talk_engine,
            "talk_voice_tr": self.talk_voice_tr,
            "talk_voice_en": self.talk_voice_en,
            "talk_transcript": self.talk_transcript,
            "office": self.office,
            # Only where the computer is shared and somebody wrote them.
            **({"board_door": self.board_door} if self.board_door else {}),
            **({"board_group": self.board_group} if self.board_group != BOARD_GROUP else {}),
            **({"board_admins": self.board_admins} if self.board_admins else {}),
            **({"board_home": self.board_home} if self.board_home else {}),
            **({"memory_inbox": self.memory_inbox} if self.memory_inbox else {}),
            "owner_name": self.owner_name,
            "default_lang": self.default_lang,
            **({"language": self.language} if self.language else {}),
            # Left out once, and `bypass_asks = false` set by hand was gone
            # after the next pairing — the exact trap the comment above names.
            "bypass_asks": self.bypass_asks,
            "ask_for": self.ask_for,
            "update_interval_s": self.update_interval_s,
            "apns_key_path": self.apns_key_path,
            "apns_key_id": self.apns_key_id,
            "apns_team_id": self.apns_team_id,
            "apns_bundle_id": self.apns_bundle_id,
            "apns_sandbox": self.apns_sandbox,
            # A field a device does not have is left out rather than written
            # empty: TOML has no null, and `tunnel = false` on every phone is a
            # line somebody will one day flip to see what happens.
            "devices": {
                d.id: {k: v for k, v in d.__dict__.items()
                       if k != "id" and v is not None and v != [] and (k not in ("tunnel", "app", "web", "cli") or v)}
                for d in self.devices.values()
            },
            "revoked_tokens": self.revoked_tokens,
            "accounts": self.accounts,
            "pool": self.pool,
            "demo": self.demo,
            "scrub_extra_paths": self.scrub_extra_paths,
            "plane": self.plane,
            "vault": self.vault,
        }
        # Written only when there is one: an empty `[executor]` in the file
        # would make the one a person appends by hand a duplicate table.
        if self.executor:
            data["executor"] = self.executor
        return data

    def plane_url(self, slug: str) -> str:
        """Where a product's board opens: its Plane project's work items, the
        workspace's project list when it has no project there, or nothing when
        this machine has no Plane. Only http(s) — this is put in a web view."""
        base = str(self.plane.get("url") or "").strip().rstrip("/")
        ws = str(self.plane.get("workspace") or "").strip().strip("/")
        if not base or not ws or not base.startswith(("http://", "https://")):
            return ""
        projects = self.plane.get("projects")
        pid = str((projects if isinstance(projects, dict) else {}).get(slug) or "").strip().strip("/")
        return f"{base}/{ws}/projects/{pid}/issues/" if pid else f"{base}/{ws}/projects/"

    # ── devices / tokens ───────────────────────────────────────────────────
    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def add_device(self, name: str, tunnel: bool = False, access_for: str | None = None,
                   token_of: Callable[[str], str] | None = None, cli: bool = False) -> tuple[Device, str]:
        """A new device and its token. `token_of`, given the new id, makes the
        token instead of chance: see `access_device`.

        Written onto the file as it is now, the device and nothing else
        (`_change_file`): a command that loaded the file long ago and mints a
        device for every call must not put its old settings back each time.
        This process keeps the device in its own copy as well, counted as one
        already on disk, so its token works here at once, a later save of this
        copy writes it again, and a revoke from elsewhere drops it here too."""
        did = secrets.token_hex(6)
        token = token_of(did) if token_of else secrets.token_urlsafe(32)
        dev = Device(
            id=did, name=name, token_hash=self.hash_token(token), created_at=time.time(),
            tunnel=tunnel, access_for=access_for, cli=cli,
        )

        def add(cfg: Config) -> bool:
            cfg.devices[dev.id] = dev
            return True

        self._change_file(add)
        self.devices[dev.id] = dev
        self._disk_ids = {*getattr(self, "_disk_ids", self.devices), dev.id}
        return dev, token

    def access_device(self, email: str, host: str, token_of: Callable[[str], str]) -> tuple[Device, str]:
        """The tunnel browser device for `email` signed in by Access at `host`.

        One per mail and hostname, however many browsers and reloads ask: the
        token is `token_of(device id)`, a keyed hash the caller holds the key
        to, so the device found here hands out the same token it was made with
        and nothing is stored that a token could be read back from. Handing out
        a fresh token instead would cut off the person's other browser, and
        every stale token it then sent would count towards the tunnel lock.

        A row whose token no longer matches (the key was replaced) is dropped
        and made again. A revoked device has no row, so the next sign-in makes
        a new one: the mail list, not the device, is what lets a person in.
        """
        self.reload_devices()
        who = f"{email} {host}"
        for dev in list(self.devices.values()):
            if dev.access_for != who:
                continue
            token = token_of(dev.id)
            h = self.hash_token(token)
            if dev.tunnel and secrets.compare_digest(dev.token_hash, h) and h not in self.revoked_tokens:
                return dev, token
            self.revoke(dev.id, remember=False)
        return self.add_device(f"{email} at {host}", tunnel=True, access_for=who, token_of=token_of)

    def find_device_by_token(self, token: str) -> Device | None:
        """The device this token belongs to, as the file says now.

        Re-read on every lookup (one stat when nothing changed), not only on a
        miss: a device `divan revoke` removed from another process still
        matched the row this process held, and was let in until something
        unrelated made it read the file again. A revoked token is refused even
        if a row for it is somehow still here."""
        self.reload_devices()
        if self.hash_token(token) in self.revoked_tokens:
            return None
        return self._match_token(token)

    def _match_token(self, token: str) -> Device | None:
        h = self.hash_token(token)
        for d in self.devices.values():
            if secrets.compare_digest(d.token_hash, h):
                return d
        return None

    def reload_devices(self) -> bool:
        """Re-read the device registry if config.toml changed under us (a `pair` or
        `revoke` from the CLI while the daemon is running). Returns True if it did.

        Devices already in memory keep their live fields (push token, last_seen).
        A device is added only if it is new on disk, and dropped only if it was
        on disk last time and is gone now: one this process revoked but has not
        written yet stays revoked, and one it added but has not written stays."""
        mtime = _mtime(CONFIG_PATH)
        if mtime is None or mtime == getattr(self, "_devices_mtime", None):
            return False
        self._devices_mtime = mtime
        try:
            whole = tomllib.loads(CONFIG_PATH.read_text())
        except Exception:
            return False
        raw = whole.get("devices", {})
        known = getattr(self, "_disk_ids", set(self.devices))
        revoked = whole.get("revoked_tokens", [])
        if isinstance(revoked, list):
            merged = list(dict.fromkeys([*(str(h) for h in revoked), *self.revoked_tokens]))
            self.revoked_tokens = merged[-REVOKED_MAX:]
        for did, d in raw.items():
            if did not in self.devices and did not in known:
                self.devices[did] = _device(did, d)
        for did in [d for d in self.devices if d not in raw and d in known]:
            del self.devices[did]
        self._disk_ids = set(raw)
        return True

    _UNSAID = object()

    def _talk_written(self, engine: object = _UNSAID, voice: object = _UNSAID,
                      said: object = _UNSAID) -> bool | None:
        """The `talk` line a save writes: the file's own (none when it had
        none), unless that, read back with the engine and voice switch that
        are written beside it, would not give this process's value: then
        that value."""
        if said is self._UNSAID:
            said = getattr(self, "_talk_file", None)
        would = self._talk_on({
            "talk": said,
            "talk_engine": self.talk_engine if engine is self._UNSAID else engine,
            "voice": self.voice if voice is self._UNSAID else voice,
        })
        return said if would == self.talk else self.talk

    @staticmethod
    def _talk_said(raw: dict) -> bool | None:
        """`talk` as the file has it: true, false, or None for no such line."""
        said = raw.get("talk")
        return said if isinstance(said, bool) else None

    @staticmethod
    def _talk_on(raw: dict) -> bool:
        """Calls are on when the file asks for them and nothing older says no."""
        asked = raw.get("talk") is True or (raw.get("talk") is None and bool(raw.get("talk_engine")))
        return asked and raw.get("voice") is not False and raw.get("voice_call") is not False

    def _hand_values(self) -> dict:
        keys = ("voice", "talk", "auto_update", "allowed_roots", "denied_paths")
        return {k: getattr(self, k)[:] if isinstance(getattr(self, k), list) else getattr(self, k)
                for k in keys}

    def _keep_hand_switches(self) -> None:
        """Preserve hand edits to switches and path policy when recording devices.

        An edit in the file wins over this process's copy. 23 Nov 2026: dictation
        was switched back on in config.toml, the running daemon wrote its startup `voice = false`
        over it on the next save, and the restart the next morning came up
        with dictation off again. The process still needs a restart to act on
        the new value; this only keeps the edit from being undone."""
        try:
            raw = tomllib.loads(CONFIG_PATH.read_text())
        except Exception:
            return
        # Only a value that changed in the file since this process last read
        # or wrote it is a hand edit; one changed in memory (a test, a future
        # setting in the app) still wins.
        seen = getattr(self, "_hand_seen", {})
        # `talk` as the file says it now (`_talk_written`).
        self._talk_file = self._talk_said(raw)
        for key in self._hand_values():
            if key in raw:
                on = (raw[key] is not False if key == "voice" else
                      self._talk_on(raw) if key == "talk" else raw[key])
                if key in seen and on != seen[key]:
                    setattr(self, key, on)
        # The name, the languages and the call transcript are only ever set by hand, so the
        # file wins outright: a line
        # deleted to clear it is a cleared name, not one to write back.
        name = raw.get("owner_name")
        self.owner_name = name if isinstance(name, str) else ""
        lang = raw.get("default_lang")
        self.default_lang = lang if isinstance(lang, str) else ""
        lang = raw.get("language")
        self.language = lang if isinstance(lang, str) else ""
        self.talk_transcript = raw.get("talk_transcript") is True
        executor = raw.get("executor")
        self.executor = executor if isinstance(executor, dict) else {}

    def _keep_link(self) -> None:
        """`link`, `link_port`, `link_relay` and `link_tunnel` are only ever set by hand, and
        the file is what counts: a door closed in config.toml, or a line taken
        out of it, must not be written back by a daemon that started while it
        was on. The running process still needs a restart to act on it."""
        try:
            raw = tomllib.loads(CONFIG_PATH.read_text())
        except Exception:
            return
        self.link = raw.get("link") is True
        port = raw.get("link_port")
        self.link_port = port if isinstance(port, int) and not isinstance(port, bool) else 0
        relay = raw.get("link_relay")
        self.link_relay = relay if isinstance(relay, str) else ""
        tunnel = raw.get("link_tunnel")
        self.link_tunnel = tunnel if isinstance(tunnel, str) else ""
        self._link_from_env()

    def _link_from_env(self) -> None:
        """`DIVAN_LINK_PORT`, a port, opens the link door there for this
        process, and `DIVAN_LINK_TUNNEL` names its tunnel; neither is ever
        written into config.toml, which keeps what it said (`_link_file`, what
        a save writes back). On a shared Mac `divan-person` puts both in a
        person's launchd job, which only root writes, and gives every person a
        door and carrier port of their own (docs/MULTIUSER.md): the link
        settings stay the person's to set by hand, and a restart without the
        variables is the door the file describes again. Anything that is not
        a port is ignored, as is a tunnel without a port."""
        self._link_file = (self.link, self.link_port, self.link_relay, self.link_tunnel)
        port = os.environ.get("DIVAN_LINK_PORT", "").strip()
        if not port.isdigit() or not 1024 <= int(port) <= 65535:
            return
        self.link, self.link_port = True, int(port)
        self.link_tunnel = os.environ.get("DIVAN_LINK_TUNNEL", "").strip() or self.link_tunnel

    def refresh_preview_host(self) -> None:
        """Re-read `preview_host` alone if config.toml changed: asked on every
        request (preview.HostGate), so it reads one setting and leaves every
        other this process holds as it is."""
        mtime = _mtime(CONFIG_PATH)
        if mtime is None or mtime == getattr(self, "_preview_host_mtime", None):
            return
        self._preview_host_mtime = mtime
        try:
            host = tomllib.loads(CONFIG_PATH.read_text()).get("preview_host", "")
        except Exception:
            return
        self.preview_host = host if isinstance(host, str) else ""

    def refresh_tunnel(self) -> bool:
        """Re-read the tunnel's settings if config.toml changed under us.

        A home address is not a fixed one: the modem restarts, the lease
        renews, and the list has to be edited. Everything else here is read
        once at startup, which for a restart-and-be-done setting is fine — but
        restarting this daemon drops every phone and every chat with it, which
        is too much to ask of somebody whose only crime was getting a new
        address from their provider. So `tunnel_allow_ips` is re-read, and the
        three `tunnel_access_*` settings with it — turning Access on, or
        letting one more person in, is the same kind of edit — and the change
        takes effect on the next request.

        Its own mtime, not `reload_devices`': the two are read at different
        moments and each must be able to see a change the other consumed.
        """
        mtime = _mtime(CONFIG_PATH)
        if mtime is None or mtime == getattr(self, "_tunnel_mtime", None):
            return False
        self._tunnel_mtime = mtime
        try:
            raw = tomllib.loads(CONFIG_PATH.read_text())
        except Exception:
            return False
        ips = raw.get("tunnel_allow_ips", [])
        if isinstance(ips, list):
            self.tunnel_allow_ips = [str(x) for x in ips]
        self.tunnel_access_team = str(raw.get("tunnel_access_team", ""))
        self.tunnel_access_aud = str(raw.get("tunnel_access_aud", ""))
        emails = raw.get("tunnel_access_emails", [])
        if isinstance(emails, list):
            self.tunnel_access_emails = [str(x) for x in emails]
        doors = raw.get("tunnel_access_doors", [])
        if isinstance(doors, list):
            self.tunnel_access_doors = [str(x) for x in doors]
        people = raw.get("people", {})
        if isinstance(people, dict):
            self.people = people
        ports = raw.get("preview_ports", "")
        self.preview_ports = ports if isinstance(ports, str) else ""
        host = raw.get("preview_host", "")
        self.preview_host = host if isinstance(host, str) else ""
        sudo = raw.get("sudo_secret", "")
        self.sudo_secret = sudo if isinstance(sudo, str) else ""
        # Plane is written by hand as well, and the same save would undo it.
        plane = raw.get("plane", {})
        if isinstance(plane, dict):
            self.plane = plane
        vault = raw.get("vault", {})
        if isinstance(vault, dict):
            self.vault = vault
        # What still asks the phone is only ever written by hand too, and was lost the
        # same way: on 4 Nov 2026 config.toml had all three categories back although
        # Yakup had kept only money on 28 Oct — a running daemon saves its own copy
        # (on every pairing, push token and stop), so an edit made while it ran was
        # undone at the next save or restart. Re-read here, so save() keeps the
        # file's answer and the edit takes effect without a restart. In place: every
        # chat's ProviderConfig holds this very list.
        asks = raw.get("ask_for")
        if isinstance(asks, list):
            self.ask_for[:] = [str(x) for x in asks]
        if isinstance(raw.get("bypass_asks"), bool):
            self.bypass_asks = raw["bypass_asks"]
        # The terminal's switch, the same way: set by hand and taken at once. A
        # file without the key is one from before it, which load() reads as on.
        on = _terminal_setting(raw)
        if on != self.terminal:
            self.terminal = on
            log.warning("terminal %s in config.toml", "ENABLED" if on else "disabled")
        # The office's switch, likewise set by hand (office.py).
        if isinstance(raw.get("office"), bool):
            self.office = raw["office"]
        self._read_board(raw)
        return True

    def _read_board(self, raw: dict) -> None:
        """The shared Mac's settings as the file has them now: the `board_*`
        keys, and `memory_inbox`, which is an absolute path or nothing."""
        for key, default in (("board_door", ""), ("board_group", BOARD_GROUP), ("board_home", "")):
            value = raw.get(key)
            setattr(self, key, value.strip() if isinstance(value, str) and value.strip() else default)
        admins = raw.get("board_admins")
        self.board_admins = sorted({
            a.strip().lower() for a in admins
            if isinstance(a, str) and a.strip()
        }) if isinstance(admins, list) else []
        inbox = raw.get("memory_inbox")
        inbox = inbox.strip() if isinstance(inbox, str) else ""
        self.memory_inbox = inbox if os.path.isabs(inbox) else ""

    def person_names(self) -> list[str]:
        return [str(n) for n in self.people]

    def person_of(self, device_id: str | None) -> str | None:
        """Whose device this is: the person who lists it, else the first one."""
        names = self.person_names()
        for name in names:
            ids = self.people.get(name)
            if device_id and isinstance(ids, list) and device_id in ids:
                return name
        return names[0] if names else None

    def record(self) -> None:
        """Write the devices' live fields down, on top of whatever the CLI wrote.

        `save()` writes this process's whole picture of the file, and a `pair`
        since the last read is not in it. Fine for a write that follows a
        token lookup, which has just re-read; this one runs whenever a socket
        opens or closes, so it reads first.
        """
        self.reload_devices()
        self.save()

    def was_revoked(self, token: str) -> bool:
        """Whether this token belonged to a device that has since been removed."""
        self.reload_devices()
        return self.hash_token(token) in self.revoked_tokens

    def revoke(self, device_id: str, remember: bool = True) -> bool:
        if device_id in self.devices:
            gone = self.devices.pop(device_id)
            if remember:
                self.revoked_tokens = [*self.revoked_tokens, gone.token_hash][-REVOKED_MAX:]
            self.save()
            from . import link
            link.drop_codes(by=device_id)
            return True
        return False

    def drop_call_device(self, device_id: str) -> None:
        """Remove the throwaway device a command minted for one call to the daemon.

        From the file as it is now, not as this process read it: the call can
        last minutes (a captcha waits for a person), and meanwhile the daemon
        writes settings the phone changed. Saving the stale copy put them back
        — the account pool switched on from the phone was off again on disk
        after one `divan captcha` (23 Nov 2026). The read and the write share one
        hold of the lock (`_change_file`), so a save landing between them is
        not lost either.
        """
        self._change_file(lambda cfg: cfg.devices.pop(device_id, None) is not None)
        self.devices.pop(device_id, None)

    # ── network ────────────────────────────────────────────────────────────
    def tunnel_allows(self, ip: str) -> bool:
        """Whether an address arriving through the tunnel is one of ours.

        An unparseable address is refused rather than ignored: the header is
        written by Cloudflare's edge, so anything else in it is either a bug or
        somebody trying, and neither deserves the benefit of the doubt. A
        malformed entry in the list is skipped instead — one typo in a config
        file should narrow the door, never open it.
        """
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        for entry in self.tunnel_allow_ips:
            try:
                if addr in ipaddress.ip_network(str(entry).strip(), strict=False):
                    return True
            except ValueError:
                continue
        return False

    def tunnel_access(self) -> tuple[list[tuple[str, str]], set[str]] | None:
        """What a tunnelled request's Access token is held to, or None for no Access.

        The doors a token may come from — the team as the bare name, whichever
        way it was written down, and the aud; `tunnel_access_team`/`_aud`
        first, then each of `tunnel_access_doors` — and the mails allowed, lowercased, where an empty set is anybody the
        Access policy let through. Half a configuration is not None: a team
        without an aud, or a mail list with neither, comes back with the
        missing part empty and verifies nothing, so every tunnelled request is
        refused. Somebody who wrote one of the three meant Access to be on.
        """
        def door(team: str, aud: str) -> tuple[str, str]:
            team = team.strip().lower()
            team = team.removeprefix("https://").rstrip("/").removesuffix(".cloudflareaccess.com")
            return team, aud.strip()

        doors = [door(self.tunnel_access_team, self.tunnel_access_aud)]
        doors += [door(*d.rpartition(":")[::2]) for d in self.tunnel_access_doors if d.strip()]
        emails = {e.strip().lower() for e in self.tunnel_access_emails if e.strip()}
        if not (emails or any(t or a for t, a in doors)):
            return None
        if len(doors) > 1 and doors[0] == ("", ""):
            doors = doors[1:]
        return doors, emails

    @staticmethod
    def tunnel_key(ip: str) -> str:
        """The name an address is counted and remembered under.

        A v4 address is itself. A v6 one is its /64: the second half belongs to
        the interface and changes on its own, so by the whole address one
        laptop would be a new place every morning and a guesser a new stranger
        every request.
        """
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return ip
        if addr.version == 6:
            return str(ipaddress.ip_network(f"{addr}/64", strict=False))
        return str(addr)

    def has_phone(self) -> bool:
        """Whether a phone is paired here: a device the app said hello from,
        or one with a push token (`Device.app`). A browser, a helper script and
        a link pairing whose phone never connected are not one."""
        return any(d.app or d.push_token for d in self.devices.values())

    def resolve_link_port(self) -> int:
        return self.link_port or self.port + 2

    def resolve_link_carrier_port(self) -> int:
        """Where a tunnel on this machine finds the door's carrier: loopback,
        one above the door."""
        return self.resolve_link_port() + 1

    def binds_now(self) -> tuple[list[str], list[str]]:
        """The addresses `bind` names as they are now, and the `auto` and `lan`
        entries that have none yet but may have one later: a daemon that
        starts with the computer can be up before Tailscale or the Wi-Fi is
        (`cmd_serve` listens there once they are). `auto` waits only where
        Tailscale is installed: without it there is nothing to wait for.
        Each address is looked up once, which for Tailscale's takes a command."""
        looked: dict[str, str | None] = {}
        out: list[str] = []
        waiting: list[str] = []
        for b in self.bind:
            if b in ("auto", "lan"):
                if b not in looked:
                    looked[b] = tailscale_ip() if b == "auto" else lan_ip()
                if looked[b]:
                    out.append(looked[b])
                elif b not in waiting and (b == "lan" or tailscale_installed()):
                    waiting.append(b)
            else:
                out.append(b)
        # dedupe, keep order
        seen: set[str] = set()
        return [x for x in out if not (x in seen or seen.add(x))], waiting

    def resolve_bind(self) -> list[str]:
        return self.binds_now()[0]


def tailscale_installed() -> bool:
    """Whether this computer has Tailscale at all: its command, or its app."""
    if shutil.which("tailscale"):
        return True
    if sys.platform == "darwin":
        places = ["/Applications/Tailscale.app", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale"]
    elif sys.platform == "win32":
        places = [r"C:\Program Files\Tailscale\tailscale.exe", r"C:\Program Files (x86)\Tailscale\tailscale.exe"]
    else:
        places = ["/usr/bin/tailscale", "/usr/sbin/tailscale", "/usr/local/bin/tailscale", "/sys/class/net/tailscale0"]
    return any(os.path.exists(p) for p in places)


def tailscale_ip() -> str | None:
    """This machine's Tailscale IPv4 (100.64.0.0/10), or None if Tailscale is down."""
    candidates = [["tailscale", "ip", "-4"]]
    if sys.platform == "darwin":
        candidates.append(["/Applications/Tailscale.app/Contents/MacOS/Tailscale", "ip", "-4"])
    elif sys.platform == "win32":
        candidates.append([r"C:\Program Files\Tailscale\tailscale.exe", "ip", "-4"])
        candidates.append([r"C:\Program Files (x86)\Tailscale\tailscale.exe", "ip", "-4"])
    for cmd in candidates:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            for line in (r.stdout or "").splitlines():
                if _is_tailscale_v4(line.strip()):
                    return line.strip()
        except Exception:
            pass
    # No CLI: read the interface addresses directly.
    try:
        import socket as _s
        for info in _s.getaddrinfo(_s.gethostname(), None, _s.AF_INET):
            ip = info[4][0]
            if _is_tailscale_v4(ip):
                return ip
    except Exception:
        pass
    if sys.platform != "win32":
        try:
            r = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=3)
            for line in r.stdout.splitlines():
                line = line.strip()
                if line.startswith("inet 100.") and _is_tailscale_v4(line.split()[1]):
                    return line.split()[1]
        except Exception:
            pass
    return None


def lan_ip() -> str | None:
    """This machine's address on the local network, or None when it has none.

    The one the default route leaves by: a UDP socket "connected" to a public
    address sends nothing, it only makes the OS choose the interface. Only a
    private address counts — a public one would put the daemon on the internet,
    and Tailscale's 100.64/10 is what `auto` is for.

    Why a LAN door at all: the phone at home otherwise reaches the computer
    through Tailscale's tunnel even when both sit on the same Wi-Fi, and on
    2026-11-06 the reconnects that took 136 to 782 s were dials that never
    reached the daemon. The phone tries this address first and proves it is
    talking to this computer before it sends its token (see `/lan/proof`).
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
    except OSError:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if not addr.is_private or addr.is_loopback or addr.is_link_local or _is_tailscale_v4(ip):
        return None
    return ip


def _is_tailscale_v4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        a, b = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return a == 100 and 64 <= b <= 127
