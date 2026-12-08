"""A plan's windows, asked for instead of waited for.

Claude Code only reports its windows while a turn is running, so between turns
the newest reading there is can be days old — and a sign-in that is spent from
another computer, or from claude.ai, never reports here at all. The service
answers the same question directly: it is what the CLI's own `/usage` reads,
and the figure on the subscription's settings page.

The sign-in's token is read where the CLI keeps it and used as it is. It is
never refreshed from here: refresh tokens are single-use, and spending one
would sign the CLI out. A token that has run out means no reading until the
CLI has next run, and the last one a turn reported stays.

A Gemini sign-in is asked through its own CLI, `agy usage --json`, which costs
no model turn: the Gemini models' 5-hour and weekly buckets, read as Claude's
five_hour and seven_day windows, so the pool and the clients weigh them alike.
"""
from __future__ import annotations

import json
import hashlib
import time
import urllib.error
import urllib.request
from datetime import datetime

from . import accounts as acct

URL = "https://api.anthropic.com/api/oauth/usage"
WINDOWS = ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet")
TIMEOUT_S = 4.0
#: agy's buckets, by window, as the windows Divan knows.
GEMINI_WINDOWS = {"5h": "five_hour", "weekly": "seven_day"}
#: The bucket group a Gemini chat spends: Divan runs agy's Gemini models; its
#: Claude ones are another group of their own.
GEMINI_GROUP = "Gemini Models"
#: After a 429 a sign-in is not asked again for at least this long. Tools that
#: kept asking every 30-60 s were held at 429 for hours.
BACKOFF_S = 600.0
_quiet_until: dict[str, float] = {}


def _service(a: acct.Account) -> str:
    """The keychain item a sign-in lives in: the CLI's own name, and for a
    config folder that is not its usual one, that folder's hash after it."""
    return acct.keychain_service(a)


def _token(a: acct.Account, now: float) -> str | None:
    """The newest token this sign-in has that still works. The file and the
    keychain can both hold one, and the older of them is usually dead."""
    raws: list[str] = []
    try:
        raws.append(acct._cred_path(a).read_text(encoding="utf-8"))
    except OSError:
        pass
    kept = acct._keychain_read(_service(a))
    if kept:
        raws.append(kept)
    best: tuple[float, str] | None = None
    for raw in raws:
        try:
            o = json.loads(raw).get("claudeAiOauth") or {}
            token, ends = o.get("accessToken"), float(o.get("expiresAt") or 0) / 1000
        except (ValueError, TypeError, AttributeError):
            continue
        if token and ends > now + 30 and (best is None or ends > best[0]):
            best = (ends, token)
    return best[1] if best else None


def rows(body: dict) -> list[dict]:
    """The service's answer as window rows, in the shape a turn reports them:
    a share of the window rather than a percentage, and a clock in seconds."""
    out = []
    for window in WINDOWS:
        w = body.get(window)
        if not isinstance(w, dict) or not isinstance(w.get("utilization"), (int, float)):
            continue
        try:
            resets = datetime.fromisoformat(str(w.get("resets_at"))).timestamp()
        except ValueError:
            resets = None
        out.append({"window": window, "utilization": float(w["utilization"]) / 100, "resets_at": resets})
    return out


def wait_s(a: acct.Account) -> float:
    """How long `read` may take for this sign-in."""
    return acct.AGY_TIMEOUT_S + 1 if a.provider == "gemini" else TIMEOUT_S + 1


def gemini_rows(data: dict) -> list[dict]:
    """`agy usage --json`'s answer as window rows. A bucket's `remaining_fraction`
    is what is left; its `reset_time` has no meaning until the bucket was first
    spent from (the epoch)."""
    groups = ((data.get("command") or {}).get("data") or {}).get("groups") or []
    out = []
    for g in groups:
        if not isinstance(g, dict) or g.get("name") != GEMINI_GROUP:
            continue
        for b in g.get("buckets") or []:
            window = GEMINI_WINDOWS.get(b.get("window")) if isinstance(b, dict) else None
            left = b.get("remaining_fraction") if window else None
            if not isinstance(left, (int, float)):
                continue
            try:
                resets = datetime.fromisoformat(str(b.get("reset_time")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                resets = None
            out.append({"window": window, "utilization": max(0.0, min(1.0, 1.0 - float(left))),
                        "resets_at": resets if resets and resets > 0 else None})
    return out


def read(a: acct.Account) -> list[dict]:
    """Ask the service where this sign-in's plan stands. Never raises; nothing
    to say is an empty list."""
    if a.provider == "gemini":
        data, _ = acct.agy_usage(a)
        return gemini_rows(data) if data else []
    if a.provider != "claude" or (a.api_key and not acct.is_oauth_token(a.api_key)):
        return []
    token = a.api_key.strip() if a.api_key else _token(a, time.time())
    if not token:
        return []
    now = time.time()
    # A replaced sign-in must not inherit the previous token's 429 backoff;
    # a late response from that token must not restore it on the new login.
    key = hashlib.sha256(token.encode()).hexdigest()
    if _quiet_until.get(key, 0.0) > now:
        return []
    req = urllib.request.Request(URL, headers={
        "Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429:
            try:
                wait = float(e.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0.0
            _quiet_until[key] = now + max(wait, BACKOFF_S)
        return []
    except Exception:
        return []
    return rows(body) if isinstance(body, dict) else []
