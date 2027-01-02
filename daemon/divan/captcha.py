"""A captcha, handed to the phone to solve.

An agent driving a browser gets stopped by a captcha it is not meant to solve —
the box exists to ask whether a person is there, and the honest answer is to
fetch one. Until now that meant a screenshot in the chat and "which number on
the ruler is the gap at?" typed back. This is the proper version of that.

The agent runs `divan captcha` and waits. The daemon attaches to the browser
over the DevTools protocol, finds the captcha box on the page, and the phone is
told. What the phone sees is that box alone, cut out of the page and drawn big,
a few frames a second; what the person touches inside it goes back to the
browser as the same touch at the same spot. When the box is gone or the page
has its token, the agent's command returns and it carries on.

Everything goes through the browser, not the screen: frames are
Page.captureScreenshot with a clip, input is Input.dispatchMouseEvent. So it
works for a headless browser and a window behind other windows alike, and needs
neither the remote-control switch nor Accessibility.

Two things that matter and are easy to undo by accident:

* Runtime.enable is never sent. It is the classic tell that a page is being
  automated, and the box we are here for is the thing looking for tells.
  Runtime.evaluate works without it.
* A touch can only land inside the box being shown. The phone is handed a
  captcha, not a browser.

The same desk serves every *handover* (`divan handover`): a captcha, a site's
sign-in page where the person types their own password (`login`), and a page
asking for a code from an authenticator app or an e-mail (`code`). A login or
a code is shown as the whole visible page, as the person would see it in a
browser of their own, and typed text goes in with Input.insertText. What the person typed
goes to the page and nowhere else: not into a log line, an event, an answer or
the agent's output. The agent hears only how it ended.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets as _secrets
import shutil
import socket
import stat
import struct
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

log = logging.getLogger("rac.captcha")

# The boxes we know by name. The first group are the widgets themselves (an
# iframe each); the second are the in-page sliders and puzzles some sites draw
# without one. A site nobody listed is what `selector` on the command is for.
FRAME_SELECTORS = [
    'iframe[src*="recaptcha/api2"]', 'iframe[src*="recaptcha/enterprise"]',
    'iframe[src*="hcaptcha.com"]', 'iframe[src*="challenges.cloudflare.com"]',
    'iframe[src*="arkoselabs"]', 'iframe[src*="funcaptcha"]',
    'iframe[src*="captcha-delivery.com"]', 'iframe[src*="geo.captcha"]',
    'iframe[title*="captcha" i]', 'iframe[title*="challenge" i]',
]
PAGE_SELECTORS = [
    '.geetest_panel_box', '.geetest_box', '.geetest_holder', '#captcha-container',
    'awswaf-captcha', '.nc-container', '#nc_1_wrapper', '.tcaptcha-transform',
    '.captcha_verify_container', '[id*="captcha" i][class*="slider" i]',
]
# The token a solved widget leaves in the page. Seeing one is the surest sign
# the work is done, before the box has had time to go away.
TOKEN_JS = """(() => [...document.querySelectorAll(
  'textarea[name="g-recaptcha-response"],textarea[name="h-captcha-response"],'
  + 'input[name="cf-turnstile-response"],input[name="g-recaptcha-response"]')]
  .some(e => (e.value || '').length > 20))()"""

#: How long a captcha is held open before the agent is told nobody came.
DEFAULT_TIMEOUT_S = 10 * 60
#: How often the page is looked at for the box going away.
WATCH_EVERY_S = 1.5
#: Looks in a row with no box before it counts as gone (a challenge reloads).
GONE_AFTER = 3
#: Room left around the box, in CSS pixels, so its edge can be touched.
PAD = 6
#: How long a box found on the page is trusted before it is looked for again.
BOX_FRESH_S = 0.6
#: Width of a frame the phone is sent, in image pixels. A captcha's pictures
#: read fine at this size, and every extra pixel is latency over a tailnet.
FRAME_W = 720
QUALITY = 62
#: How long an answer of "nothing changed" waits before it is given.
SAME_PAUSE_S = 0.08
#: A viewer that has not asked for this long is taken to hold no picture: its
#: screen went away, and whatever asks next under its name is drawn afresh. A
#: viewer that is looking asks several times a second.
VIEWER_IDLE_S = 3.0
#: The most text one input action may carry. A password manager's generated
#: passwords run to 64 characters and more, a passphrase longer still.
TEXT_MAX = 1024
#: The most one scroll moves the page, in CSS pixels each way: a few screens.
SCROLL_MAX = 3000

#: What a person can be handed. A captcha is the box alone; the other two are
#: the page, for the person's own sign-in details or a one-time code.
REASONS = ("captcha", "login", "code")
#: How a handover ended, as the agent and the chat are told: the desk's own
#: states, folded into the three an agent acts on.
OUTCOMES = {"solved": "done", "cancelled": "cancelled", "timeout": "timeout", "gone": "cancelled"}

# The field the page has the focus on, where it is in the viewport, and whether
# it is a password field. Never its value. Called with `follow`, a field
# scrolled out of the window is brought back into it first, so the page
# follows the person from field to field on a long form; without it (after the
# person scrolled the page) it is left where they put it. A field inside a
# frame of another site (an Apple ID sign-in) cannot be read from here: the
# frame stands for it, so the phone's keyboard still comes up for it.
FOCUS_JS = """((follow) => {
  let e = document.activeElement;
  while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
  if (!e || e === document.body) return null;
  const tag = (e.tagName || '').toLowerCase();
  if (!(tag === 'input' || tag === 'textarea' || tag === 'iframe' || e.isContentEditable)) return null;
  let r = e.getBoundingClientRect();
  if (follow && (r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth)) {
    e.scrollIntoView({block: 'center', inline: 'nearest'});
    r = e.getBoundingClientRect();
  }
  return {x: r.left, y: r.top, w: r.width, h: r.height,
          secret: tag === 'input' && (e.type || '').toLowerCase() === 'password'};
})"""
#: What lands at a place on the picture, and so belongs to the frame it was
#: made on. A key or text goes to the focused field whatever was shown since.
PLACED = ("tap", "drag", "scroll")


def parse_until(until: str | None) -> tuple[str, str] | None:
    """`url:SUBSTR`, `selector:CSS` or `gone`, as (kind, value). None for
    no condition at all."""
    u = (until or "").strip()
    if not u:
        return None
    if u == "gone":
        return ("gone", "")
    kind, _, value = u.partition(":")
    if kind in ("url", "selector") and value.strip():
        return (kind, value.strip())
    raise CaptchaError("bad_until", "--until is url:SUBSTRING, selector:CSS or gone")


class CaptchaError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ── finding the browser ──────────────────────────────────────────────────────

def _port_owned(port: int) -> bool:
    """Whether the IPv4 loopback listener on `port` belongs to this OS user."""
    if not isinstance(port, int) or not (0 < port < 65536):
        return False
    if not hasattr(os, "getuid"):
        return True
    uid = os.getuid()
    if Path("/proc/net/tcp").is_file():
        loop4 = f"{struct.unpack('=I', socket.inet_aton('127.0.0.1'))[0]:08X}"
        valid = {
            "/proc/net/tcp": {loop4, "00000000"},
            "/proc/net/tcp6": {"0" * 32, f"0000000000000000FFFF0000{loop4}"},
        }
        owners: set[int] = set()
        for table, addrs in valid.items():
            try:
                lines = Path(table).read_text().splitlines()[1:]
            except OSError:
                continue
            for line in lines:
                parts = line.split()
                if len(parts) <= 7 or parts[3] != "0A":
                    continue
                addr_hex, _, port_hex = parts[1].partition(":")
                try:
                    if int(port_hex, 16) == port and addr_hex.upper() in addrs:
                        owners.add(int(parts[7]))
                except ValueError:
                    continue
        return owners == {uid}
    lsof = shutil.which("lsof", path=f"{os.environ.get('PATH', '')}:/usr/sbin:/sbin")
    if lsof is None:
        return False
    try:
        out = subprocess.run([lsof, "-nP", "-a", "-u", str(uid), f"-i4TCP:{port}", "-sTCP:LISTEN", "-F", "un"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return False
    seen = set(out.splitlines())
    return f"u{uid}" in seen and bool(seen & {f"n127.0.0.1:{port}", f"n*:{port}"})


def _local_ws(ws_url: str, port: int) -> bool:
    """Whether a tab's debugger socket stays on 127.0.0.1 and the chosen port."""
    try:
        u = urllib.parse.urlsplit(str(ws_url or ""))
    except ValueError:
        return False
    return (u.scheme == "ws" and u.hostname == "127.0.0.1" and u.port == port
            and not u.username and not u.password)


