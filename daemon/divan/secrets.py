"""Keys pasted into a chat: found, put in the keychain, and replaced by a pointer.

A key typed into the composer used to go everywhere the message went — the
events table, the phone's timeline, the prompt and from there the provider's
own transcripts. Here it is caught on the way in: each value goes into the
login keychain as a generic password, and the message carries a placeholder
that says where it went and how to read it back.

The service name is the key's family and a fingerprint of the value, so the
same key pasted twice is the same keychain item, and the placeholder can be
rebuilt from the value alone — which is what the history scrub relies on.

Nothing in this module logs a value. The fingerprint is eight hex characters
of a SHA-256: enough to tell two keys apart, nothing to recover one from.
"""
from __future__ import annotations

import bisect
import hashlib
import logging
import re
import subprocess
from dataclasses import dataclass, field
from typing import Callable

from . import keychain, lang

log = logging.getLogger("rac.secrets")

# The Turkish words a password is said with (tr/daemon/secrets.json), as
# regular expressions; without the pack only the English ones are known.
_TR = lang.load("tr", "daemon/secrets")
_TR_SAID_ONLY = str(_TR.get("password_said") or "")
_TR_SAID = (_TR_SAID_ONLY + "|") if _TR_SAID_ONLY else ""
# Lowercase stems of those words, for a cheap "could there be one here" test.
SAID_STEMS = tuple(_TR.get("password_stems") or ())
# Letters a word may be made of beside ASCII: the Turkish capitals and small
# letters with marks (C, G, I, O, S, U), written as escapes.
_TR_LETTERS = "\u00c7\u011e\u0130\u00d6\u015e\u00dc\u00e7\u011f\u0131\u00f6\u015f\u00fc"

SERVICE_PREFIX = "rac-secret-"
ACCOUNT = "divan"

# A key does not start in the middle of a word or end in one. `-` counts as
# part of a word because most of these keys use it inside.
_L = r"(?<![A-Za-z0-9_\-])"
_R = r"(?![A-Za-z0-9_\-])"


@dataclass(frozen=True)
class Family:
    kind: str
    pattern: re.Pattern
    # A random key has letters and digits both; a long identifier usually does not.
    mixed: bool = False
    # A last word on the value the pattern took, for a family whose shape alone says little.
    check: Callable[[str], bool] | None = None


def _typed_value(value: str) -> bool:
    """Four characters or more, not starting the way a path, a flag, a variable
    or a placeholder does."""
    v = value.rstrip(".,;:)")
    return len(v) >= 4 and v[0] not in "/~$-<{[(%`\\" and "://" not in v


# A value written as code rather than typed: a call or an index on a dotted or
# underscored name (`bcrypt.hashpw(pw`, `os.environ["PW"]`, `get_password(user)`)
# or a word called with nothing (`input()`).
_CODE = re.compile(r"(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*[(\[]|[A-Za-z]\w*_\w*[(\[]|[a-z]+\(\)$")


def _password_like(value: str) -> bool:
    """A value someone typed as a password, not a word, a path, a shell expansion
    or a line of code.

    It has a digit or a symbol in it (a full stop, an underscore or an
    apostrophe does not count: `process.env.DB_PASSWORD` is a name, `John's`
    a word), and it passes `_typed_value`.
    """
    return (_typed_value(value) and any(not (c.isalpha() or c in "._'") for c in value.rstrip(".,;:)"))
            and not _CODE.match(value))


# How a password's value is written after the word that names it: in quotes,
# up to the same quote again, with any sign in it but a space, the quote then
# closing it where a word ends; or bare, up to the next space, with any sign in
# it (what `_bare` gives back at its end is the sentence's). Either way at most
# 256 characters: a run of text holding the word many times is then read in
# the same time from each of them, instead of once to its end from each.
_PW_VALUE = (
    r"(?P<q>['\"])?"
    r"(?P<v>(?(q)(?>(?:(?!(?P=q))\S){1,256})|(?>\S{1,256})))"
    r"(?(q)(?:(?P=q)(?=[\s,;:.)\]}'\"]|$)|(?=\s|$))|(?=\s|$))")


