"""Keep secret values out of everything a human or another ticket ever reads.

The triage session is allowed to look at the keychain, 1Password and cloud accounts, so
its answers may well contain a live credential. Its prompt tells it to write the value
where the worker can use it and to report only the location — but a prompt is a request,
not a guarantee. This module is the guarantee: every string that comes out of a triage
run passes through `scrub` before it becomes a note, an event, an escalation, a
notification or the stored report.

Redacting too much is cheap (the worker still gets told where the value lives); leaking
once is not, because a notification leaves this Mac.
"""
from __future__ import annotations

import re

MASK = "«redacted»"

# a PEM block, however many lines it spans. Its body never holds five dashes in a row, so
# a run of BEGIN lines without an END is read once, not once from each of them.
_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?>[^-]*(?:-(?!----)[^-]*)*)"
                  r"-----END [A-Z0-9 ]*PRIVATE KEY-----")

_CREDENTIAL_WORDS = (r"(?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|token|secret"
                     r"|password|passwd|pwd|credential|bearer|private[_-]?key)")

# "CF_API_TOKEN=abc123", "password: hunter2nothanks", '"client_secret": "…"', "the token
# is eyJ...". A name is at most 64 word characters either side of the word in it, and starts
# where a word does: a long line is then read once, not once from every place in it.
_LABELLED = re.compile(
    r"(?i)(?<![A-Za-z0-9_])([A-Za-z0-9_]{0,64}" + _CREDENTIAL_WORDS + r"[A-Za-z0-9_]{0,64})"
    r"(['\"]?\s*[:=]\s*|\s+is\s+)(['\"]?)([^\s'\",;]{4,})")

# an HTTP credential after its header or scheme, whatever its shape: "Authorization: Bearer
# 9f8e…", "Authorization: token …", "Bearer tok_…", "Basic dXNlcjpwYXNz"
_AUTHORIZATION = re.compile(
    r"(?i)(\bauthorization['\"]?\s*[:=]\s*['\"]?(?:[A-Za-z]+\s+)?)([^\s'\",;]{6,})")
_SCHEME = re.compile(r"(?i)(\b(?:bearer|basic)\s+)([A-Za-z0-9._~+/\-]{6,}=*)")

# "--token 9f8e…", "--db-password=…": a flag that names a credential, and its value. One
# that names where the value is (`--token-file`, `--password-stdin`) is left alone.
_FLAG = re.compile(
    r"(?i)(?<![A-Za-z0-9_\-])(--?[A-Za-z0-9_\-]{0,64}" + _CREDENTIAL_WORDS + r"[A-Za-z0-9_\-]{0,64})"
    r"(\s+|=)(['\"]?)([^\s'\"]{4,})")
_FLAG_NAMES_A_PLACE = re.compile(r"(?i)(?:file|path|dir|stdin|env|name|id)$")

# "postgres://user:hunter2@db": the password in a URL
_URL_PASSWORD = re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]{0,31}://[^\s/:@'\"]{0,256}:)([^\s/@'\"]{1,256})(?=@)")

# commands that carry a password on the command line or pipe one into sudo -S
_UNLOCK_KEYCHAIN = re.compile(r"(\bunlock-keychain\s+-p\s+)(['\"]?)([^\s'\"]+)(\2)")
_SUDO_STDIN = re.compile(
    r"((?:\becho(?:\s+-n)?|\bprintf\s+(?:'[^']*'|\"[^\"]*\"))\s+)(['\"]?)([^\s'\"|]+)"
    r"(\2\s*\|\s*sudo\b[^|\n]*?\s-S\b)")
_APP_PASSWORD = re.compile(
    r"((?:(?i:\bapp(?:lication)?[ \-]?(?:specific )?passw(?:or)?d)[^\n]{0,40}?|"
    r"(?i:\b(?:gmail|passw(?:or)?d))[^\n:=]{0,40}[:=]\s*['\"]?))"
    r"(?<![A-Za-z])([a-z]{4} [a-z]{4} [a-z]{4} [a-z]{4}|[a-z]{16})(?![A-Za-z])")

# shapes that are a credential and nothing else, whatever they are called
_PREFIXED = re.compile(
    r"(?<![A-Za-z0-9_\-])(?:sk-ant-[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{12,}"
    r"|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{16,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|cfpat[-_][A-Za-z0-9_-]{10,}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[0-9A-Z]{12,}|AIza[0-9A-Za-z_-]{20,}"
    r"|re_[A-Za-z0-9]{6,}_[A-Za-z0-9]{16,}|ph[cx]_[A-Za-z0-9]{30,}"
    r"|sntry[su]_[A-Za-z0-9+/=_-]{20,}|\d{8,10}:[A-Za-z0-9_-]{35}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*)")