def debug_ports() -> list[int]:
    """Every DevTools port a browser of this user is listening on.

    Read off the command lines of this user's running browsers. A browser
    started with `--remote-debugging-port=0` picked its own port and wrote it
    in its profile's DevToolsActivePort, so that file is read when owned by
    this user."""
    cmd = ["ps", "-U", str(os.getuid()), "-o", "args="] if hasattr(os, "getuid") else ["ps", "-Ao", "args"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    ports: list[int] = []
    for line in out.splitlines():
        m = re.search(r"--remote-debugging-port=(\d+)", line)
        if not m or "--type=" in line:
            continue
        port = int(m.group(1))
        if port == 0:
            d = re.search(r"--user-data-dir=(\S+)", line)
            try:
                if d:
                    active = Path(d.group(1)).joinpath("DevToolsActivePort")
                    if hasattr(os, "getuid"):
                        st = active.lstat()
                        if stat.S_ISLNK(st.st_mode) or st.st_uid != os.getuid():
                            active = None
                    port = int(active.read_text().split()[0]) if active is not None else 0
            except Exception:
                port = 0
        if 0 < port < 65536 and port not in ports:
            ports.append(port)
    return ports


def pages(port: int) -> list[dict]:
    port = int(port)
    if not _port_owned(port):
        raise CaptchaError("no_browser", f"port {port} is not a browser of this user")
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as r:
        return [t for t in json.load(r)
                if t.get("type") == "page" and _local_ws(t.get("webSocketDebuggerUrl", ""), port)]


# ── one page, over CDP ───────────────────────────────────────────────────────

class Page:
    """A DevTools connection to one tab. Only DOM, Page, Input and a bare
    Runtime.evaluate are ever sent."""

    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self.n = 0
        self.wait: dict[int, asyncio.Future] = {}
        self.pump_task: asyncio.Task | None = None
        self.lock = asyncio.Lock()          # one screenshot at a time

    async def connect(self) -> None:
        import websockets
        self.ws = await websockets.connect(self.ws_url, max_size=64 * 1024 * 1024, open_timeout=5)
        self.pump_task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                f = self.wait.pop(m.get("id"), None)
                if f and not f.done():
                    f.set_result(m)
        except Exception:
            pass
        finally:
            for f in self.wait.values():
                if not f.done():
                    f.set_exception(CaptchaError("browser_gone", "the browser tab went away"))
            self.wait.clear()

    async def __call__(self, method: str, timeout: float = 15, **params) -> dict:
        if self.ws is None:
            raise CaptchaError("browser_gone", "not connected to the browser")
        self.n += 1
        f = asyncio.get_running_loop().create_future()
        self.wait[self.n] = f
        try:
            await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        except Exception:
            self.wait.pop(self.n, None)
            raise CaptchaError("browser_gone", "the browser tab went away")
        m = await asyncio.wait_for(f, timeout)
        if "error" in m:
            raise CaptchaError("cdp", f"{method}: {m['error'].get('message')}")
        return m["result"]

    async def eval(self, expr: str):
        r = await self("Runtime.evaluate", expression=expr, returnByValue=True)
        return (r.get("result") or {}).get("value")

    async def close(self) -> None:
        if self.pump_task:
            self.pump_task.cancel()
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
        self.ws = None

    async def viewport(self) -> dict:
        m = await self("Page.getLayoutMetrics")
        css = m.get("cssVisualViewport") or m.get("visualViewport") or {}
        dev = m.get("visualViewport") or css
        dpr = (dev.get("clientWidth") or 1) / (css.get("clientWidth") or 1)
        return {"w": css.get("clientWidth", 0), "h": css.get("clientHeight", 0),
                "px": css.get("pageX", 0), "py": css.get("pageY", 0), "dpr": max(1.0, dpr)}

    async def boxes(self, extra: str | None = None, *, known: bool = True) -> list[dict]:
        """The boxes on this page that can be seen right now, in viewport
        coordinates, the largest first. A challenge parked off-screen
        (reCAPTCHA keeps its picture grid at top:-9999 between rounds) is not
        one of them."""
        # For a sign-in or code handover (`not known`), only the caller's own
        # selector is looked for; for a captcha, the caller's selector comes
        # first and the known widgets are a fallback when none matched.
        sels = ([extra] if extra else []) + ([", ".join(FRAME_SELECTORS + PAGE_SELECTORS)] if known else [])
        if not sels:
            return []
        doc = await self("DOM.getDocument", depth=-1, pierce=True)
        root = doc["root"]["nodeId"]
        vp = await self.viewport()
        seen: set[int] = set()
        for sel in sels:
            try:
                ids = (await self("DOM.querySelectorAll", nodeId=root, selector=sel))["nodeIds"]
            except CaptchaError:
                continue
            out: list[dict] = []
            for nid in ids:
                if nid in seen:
                    continue
                seen.add(nid)
                try:
                    q = (await self("DOM.getBoxModel", nodeId=nid))["model"]["border"]
                except CaptchaError:
                    continue
                x, y = min(q[0::2]), min(q[1::2])
                w, h = max(q[0::2]) - x, max(q[1::2]) - y
                if w < 20 or h < 20:
                    continue
                if x + w <= 0 or y + h <= 0 or x >= vp["w"] or y >= vp["h"]:
                    continue
                out.append({"node": nid, "x": x, "y": y, "w": w, "h": h, "sel": sel})
            if out:
                out.sort(key=lambda b: b["w"] * b["h"], reverse=True)
                return out
        return []

    async def current_url(self) -> str:
        """Where the tab is now. From the navigation history, which needs no
        script in the page."""
        h = await self("Page.getNavigationHistory", timeout=5)
        entries = h.get("entries") or []
        i = h.get("currentIndex", len(entries) - 1)
        return str(entries[i].get("url") or "") if 0 <= i < len(entries) else ""

    async def has(self, selector: str) -> bool:
        """Whether something on the page matches `selector` right now."""
        doc = await self("DOM.getDocument", depth=-1, pierce=True)
        try:
            r = await self("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=selector)
        except CaptchaError as exc:
            if exc.code == "browser_gone":
                raise
            return False
        return bool(r.get("nodeId"))

    async def focused(self, follow: bool = True) -> dict | None:
        """The rectangle of the field with the focus, in viewport CSS pixels,
        and whether it takes a password; None when no field has it."""
        try:
            r = await self("Runtime.evaluate", expression=f"{FOCUS_JS}({'true' if follow else 'false'})",
                           returnByValue=True, timeout=5)
        except CaptchaError as exc:
            if exc.code == "browser_gone":
                raise
            return None
        v = (r.get("result") or {}).get("value")
        if not isinstance(v, dict) or not v.get("w") or not v.get("h"):
            return None
        return {k: (float(v[k]) if k != "secret" else bool(v.get("secret")))
                for k in ("x", "y", "w", "h", "secret") if k in v}

    async def solved_token(self) -> bool:
        try:
            r = await self("Runtime.evaluate", expression=TOKEN_JS, returnByValue=True, timeout=5)
            return bool((r.get("result") or {}).get("value"))
        except Exception:
            return False


def _within(focus: dict | None, box: dict) -> dict | None:
    """The focused field in 0..1 across the box shown, for the phone to mark
    it and to hide what is typed into a password field. Never its value."""
    if not focus or not box.get("w") or not box.get("h"):
        return None
    if (focus["x"] + focus["w"] <= box["x"] or focus["x"] >= box["x"] + box["w"]
            or focus["y"] + focus["h"] <= box["y"] or focus["y"] >= box["y"] + box["h"]):
        return None
    return {"x": (focus["x"] - box["x"]) / box["w"], "y": (focus["y"] - box["y"]) / box["h"],
            "w": focus["w"] / box["w"], "h": focus["h"] / box["h"], "secret": bool(focus.get("secret"))}


# ── one captcha ──────────────────────────────────────────────────────────────

def site(url: str) -> str:
    """Where a page is, for the person about to type into it: the host of its
    address, a `blob:` page's being the one it was made on. "" for an address
    with no host of its own (about:blank, data:, a file). Never the page's
    title, which the page writes."""
    try:
        u = urllib.parse.urlsplit(url or "")
        if u.scheme == "blob":
            u = urllib.parse.urlsplit(u.path)
        if u.scheme in ("http", "https") and u.hostname:
            return u.hostname
    except ValueError:
        pass
    return ""


def _base(url: str) -> str:
    """An address without its query and fragment."""
    return url.split("#")[0].split("?")[0]


def url_reached(sub: str, url: str, start: str) -> bool:
    """Whether `--until url:SUB` holds at `url`, for a handover opened at
    `start`.

    A match already there when it opened is not the page moving on: a sign-in
    page at `/login?next=/home` has `/home` in it before anyone has typed a
    thing. Then only an address of another page with SUB in its own path (not
    in a query or a fragment) counts."""
    if not url or sub not in url:
        return False
    if sub not in start:
        return True
    here = _base(url)
    return sub in here and here != _base(start)


@dataclass
class Case:
    id: str
    chat_id: str | None
    port: int
    url: str
    title: str
    selector: str | None
    whole: bool
    page: Page
    box: dict | None = None          # what the last frame showed, viewport CSS px
    shown: dict[int, dict] = field(default_factory=dict)   # frame number -> its box
    seq: int = 0
    # viewer -> (digest of the last frame it was sent, when it last asked)
    sent: dict[str, tuple[str, float]] = field(default_factory=dict)
    box_at: float = 0.0
    state: str = "open"              # open | solved | gone | cancelled | timeout
    created: float = field(default_factory=time.time)
    deadline: float = 0.0
    done: asyncio.Event = field(default_factory=asyncio.Event)
    watcher: asyncio.Task | None = None
    reason: str = "captcha"          # captcha | login | code
    until: tuple[str, str] | None = None
    start_url: str = ""
    focus: dict | None = None        # the focused field, viewport CSS px (login, code)
    shown_host: str | None = None    # the host read for the last frame shown
    # The person scrolled the page: it is left where they put it, rather than
    # the focused field being brought back into the window, until a tap or a key.
    free: bool = False

    @property
    def outcome(self) -> str | None:
        """done | cancelled | timeout once it ended; None while open."""
        return None if self.state == "open" else OUTCOMES.get(self.state, "cancelled")

    def public(self) -> dict:
        return {"id": self.id, "chat_id": self.chat_id, "url": self.url, "title": self.title,
                "state": self.state, "created": self.created, "deadline": self.deadline,
                "reason": self.reason, "outcome": self.outcome}


class Desk:
    """The captchas waiting for a person, and the hands that reach them."""

    def __init__(self, tell: Callable[[str, Case], Awaitable[None]]):
        self.cases: dict[str, Case] = {}
        self._tell = tell

    def get(self, cid: str) -> Case:
        c = self.cases.get(str(cid or ""))
        if c is None:
            raise CaptchaError("no_captcha", "that captcha is no longer waiting")
        return c

    def open_cases(self) -> list[dict]:
        return [c.public() for c in self.cases.values() if c.state == "open"]

    async def open(self, *, port: int | None = None, chat_id: str | None = None,
                   selector: str | None = None, url_match: str | None = None,
                   whole: bool = False, timeout_s: float = DEFAULT_TIMEOUT_S,
                   reason: str = "captcha", until: str | None = None) -> Case:
        """Find the tab with the captcha (or the sign-in page, or the code
        prompt) and hold it for the phone.

        A login or a code is the whole page unless `selector` names the part
        of it to show. `until` says when it is over: the address containing a
        string, an element appearing, or (`gone`) the box going away; without
        it a captcha ends when its box goes and a login or code when the page
        leaves the address it was opened at."""
        if reason not in REASONS:
            raise CaptchaError("bad_reason", f"reason is one of {', '.join(REASONS)}")
        cond = parse_until(until)
        if reason != "captcha" and not selector:
            whole = True
        ports = [port] if port else await asyncio.to_thread(debug_ports)
        if not ports:
            raise CaptchaError("no_browser", "no browser on this computer has a DevTools port open"
                               " (start it with --remote-debugging-port)")
        tried: list[str] = []
        for p in ports:
            try:
                tabs = await asyncio.to_thread(pages, p)
            except Exception as exc:
                tried.append(f"{p}: {exc}")
                continue
            if url_match:
                tabs = [t for t in tabs if url_match in (t.get("url") or "")]
            for t in tabs:
                ws_url = t.get("webSocketDebuggerUrl") or ""
                if not _local_ws(ws_url, p):
                    continue
                if any(x.state == "open" and x.page.ws_url == ws_url for x in self.cases.values()):
                    continue
                pg = Page(ws_url)
                try:
                    await pg.connect()
                    found = [] if whole else await pg.boxes(selector, known=reason == "captcha")
                except Exception as exc:
                    await pg.close()
                    tried.append(f"{p} {t.get('url', '')[:60]}: {exc}")
                    continue
                if not found and not (whole and (url_match or len(tabs) == 1)):
                    await pg.close()
                    continue
                if any(x.state == "open" and x.page.ws_url == ws_url for x in self.cases.values()):
                    await pg.close()
                    continue
                c = Case(id=_secrets.token_hex(8), chat_id=chat_id, port=p, url=t.get("url", ""),
                         title=t.get("title", ""), selector=selector, whole=whole, page=pg,
                         deadline=time.time() + timeout_s, reason=reason, until=cond,
                         start_url=t.get("url", ""))
                # A hidden tab answers everything but a screenshot, which hangs.
                try:
                    await pg("Page.bringToFront")
                    if found:
                        await pg("DOM.scrollIntoViewIfNeeded", nodeId=found[0]["node"])
                except CaptchaError:
                    pass
                self.cases[c.id] = c
                c.watcher = asyncio.create_task(self._watch(c))
                log.info("%s %s opened on :%s %s (%s)", reason, c.id, p, c.url[:80],
                         found[0]["sel"] if found else "whole page")
                await self._tell("open", c)
                return c
        detail = f" ({'; '.join(tried[:3])})" if tried else ""
        if whole and not url_match:
            raise CaptchaError("no_captcha", "several tabs are open: name the one with --url-match"
                               f" (or --url){detail}")
        if whole:
            raise CaptchaError("no_captcha", f"no open tab's address contains {url_match!r}{detail}")
        raise CaptchaError("no_captcha", f"no captcha box found on any open tab{detail}")

    async def _watch(self, c: Case) -> None:
        empty = 0
        try:
            while c.state == "open":
                await asyncio.sleep(WATCH_EVERY_S)
                if time.time() > c.deadline:
                    await self.finish(c.id, "timeout")
                    return
                if c.page.ws is None:
                    await self.finish(c.id, "gone")
                    return
                if (c.until and c.until[0] != "gone") or c.reason != "captcha":
                    need = GONE_AFTER if c.selector and not (c.until and c.until[0] != "gone") else 1
                    try:
                        over = await self._over(c)
                    except CaptchaError as exc:
                        if exc.code == "browser_gone":
                            await self.finish(c.id, "gone")
                            return
                        over = False
                    except Exception:
                        over = False
                    empty = empty + 1 if over else 0
                    if empty >= need:
                        await self.finish(c.id, "solved")
                        return
                    continue
                if await c.page.solved_token():
                    await self.finish(c.id, "solved")
                    return
                if c.whole:
                    continue
                try:
                    found = await c.page.boxes(c.selector, known=c.reason == "captcha")
                except CaptchaError as exc:
                    if exc.code == "browser_gone":
                        await self.finish(c.id, "gone")
                        return
                    found = []
                except Exception:
                    found = []
                empty = 0 if found else empty + 1
                if empty >= GONE_AFTER:
                    await self.finish(c.id, "solved")
                    return
        except asyncio.CancelledError:
            pass

    async def _over(self, c: Case) -> bool:
        """Whether a handover's own end condition holds (`until`, or for a
        whole-page login or code, the page having moved on)."""
        if c.until and c.until[0] == "url":
            return url_reached(c.until[1], await c.page.current_url(), c.start_url)
        if c.until and c.until[0] == "selector":
            return await c.page.has(c.until[1])
        if c.selector:              # `gone` for a part of the page: it went
            return not await c.page.has(c.selector)
        url = await c.page.current_url()
        return bool(url) and url.split("#")[0] != c.start_url.split("#")[0]

    async def finish(self, cid: str, state: str) -> dict:
        c = self.cases.get(cid)
        if c is None or c.state != "open":
            return {"id": cid, "state": c.state if c else "unknown"}
        c.state = state
        c.done.set()
        if c.watcher and c.watcher is not asyncio.current_task():
            c.watcher.cancel()
        await c.page.close()
        log.info("%s %s %s after %.0fs", c.reason, c.id, state, time.time() - c.created)
        await self._tell("closed", c)
        # Kept a while so a late frame request is told why, then forgotten.
        asyncio.get_running_loop().call_later(120, self.cases.pop, cid, None)
        return c.public()

    async def wait(self, cid: str, *, cancel_on_drop: Callable[[], bool] | bool = False) -> dict:
        c = self.get(cid)
        try:
            await c.done.wait()
        except asyncio.CancelledError:
            drop = cancel_on_drop() if callable(cancel_on_drop) else bool(cancel_on_drop)
            if drop and c.state == "open":
                await asyncio.shield(self.finish(cid, "cancelled"))
            raise
        return c.public()

    async def frame(self, cid: str, width: int = FRAME_W, viewer: str = "") -> dict:
        """The box as it is now, as a JPEG, the box it was cut from, and the
        host of the page it is on now (`site`; "" when it has none).

        A frame the viewer already has is not sent again: a captcha sits still
        most of the time, and re-sending and re-decoding the same picture a few
        times a second is what made the phone stutter (22 Nov 2026). The answer
        is then only the state, after a short pause so an idle viewer does not
        spin.

        `viewer` is one view on one phone, not the phone: the chat's card, the
        full screen over it, the card again after a reopen or a push tap each
        start with no picture, and a still page must still reach every one of
        them (server.py makes it the device and the view's own key). A viewer
        that stopped asking for a while is drawn afresh too, for an app from
        before view keys, whose name for every view is the device's."""
        c = self.get(cid)
        width = min(int(width), FRAME_W)
        if c.state != "open":
            return {"state": c.state}
        async with c.page.lock:
            refresh = time.monotonic() - c.box_at >= BOX_FRESH_S or not c.box
            if c.reason != "captcha" and refresh:
                c.focus = await c.page.focused(follow=not c.free)
            vp = await c.page.viewport()
            # Where the page is now, with every picture of it: a page can move
            # to another site between two frames and look the same.
            try:
                host = site(await c.page.current_url())
                c.shown_host = host
            except Exception:                              # noqa: BLE001 — then nobody can say
                host = ""
            if c.whole:
                # A login or a code is the page as it is, never closed in on a
                # field: the person taps the next one as on a page of their
                # own. The focused field is only marked on it.
                if refresh:
                    c.box_at = time.monotonic()
                box = {"x": 0, "y": 0, "w": vp["w"], "h": vp["h"]}
            elif not refresh:
                box = c.box     # walking the whole DOM every frame halves the rate
            else:
                found = await c.page.boxes(c.selector, known=c.reason == "captcha")
                if found:
                    b = found[0]
                    x0, y0 = max(0, b["x"] - PAD), max(0, b["y"] - PAD)
                    x1, y1 = min(vp["w"], b["x"] + b["w"] + PAD), min(vp["h"], b["y"] + b["h"] + PAD)
                    box = {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
                else:
                    box = c.box     # between rounds: the last place it was
                c.box_at = time.monotonic()
            if not box:
                return {"state": c.state, "waiting": True}
            scale = max(0.25, min(3.0, width / (box["w"] * vp["dpr"])))
            r = await c.page("Page.captureScreenshot", format="jpeg", quality=QUALITY,
                             clip={"x": box["x"] + vp["px"], "y": box["y"] + vp["py"],
                                   "width": box["w"], "height": box["h"], "scale": scale})
            c.box = box
            shown_focus = _within(c.focus, box) if c.reason != "captcha" else None
            digest = hashlib.blake2b(f"{box}|{host}|{shown_focus}".encode() + r["data"].encode(),
                                     digest_size=12).hexdigest()
            now = time.monotonic()
            had = c.sent.get(viewer) if viewer else None
            same = bool(had) and had[0] == digest and now - had[1] < VIEWER_IDLE_S
            if viewer:
                c.sent[viewer] = (digest, now)
                if len(c.sent) > 16:     # views long gone
                    for k in [k for k, (_, t) in c.sent.items() if now - t >= VIEWER_IDLE_S]:
                        c.sent.pop(k, None)
            if not same:
                c.seq += 1
                c.shown[c.seq] = box
                c.shown.pop(c.seq - 12, None)
        if same:
            await asyncio.sleep(SAME_PAUSE_S)
            return {"state": c.state, "same": True, "frame": c.seq}
        out = {"state": c.state, "jpeg": r["data"], "w": box["w"], "h": box["h"], "frame": c.seq, "host": host}
        if c.reason != "captcha":
            out["reason"] = c.reason
            out["focus"] = shown_focus
        return out

    async def input(self, cid: str, actions: list[dict], frame: int | None = None,
                    host: str | None = None) -> None:
        """Touches, in 0..1 across the box of the frame the person was looking
        at (the challenge can replace the checkbox between two frames, and a
        tap belongs to the picture it was made on). Nothing can land outside it,
        or on a different site than the one the person was shown."""
        c = self.get(cid)
        if c.state != "open":
            raise CaptchaError("closed", "that captcha is already done")
        actions = actions[:20]
        want_host = str(host) if host is not None else c.shown_host
        if want_host is not None and callable(getattr(c.page, "current_url", None)):
            try:
                now_host = site(await c.page.current_url())
            except CaptchaError as exc:
                if exc.code == "browser_gone":
                    raise
                now_host = None
            if now_host != want_host:
                c.sent.clear()
                raise CaptchaError("stale_frame", "the page moved to another site; wait for a fresh frame")
        # Only what lands at a place is held to the picture it was made on.
        # Keys go to the focused field: refusing them for a frame gone by
        # (twelve are kept, for every open view together) would drop letters
        # the person's own field had already counted.
        if frame is not None and any(a.get("type") in PLACED for a in actions):
            box = c.shown.get(frame) if type(frame) is int else None
            if box is None:
                # Never reinterpret an expired frame using a different crop.
                # Invalidate unchanged-image suppression so polling can replace
                # the viewer's expired frame even when the image is still.
                c.sent.clear()
                raise CaptchaError("stale_frame", "that frame has expired; wait for a fresh frame")
        else:
            box = c.box  # Older clients omit the optional frame identifier.
        if not box:
            raise CaptchaError("no_frame", "no frame has been shown yet")

        def at(p) -> tuple[float, float]:
            nx = min(1.0, max(0.0, float(p[0])))
            ny = min(1.0, max(0.0, float(p[1])))
            return box["x"] + nx * box["w"], box["y"] + ny * box["h"]

        pg = c.page
        for a in actions:
            kind = a.get("type")
            # A scroll leaves the page where the person moved it; a tap or a
            # key is back at a field, which is brought into the window again.
            c.free = kind == "scroll"
            if kind == "tap":
                x, y = at((a.get("x", 0), a.get("y", 0)))
                # A pointer that arrives from somewhere, the way a hand's does.
                for i in range(4):
                    await pg("Input.dispatchMouseEvent", type="mouseMoved",
                             x=x - 18 + i * 6, y=y - 8 + i * 2)
                    await asyncio.sleep(0.02)
                await pg("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y,
                         button="left", buttons=1, clickCount=1)
                await asyncio.sleep(0.07)
                await pg("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y,
                         button="left", buttons=0, clickCount=1)
            elif kind == "drag":
                pts = [p for p in (a.get("points") or []) if isinstance(p, (list, tuple)) and len(p) >= 2][:400]
                if len(pts) < 2:
                    continue
                x, y = at(pts[0])
                await pg("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
                await pg("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y,
                         button="left", buttons=1, clickCount=1)
                last_t = float(pts[0][2]) if len(pts[0]) > 2 else 0.0
                for p in pts[1:]:
                    t = float(p[2]) if len(p) > 2 else last_t + 16
                    await asyncio.sleep(min(0.2, max(0.0, (t - last_t) / 1000)))
                    last_t = t
                    x, y = at(p)
                    await pg("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y,
                             button="left", buttons=1)
                await pg("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y,
                         button="left", buttons=0, clickCount=1)
            elif kind == "scroll":
                # The wheel, over the spot it was turned at: a consent page
                # whose button is below the fold, from a desktop panel.
                x, y = at((a.get("x", 0.5), a.get("y", 0.5)))
                dx, dy = (max(-SCROLL_MAX, min(SCROLL_MAX, float(a.get(k) or 0))) for k in ("dx", "dy"))
                await pg("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=dx, deltaY=dy)
            elif kind == "text":
                text = str(a.get("text") or "")[:TEXT_MAX]
                if text:
                    await pg("Input.insertText", text=text)
            elif kind == "key" and a.get("key") in ("Enter", "Backspace", "Tab"):
                k = a["key"]
                code = {"Enter": 13, "Backspace": 8, "Tab": 9}[k]
                # Shift+Tab goes back a field, as on a keyboard of one's own.
                shift = 8 if k == "Tab" and a.get("shift") else 0
                for t in ("keyDown", "keyUp"):
                    await pg("Input.dispatchKeyEvent", type=t, key=k, code=k, modifiers=shift,
                             windowsVirtualKeyCode=code, nativeVirtualKeyCode=code,
                             **({"text": "\r"} if k == "Enter" and t == "keyDown" else {}))
            await asyncio.sleep(0.03)

    async def close_all(self) -> None:
        for cid in list(self.cases):
            await self.finish(cid, "cancelled")