def _bare(value: str) -> str:
    """A bare value without what closes the sentence or the text around it: a
    full stop, comma, semicolon or colon at its end, a `)` no `(` in it opened,
    a quote no quote of its kind in it opened. `Pa55(word)` and `Tr0ub4dor'3`
    stay whole; `(password: Hunter22!).` gives `Hunter22!`."""
    while value:
        c = value[-1]
        if c in ".,;:":
            value = value[:-1]
        elif c == ")" and value.count(")") > value.count("("):
            value = value[:-1]
        elif c in "'\"" and value.count(c) % 2:
            value = value[:-1]
        else:
            break
    return value


# A name that holds a key: up to 64 name characters either side of the word,
# starting where a name starts (never after `_` or `-` inside one).
_NAME_START = r"(?<![A-Za-z0-9_\-])"
_SIDE = r"[A-Za-z0-9_\-]{0,64}"

_APP_WORDS = "|".join([r"app(?:lication)?[ \-]?(?:specific )?passw(?:or)?d",
                       *(_TR.get("app_password_words") or ())])


# Earlier wins where two would claim the same characters: sk-ant- before sk-,
# a Sentry token before the JWT inside it, any named key before key=value.
FAMILIES: list[Family] = [
    Family("pem", re.compile(
        r"-----BEGIN (?P<label>[A-Z0-9 ]*)PRIVATE KEY-----(?>[^-]*(?:-(?!----)[^-]*)*)"
        r"-----END (?P=label)PRIVATE KEY-----")),
    Family("anthropic", re.compile(_L + r"sk-ant-[A-Za-z0-9_\-]{20,}" + _R)),
    Family("openai", re.compile(_L + r"sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}" + _R), mixed=True),
    Family("stripe", re.compile(_L + r"(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}" + _R)),
    Family("aws", re.compile(_L + r"(?:AKIA|ASIA)[0-9A-Z]{16}" + _R)),
    Family("github", re.compile(_L + r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})" + _R)),
    Family("cfpat", re.compile(_L + r"cfpat[-_][A-Za-z0-9_\-]{10,}" + _R), mixed=True),
    Family("google", re.compile(_L + r"AIza[0-9A-Za-z_\-]{35}" + _R)),
    Family("resend", re.compile(_L + r"re_[A-Za-z0-9]{6,}_[A-Za-z0-9]{16,}" + _R), mixed=True),
    Family("posthog", re.compile(_L + r"ph[cx]_[A-Za-z0-9]{30,}" + _R), mixed=True),
    Family("sentry", re.compile(_L + r"sntry[su]_[A-Za-z0-9+/=_\-]{20,}" + _R)),
    Family("slack", re.compile(_L + r"xox[abposr]-[A-Za-z0-9\-]{10,}" + _R), mixed=True),
    Family("telegram", re.compile(_L + r"\d{8,10}:[A-Za-z0-9_\-]{35}" + _R), mixed=True),
    Family("jwt", re.compile(_L + r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}" + _R)),
    # A name with a password in it and its value: `DB_PASSWORD=…`, `password: …`,
    # `"password": "…"`, `--db-password=…`. The value is the whole of it, signs
    # and all; only the value is taken, so the reader still sees what it was.
    Family("password", re.compile(
        r"(?i)" + _NAME_START + r"(?P<n>(?:--?" + _SIDE + r"|[A-Za-z0-9_]{0,64})(?:passw(?:or)?d|pwd)"
        r"[A-Za-z0-9_]{0,64})['\"]?\s*[=:]\s*" + _PW_VALUE), check=_password_like),
    # `OPENAI_API_KEY=...`, `"client_secret": "..."`, and a password the family
    # above would not take. Only the value is taken; the name stays.
    Family("secret", re.compile(
        r"(?i)" + _NAME_START + r"(?P<n>" + _SIDE + r"(?:api[_\-]?key|secret|token|passw(?:or)?d|pwd"
        r"|access[_\-]?key)" + _SIDE + r")['\"]?\s*[=:]\s*['\"]?(?P<v>[A-Za-z0-9_\-/+=.]{12,})"), mixed=True),
    # An app password (Google, Apple) is four groups of four small letters. The
    # shape alone is four short words, so it counts only with the words that
    # come with it: "app password" and the Turkish words for one (from the
    # pack) close by, or "gmail" or "password" followed by `:` or `=`.
    Family("apppassword", re.compile(
        r"(?:(?i:\b(?:" + _APP_WORDS + r"))[^\n]{0,40}?|(?i:\b(?:gmail|passw(?:or)?d))[^\n:=]{0,40}[:=]\s*['\"]?)"
        r"(?<![A-Za-z])(?P<v>[a-z]{4} [a-z]{4} [a-z]{4} [a-z]{4}|[a-z]{16})(?![A-Za-z])")),
    # A password piped into `sudo -S`: `echo pw | sudo -S …`, `printf '%s\n' 'pw' | sudo -S …`.
    Family("password", re.compile(
        r"(?:\becho(?:\s+-n)?|\bprintf\s+(?:'[^']*'|\"[^\"]*\"))\s+(['\"]?)(?P<v>[^\s'\"|]+)\1"
        r"\s*\|\s*sudo\b[^|\n]*?\s-S\b"), check=lambda v: not v.startswith("$")),
    # A login password handed to `security unlock-keychain -p …`.
    Family("password", re.compile(r"\bunlock-keychain\s+-p\s+(['\"]?)(?P<v>[^\s'\"]+)\1"),
           check=lambda v: not v.startswith("$")),
    # A password said in a sentence, in Turkish (the pack's words) or English:
    # "password is …", `pass=…`. The word and the value are kept apart by `:`,
    # `=` or "is" (or its Turkish equivalent) — a Turkish possessive by a
    # space is enough — and never by a hyphen: `password-change-keeps-…` is a
    # branch, `find-generic-password` a command, `1Password` a product. On
    # 5 Nov 2026 the scrub had turned some ten thousand of those into
    # placeholders. The value itself must pass `_password_like`.
    Family("password", re.compile(
        r"(?i)(?<![A-Za-z0-9" + _TR_LETTERS + r"\-])"
        r"(?:" + _TR_SAID +
        r"passw(?:or)?d(?:\s*[:=]\s*|\s+is\s+)"
        r"|(?:pwd|pw|pass)\s*[:=]\s*)" + _PW_VALUE), check=_password_like),
    # The pack's words followed by `=` or `:`: the person wrote outright that a
    # password comes next, so a value of letters alone counts as well. The
    # English words are left out, `password: string` being code. The lookbehind
    # keeps only the pack's `:`/`=` separator, not its space-separated forms.
    *([Family("password", re.compile(
        r"(?i)(?<![A-Za-z0-9" + _TR_LETTERS + r"\-])(?:" + _TR_SAID_ONLY + r")(?<=[:=])\s*" + _PW_VALUE),
        check=_typed_value)]
      if _TR_SAID_ONLY else []),
]

# Spans nothing is looked for in: an inline image is long, random, and not a
# key, and a placeholder already written must not be caught a second time.
_DATA_URL = re.compile(r"data:[\w.+\-]+/[\w.+\-]+;base64,[A-Za-z0-9+/=]+")
# `API_KEY_PATH=/Users/me/AuthKey.p8` names where a key lives, not the key.
_WHERE = re.compile(r"(?i)(?:path|file|dir)$")
_PLACEHOLDER = re.compile(r"\[secret [a-z]+ " + re.escape(SERVICE_PREFIX) + r"[^\]]{0,1024}+\]")


@dataclass(frozen=True)
class Hit:
    kind: str
    start: int
    end: int
    value: str

    @property
    def service(self) -> str:
        return service_for(self.kind, self.value)


def _bytes(value: str) -> bytes:
    """The value as UTF-8, a half surrogate pair (an emoji cut in two) included."""
    return value.encode("utf-8", "surrogatepass")


def fingerprint(value: str) -> str:
    return hashlib.sha256(_bytes(value)).hexdigest()[:8]


def service_for(kind: str, value: str) -> str:
    return f"{SERVICE_PREFIX}{kind}-{fingerprint(value)}"


def comes_back_as_hex(value: str) -> bool:
    """Whether `security find-generic-password -w` prints `value` as hex digits: it
    does for any value that is not printable ASCII, a PEM block's newlines or a
    letter such as `\u015f` included."""
    return not all(" " <= c <= "~" for c in value)


def placeholder(kind: str, service: str, stored: bool = True, value: str = "") -> str:
    """The pointer that stands where the key was. Given the value, the command
    in it decodes what `security` prints as hex, so that it hands on the key
    itself."""
    if stored:
        decode = " | xxd -r -p" if comes_back_as_hex(value) else ""
        return (f"[secret {kind} {service} — read with: security find-generic-password -s {service} "
                f"-w{keychain.hint()}{decode}]")
    return f"[secret {kind} {service} — not saved: the keychain refused it]"


#: What a person calls each family, for the places that show a placeholder as a
#: line of text: a chat's title and the preview under it in the list.
NAMES = {
    "openai": "OpenAI key", "anthropic": "Anthropic key", "github": "GitHub token",
    "cfpat": "Cloudflare token", "aws": "AWS key", "google": "Google key", "stripe": "Stripe key",
    "resend": "Resend key", "posthog": "PostHog key", "sentry": "Sentry token", "slack": "Slack token",
    "telegram": "Telegram bot token", "jwt": "token", "pem": "private key", "secret": "secret",
    "password": "password", "apppassword": "app password",
}


def shown(text: str) -> str:
    """The text with each placeholder as `🔒 OpenAI key`: for a title or a preview,
    where the pointer the agent needs is a line of noise, and a cut at 200
    characters would leave half of one."""
    return _PLACEHOLDER.sub(lambda m: "🔒 " + NAMES.get(m.group(0).split(" ")[1], "secret"), text or "")


def _mixed(value: str) -> bool:
    return any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


class _Spans:
    """Spans of a text already claimed, sorted and apart, so that asking whether
    one more overlaps them costs the same however many there are."""

    def __init__(self) -> None:
        self.starts: list[int] = []
        self.ends: list[int] = []

    def overlaps(self, start: int, end: int) -> bool:
        i = bisect.bisect_right(self.starts, start)
        return (i > 0 and self.ends[i - 1] > start) or (i < len(self.starts) and self.starts[i] < end)

    def add(self, start: int, end: int) -> None:
        i = bisect.bisect_right(self.starts, start)
        self.starts.insert(i, start)
        self.ends.insert(i, end)


def find(text: str) -> list[Hit]:
    """Every key in `text`, in order, none overlapping another."""
    if not text:
        return []
    taken = _Spans()
    for rx in (_DATA_URL, _PLACEHOLDER):
        for m in rx.finditer(text):
            if not taken.overlaps(*m.span()):
                taken.add(*m.span())
    hits: list[Hit] = []
    for fam in FAMILIES:
        group = "v" if "v" in fam.pattern.groupindex else 0
        for m in fam.pattern.finditer(text):
            start, end = m.span(group)
            value = m.group(group)
            # A bare value, or a quoted one whose quote never closed.
            if "q" in fam.pattern.groupindex and (not m.group("q") or text[end:end + 1] != m.group("q")):
                value = _bare(value)
                end = start + len(value)
                if not value:
                    continue
            if fam.mixed and not _mixed(value):
                continue
            if fam.check is not None and not fam.check(value):
                continue
            if "n" in fam.pattern.groupindex and _WHERE.search(m.group("n")):
                continue
            if taken.overlaps(start, end):
                continue
            taken.add(start, end)
            hits.append(Hit(fam.kind, start, end, value))
    return sorted(hits, key=lambda h: h.start)


def _replace(text: str, hits: list[Hit], render) -> str:
    out, pos = [], 0
    for h in hits:
        out.append(text[pos:h.start])
        out.append(render(h))
        pos = h.end
    out.append(text[pos:])
    return "".join(out)


def mask(text: str) -> str:
    """`text` with every key replaced by its placeholder. Stores nothing."""
    hits = find(text)
    if not hits:
        return text
    return _replace(text, hits, lambda h: placeholder(h.kind, h.service, value=h.value))


class KeychainError(Exception):
    """The keychain would not take a value. The message never contains it."""


class Keychain:
    """The macOS login keychain, as much of it as this needs: one upsert.

    The value is handed to `security` on stdin, hex-encoded, so it is never on
    a command line where `ps` would show it, and a PEM block's newlines need no
    quoting. `-U` updates an item that is already there, so storing the same
    key twice leaves one item.
    """

    def __init__(self, account: str = ACCOUNT, timeout: float = 10.0) -> None:
        self.account = account
        self.timeout = timeout
        self.stored: set[str] = set()   # services written by this process

    # `security -i` reads a line into a 4 KB buffer and runs the rest as the next command:
    # a value past ~2 KB (hex doubles it) was stored cut short and the call exited 1. Five
    # keys sat in transcripts for four weeks that way, and capture() masked a long key in a
    # message after the keychain had kept only its first half (night watch A90, 6 Nov 2026).
    # Such a value goes on `security`'s argv instead, hex-encoded, for the few milliseconds
    # the call lives. The other ways out are worse: the `-w` prompt on stdin keeps 128 bytes,
    # and writing through Security.framework makes Python the item's trusted app, so every
    # later `security find-generic-password` opens a keychain dialog on the Mac's screen.
    LINE_MAX = 4000

    def store(self, service: str, value: str) -> None:
        if service in self.stored:
            return
        # The keychain file, when one is named, goes last (keychain.py); on the
        # `-i` line it is quoted the way `security`'s own reader unquotes it.
        named = keychain.args()
        line = (f"add-generic-password -U -a {self.account} -s {service} -l {service} "
                f"-X {_bytes(value).hex()}{_interactive_word(named)}\n")
        if len(line) > self.LINE_MAX:
            self._run(["/usr/bin/security", "add-generic-password", "-U", "-a", self.account,
                       "-s", service, "-l", service, "-X", _bytes(value).hex(), *named], None)
            self.stored.add(service)
            return
        self._run(["/usr/bin/security", "-i"], line)
        self.stored.add(service)

    def _run(self, args: list[str], stdin: str | None) -> None:
        try:
            r = subprocess.run(args, input=stdin, capture_output=True, text=True,
                               timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise KeychainError(f"security could not run: {type(exc).__name__}") from None
        if r.returncode != 0:
            # Only the exit code: on a cut line stderr repeats part of the value.
            raise KeychainError(f"security exited {r.returncode}")


def _interactive_word(named: list[str]) -> str:
    """The keychain file as the last word of a `security -i` line, or ""."""
    if not named:
        return ""
    return ' "' + named[0].replace("\\", "\\\\").replace('"', '\\"') + '"'


_default: Keychain | None = None


def default_keychain() -> Keychain:
    global _default
    if _default is None:
        _default = Keychain()
    return _default


@dataclass
class Captured:
    text: str
    hits: list[Hit] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)   # services the keychain refused


def capture(text: str, keychain=None) -> Captured:
    """Store every key in `text` and return the text with placeholders instead.

    A key the keychain will not take is masked all the same — losing it from
    the message is better than keeping it there — and the failure is logged
    by service name, never by value.
    """
    hits = find(text)
    if not hits:
        return Captured(text)
    keychain = keychain or default_keychain()
    failed: list[str] = []
    for h in hits:
        service = h.service
        if service in failed:
            continue
        try:
            keychain.store(service, h.value)
        except Exception as exc:
            failed.append(service)
            log.warning("could not keep %s in the keychain: %s", service,
                        exc if isinstance(exc, KeychainError) else type(exc).__name__)
    masked = _replace(text, hits, lambda h: placeholder(h.kind, h.service, h.service not in failed, h.value))
    return Captured(masked, hits, failed)