# anything long and random-looking. '/' is not in the class, so a path or an op://
# reference is read as its separate short segments and survives; a '.' does not shield a
# token either side of it, because a sentence ends in one.
_CANDIDATE = re.compile(r"(?<![A-Za-z0-9_\-])[A-Za-z0-9+=_\-]{24,}(?![A-Za-z0-9_\-])")


# an ordinary word, short enough that nobody would use it as a credential. After `=` or
# `:` a value is a value whatever it looks like, but "the token is stored in 1Password" is
# a sentence, and blanking "stored" out of it turns a pointer into a riddle.
def _is_prose(word: str) -> bool:
    return word.isalpha() and len(word) <= 12


def _labelled(m: re.Match) -> str:
    """Keep the label, drop the value — unless the connector was the word "is" and what
    follows reads like the next word of a sentence rather than a credential."""
    connector, value = m.group(2), m.group(4)
    if "=" not in connector and ":" not in connector and _is_prose(value):
        return m.group(0)
    return f"{m.group(1)}{connector}{m.group(3)}{MASK}"


def _schemed(m: re.Match) -> str:
    """Keep the header and scheme, drop the credential; "Bearer tokens are…" and "the
    Authorization: header" are prose."""
    return m.group(0) if _is_prose(m.group(2)) else f"{m.group(1)}{MASK}"


def _flagged(m: re.Match) -> str:
    """Keep the flag, drop its value; not when the flag names where the value is, the
    word after it is another flag or a variable, or it is prose ("the --token flag")."""
    name, value = m.group(1), m.group(4)
    if _FLAG_NAMES_A_PLACE.search(name) or value[0] in "-$" or (m.group(2) != "=" and _is_prose(value)):
        return m.group(0)
    return f"{name}{m.group(2)}{m.group(3)}{MASK}"


def _is_slug(s: str) -> bool:
    """Lowercase words (and the odd number) joined by - or _: a branch name, a worktree
    directory, a keychain item. Long, hyphenated and letters-with-digits, so it looks
    exactly like a token to the rule below — and it is the pointer a triage note exists to
    carry, so `.../wt/11-ustabasi-worker-asks-hermes-first/.env.ustabasi` has to
    come out the other side whole. A credential is not written this way: it has capitals,
    or a chunk that mixes letters and digits, or no separators at all."""
    parts = re.split(r"[-_]", s)
    if len(parts) < 3:
        return False
    words = 0
    for part in parts:
        if not part or len(part) > 16:
            return False
        if part.isdigit():
            continue
        if not (part.isalpha() and part.islower()):
            return False
        words += 1
    return words >= 2


def _looks_random(s: str) -> bool:
    """A long run of characters that a person would not have typed on purpose."""
    if not any(c.isdigit() for c in s) or not any(c.isalpha() for c in s):
        return False
    if re.fullmatch(r"[0-9a-f]+", s):
        return False  # a git sha or a hex digest: names a thing, does not open one
    if _is_slug(s):
        return False
    return any(c.isupper() for c in s) or "_" in s or "-" in s


def scrub_text(text: str) -> str:
    out = _PEM.sub(MASK, text)
    out = _PREFIXED.sub(MASK, out)
    out = _UNLOCK_KEYCHAIN.sub(
        lambda m: m.group(0) if m.group(3).startswith("$") else f"{m.group(1)}{m.group(2)}{MASK}{m.group(4)}",
        out,
    )
    out = _SUDO_STDIN.sub(
        lambda m: m.group(0) if m.group(3).startswith("$") else f"{m.group(1)}{m.group(2)}{MASK}{m.group(4)}",
        out,
    )
    out = _APP_PASSWORD.sub(lambda m: f"{m.group(1)}{MASK}", out)
    out = _AUTHORIZATION.sub(_schemed, out)
    out = _SCHEME.sub(_schemed, out)
    out = _URL_PASSWORD.sub(lambda m: f"{m.group(1)}{MASK}", out)
    out = _FLAG.sub(_flagged, out)
    out = _LABELLED.sub(_labelled, out)
    return _CANDIDATE.sub(lambda m: MASK if _looks_random(m.group(0)) else m.group(0), out)


def scrub(obj):
    """Same, over a whole structured result: strings, lists, dicts, keys included."""
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    return obj
