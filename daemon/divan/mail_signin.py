"""A Claude sign-in finished by the computer, with only the e-mail left to the phone.

The phone used to be handed the sign-in page: it typed the address, went to
the mail app for the code, came back, typed it, approved, and the app read the
authorization code off the address bar. Every step happened in a throwaway
WebView, so the next sign-in asked for all of it again.

Here the computer does that part in a browser of its own, out of sight. It
opens the link the CLI printed, fills in the address and asks for the e-mail.
The phone shows one box: paste the code from the e-mail, or the link in it.
claude.ai answers its mailed link, opened anywhere but the tab that asked,
with a code to type where the sign-in began; a pasted link is opened in a tab
of its own for that code. Either code is typed into the sign-in page. The
browser then approves the sign-in and hands the authorization code to the CLI
itself.

The profile is kept per address, so the next sign-in for the same address finds
the browser still signed in to claude.ai and needs no e-mail at all.

Anything this does not recognise ends it, and the sign-in falls back to the
page on the phone; it never guesses at a page it does not know.

As in captcha.py, Runtime.enable is never sent: a page watching for automation
looks for it, and Runtime.evaluate works without it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Awaitable, Callable

from .captcha import FRAME_SELECTORS, PAGE_SELECTORS

log = logging.getLogger("rac.mail_signin")

# Where the authorization code comes back (the CLI asks for `code=true`).
CALLBACK_HOST = "platform.claude.com"
CALLBACK_PATH = "/oauth/code/callback"
# Hosts the browser may be sent to by a link the person pastes.
LINK_HOSTS = {"claude.ai", "claude.com", "www.claude.com"}

#: Longest the whole thing may take; the CLI gives up after 15 minutes anyway.
DEADLINE_S = 15 * 60
#: Longest a page may stay unrecognised (a Cloudflare check, a slow load)
#: before this gives up and the phone gets the page instead.
STUCK_S = 45
#: How long a code is given to be accepted before it is called wrong.
VERIFY_S = 20
#: How long a captcha box has to stay before a person is asked to solve it:
#: Cloudflare's own check often clears itself in a second or two.
CAPTCHA_AFTER_S = 4

# One look at the page. Selectors are claude.ai's own test ids; the browser
# runs in English so the one text match (the approve button) is stable.
LOOK_JS = r"""((captchaSel) => {
  const vis = (e) => !!e && !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const q = (s) => document.querySelector(s);
  const email = q('input#email, input[data-testid="email"]');
  const code = q('input#code, input[data-testid="code"]');
  const buttons = [...document.querySelectorAll('button')].filter(vis)
    .map(b => (b.innerText || '').trim()).filter(Boolean).slice(0, 30);
  // Next.js announces every route in a 1px role="alert"; that is no error.
  const err = [...document.querySelectorAll('[role="alert"], .text-danger-000, [data-testid*="error"]')]
    .filter(e => vis(e) && e.id !== '__next-route-announcer__' && !e.closest('next-route-announcer')
      && e.getBoundingClientRect().width > 2).map(e => (e.innerText || '').trim()).filter(Boolean).join(' ').slice(0, 200);
  // A captcha box a person could see and nobody has solved yet: an invisible
  // widget in the form, or one that has already left its token, is not one.
  const solved = [...document.querySelectorAll(
    'input[name="cf-turnstile-response"], textarea[name="g-recaptcha-response"], textarea[name="h-captcha-response"]')]
    .some(e => (e.value || '').length > 20);
  // hCaptcha parks its hidden challenge at top:-9999 until it is needed; only
  // a box inside the window counts, as in captcha.py's boxes().
  const captcha = !solved && [...document.querySelectorAll(captchaSel)].some(e => {
    const r = e.getBoundingClientRect();
    return r.width >= 20 && r.height >= 20 && r.right > 0 && r.bottom > 0
      && r.left < innerWidth && r.top < innerHeight && getComputedStyle(e).visibility !== 'hidden';
  });
  return JSON.stringify({
    href: location.href, title: document.title,
    challenge: !!q('input[name="cf-turnstile-response"]') && !email && !code,
    email: vis(email), emailValue: email ? email.value : '',
    code: vis(code), buttons, err, captcha,
  });
})"""
CAPTCHA_SEL = ", ".join(FRAME_SELECTORS + PAGE_SELECTORS)

FILL_JS = r"""((sel, value) => {
  const e = document.querySelector(sel);
  if (!e) return false;
  e.focus();
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  set.call(e, value);
  e.dispatchEvent(new Event('input', {bubbles: true}));
  e.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
})"""

CLICK_CONTINUE_JS = r"""(() => {
  const b = document.querySelector('button[data-testid="continue"]');
  if (!b || b.disabled) return false;
  b.click(); return true;
})()"""

# The consent page's approve button: by its words, or, once the page has
# switched to the account's own language (it overrides the browser's after the
# sign-in), as the page's one primary button beside Decline. Asked only on the
# consent page for the CLI's own sign-in. "" when there is none, "busy" while it
# is disabled, "ready", or "clicked" when `click` was set.
APPROVE_WORDS = ("authorize", "allow", "approve")
APPROVE_JS = r"""((words, click) => {
  const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const shown = [...document.querySelectorAll('button')].filter(vis);
  const primary = shown.filter(b => b.dataset.variant === 'primary');
  const b = shown.find(b => words.some(w => (b.innerText || '').trim().toLowerCase().startsWith(w)))
    || (primary.length === 1 && shown.length === 2 ? primary[0] : null);
  if (!b) return '';
  if (b.disabled || b.getAttribute('aria-disabled') === 'true') return 'busy';
  if (!click) return 'ready';
  b.click(); return 'clicked';
})"""


CLICK_ACCOUNT_JS = r"""((email) => {
  const b = [...document.querySelectorAll('button')].find(b => (b.innerText || '').toLowerCase().includes(email));
  if (!b || b.disabled) return false;
  b.click(); return true;
})"""


class Unsupported(Exception):
    """A page or a state this does not know; the phone takes over."""


# ── pure helpers ─────────────────────────────────────────────────────────────

def code_from_callback(url: str) -> str | None:
    """`code#state` from the callback address, as the CLI wants it pasted.
    Matched on host and path, never as text: the authorize URL carries this very
    callback as its redirect_uri."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if u.scheme != "https" or u.hostname != CALLBACK_HOST or not u.path.startswith(CALLBACK_PATH):
        return None
    p = urllib.parse.parse_qs(u.query + "&" + u.fragment.replace("#", "&"))
    code = (p.get("code") or [""])[0]
    if not code or code == "true" or len(code) < 10:
        return None
    state = (p.get("state") or [""])[0]
    return f"{code}#{state}" if state else code


def same_client(page_url: str, authorize_url: str) -> bool:
    """Whether a consent page asks for the very sign-in the CLI started. The
    browser holds a claude.ai session, so a consent page reached any other way
    (a pasted link, say) is never approved."""
    def ids(u: str) -> tuple[str, str, str]:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
        return tuple((q.get(k) or [""])[0] for k in ("client_id", "state", "redirect_uri"))
    mine = ids(authorize_url)
    return bool(mine[0]) and ids(page_url) == mine


def _claude_page(url: str, path: str) -> bool:
    """An https address on claude.ai under `path`, read as strictly as
    accounts.login_host reads one: no user, port or backslash in it."""
    if "\\" in url:
        return False
    try:
        u = urllib.parse.urlsplit(url)
        host = u.hostname
    except ValueError:
        return False
    return (u.scheme == "https" and host in LINK_HOSTS and u.netloc.lower() == host
            and u.path.startswith(path))


def authorize_request(url: str) -> str | None:
    """The authorize address a claude.ai page stands for: the consent page
    itself, or the sign-in page that returns to it. Claude Code 2.1.33x prints
    a short link (`authorize?<handle>`) that claude.ai redirects to one of the
    two, so the sign-in the CLI started shows only once its link has opened."""
    if not _claude_page(url, "/"):
        return None
    if not _claude_page(url, "/oauth/authorize"):
        back = (urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("returnTo") or [""])[0]
        try:
            url = urllib.parse.urljoin(url, back) if back else ""
        except ValueError:
            return None
        if not _claude_page(url, "/oauth/authorize"):
            return None
    return url if same_client(url, url) else None


def code_on_link_page(href: str, text: str) -> str | None:
    """The code claude.ai's mailed link shows in place of signing in ("Enter
    this verification code where you first tried to sign in")."""
    if not _claude_page(href, "/magic-link"):
        return None
    m = re.search(r"verification code.*?(?<![\w@.])(\d{6})(?!\w|[@.]\w)", text or "", re.I | re.S)
    return m.group(1) if m else None


def classify_reply(text: str) -> tuple[str, str]:
    """What the person pasted: ("link", url), ("code", code) or ("bad", "").

    A link must be an https address on claude.ai; anything else that looks like
    an address is refused rather than opened, since this browser holds a
    signed-in session."""
    t = (text or "").strip()
    m = re.search(r"https?://\S+", t)
    if m:
        url = m.group(0).rstrip(").,>\"'")
        try:
            u = urllib.parse.urlsplit(url)
        except ValueError:
            return "bad", ""
        if (u.scheme == "https" and (u.hostname or "") in LINK_HOSTS
                and not u.username and not u.password and u.port is None
                and "\\" not in url):
            return "link", url
        return "bad", ""
    code = re.sub(r"[\s-]", "", t)
    if 4 <= len(code) <= 64 and re.fullmatch(r"[A-Za-z0-9]+", code):
        return "code", code
    return "bad", ""


#: The site configuration `divan-people install` writes on a computer set up
#: for several people (ops/people); `DIVAN_PEOPLE_CONF` names another, as for
#: the site's own tools.
SITE_CONF = Path("/etc/divan-people/site.conf")


def _site_browser() -> str | None:
    """On a computer set up for several people, the browser the site gives
    them (`CHROME` in its configuration): a wrapper that keeps a browser's
    DevTools port in this user's own firewalled span. "" when the computer is
    set up so but names none that can be trusted; None when it is not."""
    env = os.environ.get("DIVAN_PEOPLE_CONF", "").strip()
    conf = Path(env) if env and os.getuid() != 0 else SITE_CONF
    try:
        if conf == SITE_CONF:
            # Root's alone, like the site's own tools read it.
            for p in (conf.parent, conf):
                st = os.lstat(p)
                if st.st_uid != 0 or st.st_mode & 0o022 or stat.S_ISLNK(st.st_mode):
                    return ""
        text = conf.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        return ""
    m = re.search(r"^CHROME='(/[^']*)'$", text, re.M)
    return m.group(1) if m else ""


def find_browser() -> str | None:
    """A Chromium-family browser to drive, or None.

    The sign-in browser runs with a DevTools port, which any local process may
    open. On a computer set up for several people only the site's wrapper is
    used, which keeps that port where nobody else can reach it; without it,
    no browser, and the sign-in goes by the phone as it would anyway."""
    env = os.environ.get("DIVAN_BROWSER")
    cands = [env] if env else []
    site = _site_browser()
    if site is not None:
        for c in [*cands, site]:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return None
    cands += ["/opt/browsers/chrome-bin"]
    if sys.platform == "darwin":
        for app in ("Google Chrome", "Google Chrome for Testing", "Chromium", "Microsoft Edge", "Brave Browser"):
            cands.append(f"/Applications/{app}.app/Contents/MacOS/{app}")
            cands.append(str(Path.home() / "Applications" / f"{app}.app" / "Contents" / "MacOS" / app))
    elif sys.platform == "win32":
        for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                cands.append(str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"))
                cands.append(str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        w = shutil.which(name)
        if w:
            cands.append(w)
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def has_screen() -> bool:
    """Whether a browser started here can open a window someone could see:
    on a Mac, this user owns the console. DIVAN_MAIL_SIGNIN_WINDOW=1/0 forces it."""
    forced = os.environ.get("DIVAN_MAIL_SIGNIN_WINDOW")
    if forced in ("0", "1"):
        return forced == "1"
    if sys.platform == "darwin":
        try:
            return os.stat("/dev/console").st_uid == os.getuid()
        except OSError:
            return False
    if sys.platform == "win32":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def profile_dir(home: Path, email: str) -> Path:
    """One profile per address, so a second account never borrows the first
    one's claude.ai session, and the same address finds its own again."""
    h = hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]
    return home / "browser" / f"claude-signin-{h}"


def _user_agent(browser: str) -> str | None:
    """A plain desktop Chrome UA for this browser's version. Headless Chrome
    names itself HeadlessChrome, and claude.ai's Cloudflare check never lets
    that through."""
    try:
        out = subprocess.run([browser, "--version"], capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return None
    m = re.search(r"(\d+)\.\d+\.\d+\.\d+", out)
    if not m:
        return None
    plat = {"darwin": "Macintosh; Intel Mac OS X 10_15_7",
            "win32": "Windows NT 10.0; Win64; x64"}.get(sys.platform, "X11; Linux x86_64")
    return (f"Mozilla/5.0 ({plat}) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{m.group(1)}.0.0.0 Safari/537.36")


# ── the browser ──────────────────────────────────────────────────────────────

class _Tab:
    """The one page, over the DevTools websocket."""

    def __init__(self, ws):
        self.ws = ws
        self._n = 0
        self._waiting: dict[int, asyncio.Future] = {}
        self._reader = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                f = self._waiting.pop(msg.get("id"), None)
                if f and not f.done():
                    f.set_result(msg)
        except Exception:
            pass
        finally:
            for f in self._waiting.values():
                if not f.done():
                    f.set_exception(ConnectionError("the browser went away"))

    async def call(self, method: str, timeout: float = 15, **params) -> dict:
        self._n += 1
        i = self._n
        f = asyncio.get_running_loop().create_future()
        self._waiting[i] = f
        await self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        msg = await asyncio.wait_for(f, timeout)
        if "error" in msg:
            raise RuntimeError(msg["error"].get("message", "devtools error"))
        return msg.get("result", {})

    async def eval(self, expr: str):
        r = await self.call("Runtime.evaluate", expression=expr, returnByValue=True)
        return (r.get("result") or {}).get("value")

    async def close(self) -> None:
        self._reader.cancel()
        try:
            await self.ws.close()
        except Exception:
            pass


class MailSignIn:
    """Drives one sign-in. The owner (accounts.LoginSession) gives it the
    authorize link and three callbacks:

    * on_waiting(error)  — the e-mail is sent; ask the phone for the code or link
                           (error says why the last one did not work)
    * on_code(code)      — the authorization code, for the CLI
    * on_give_up(reason) — hand the page to the phone instead
    * on_captcha(port)   — a captcha is up in this browser (DevTools on `port`);
                           hand it to the phone (captcha.py)
    """

    def __init__(self, url: str, email: str, home: Path,
                 on_waiting: Callable[[str | None], Awaitable[None]],
                 on_code: Callable[[str], Awaitable[None]],
                 on_give_up: Callable[[str], Awaitable[None]],
                 on_captcha: Callable[[int], Awaitable[None]] | None = None,
                 browser: str | None = None):
        self.url = url
        # The sign-in the CLI started, the only one ever approved. A short
        # link names it only once claude.ai has redirected it (_drive).
        self.request = url if same_client(url, url) else authorize_request(url)
        self.replied = False             # something pasted has been put to work
        self.email = email
        self.home = home
        self.on_waiting = on_waiting
        self.on_code = on_code
        self.on_give_up = on_give_up
        self.on_captcha = on_captcha
        self.port = 0
        self.browser = browser or find_browser()
        self.proc: subprocess.Popen | None = None
        self.tab: _Tab | None = None
        self.task: asyncio.Task | None = None
        self.waiting = False             # the phone has been asked for the e-mail
        self._reply: asyncio.Queue[str] = asyncio.Queue()
        self.finished = False

    def start(self) -> None:
        self.task = asyncio.create_task(self._run())

    async def reply(self, text: str) -> None:
        """The code or link the person pasted."""
        kind, _ = classify_reply(text)
        if kind == "bad":
            from .errors import Err
            raise Err("bad_mail_reply", "paste the code or the link from the e-mail")
        await self._reply.put(text)

    async def stop(self) -> None:
        self.finished = True
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()
        await self._close()

    # ── the run ──────────────────────────────────────────────────────────────
    async def _run(self) -> None:
        try:
            if not self.browser:
                raise Unsupported("no browser on this computer")
            await self._launch()
            code = await self._drive()
            self.finished = True
            await self.on_code(code)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            reason = str(exc)[:200] or type(exc).__name__
            log.warning("mail sign-in gave up: %s", reason)
            if not self.finished:
                self.finished = True
                try:
                    await self.on_give_up(reason)
                except Exception:
                    log.exception("mail sign-in fallback failed")
        finally:
            await self._close()

    async def _launch(self) -> None:
        import websockets
        prof = profile_dir(self.home, self.email)
        prof.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            # A browser left over from a daemon that died mid sign-in holds the
            # profile; a second one would hand its arguments over and quit.
            await asyncio.to_thread(subprocess.run, ["pkill", "-f", f"--user-data-dir={prof} "],
                                    capture_output=True)
        args = [self.browser, "--remote-debugging-port=0",
                f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                "--lang=en-US", "--accept-lang=en-US,en", "--window-size=1280,900",
                "--disable-blink-features=AutomationControlled"]
        if await asyncio.to_thread(has_screen):
            # A real window, parked off the screen. claude.ai's bot check
            # refuses a headless browser even after its captcha is solved
            # ("Couldn't verify your browser"), so a window is used wherever
            # there is a screen to own one.
            args.append("--window-position=-3000,-3000")
        else:
            args.append("--headless=new")
            ua = await asyncio.to_thread(_user_agent, self.browser)
            if ua:
                args.append(f"--user-agent={ua}")
        if sys.platform == "darwin":
            # Chrome asks the keychain for its cookie key on every start; for a
            # daemon nobody is there to answer, and Chrome hangs behind it.
            args.append("--use-mock-keychain")
        args.append("about:blank")
        self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, text=True)
        try:
            port = await asyncio.wait_for(asyncio.to_thread(self._read_port), 35)
        except asyncio.TimeoutError:
            port = None
        if not port:
            raise Unsupported("the browser did not start")
        self.port = port
        ws_url = None
        for _ in range(20):
            try:
                tabs = await asyncio.to_thread(
                    lambda: json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=3)))
                pages = [t for t in tabs if t.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            await asyncio.sleep(0.3)
        if not ws_url:
            raise Unsupported("the browser has no page")
        ws = await websockets.connect(ws_url, max_size=16 * 1024 * 1024, open_timeout=5)
        self.tab = _Tab(ws)
        await self.tab.call("Page.navigate", url=self.url)

    def _read_port(self) -> int | None:
        assert self.proc and self.proc.stderr
        t = time.time()
        while time.time() - t < 30:
            line = self.proc.stderr.readline()
            if not line:
                if self.proc.poll() is not None:
                    return None
                continue
            m = re.search(r"ws://127\.0\.0\.1:(\d+)/", line)
            if m:
                # Keep draining stderr so a chatty browser never blocks on it.
                threading_drain(self.proc.stderr)
                return int(m.group(1))
        return None

    async def _look(self) -> dict:
        assert self.tab
        raw = await self.tab.eval(f"({LOOK_JS})({json.dumps(CAPTCHA_SEL)})")
        return json.loads(raw) if raw else {}

    async def _drive(self) -> str:
        assert self.tab
        deadline = time.time() + DEADLINE_S
        last_known = time.time()
        sent_email = 0.0
        email_err = ""                       # what the address form already said at Continue
        approved = 0.0
        verifying = 0.0
        err_before = ""                      # what the page already said when the code went in
        captcha_since = 0.0
        while time.time() < deadline:
            if self.proc and self.proc.poll() is not None:
                raise Unsupported("the browser closed")
            try:
                page = await self._look()
            except (RuntimeError, asyncio.TimeoutError):
                page = {}                    # mid-navigation
            href = page.get("href") or ""
            code = code_from_callback(href)
            if code:
                log.info("mail sign-in: authorization code caught")
                return code
            host = urllib.parse.urlsplit(href).hostname or ""
            path = urllib.parse.urlsplit(href).path
            if not self.request and not self.replied:
                # Where the CLI's own link led, before anything pasted was put
                # to work (a pasted link opens in a tab of its own anyway).
                self.request = authorize_request(href)

            if page.get("captcha"):
                # Waiting on a person: neither stuck nor a refused code.
                last_known = time.time()
                captcha_since = captcha_since or time.time()
                if verifying:
                    verifying = time.time()
                if self.on_captcha and time.time() - captcha_since >= CAPTCHA_AFTER_S:
                    try:
                        await self.on_captcha(self.port)
                    except Exception as exc:
                        log.info("mail sign-in: captcha not handed over: %s", exc)
                await asyncio.sleep(1)
                continue
            captcha_since = 0.0

            if page.get("email") and not page.get("code"):
                last_known = time.time()
                if time.time() - sent_email > 15:
                    if sent_email and page.get("err") and page.get("err") != email_err:
                        # Refused ("Too many login attempts"): asking again
                        # every few seconds only adds to it. The phone gets the page.
                        raise Unsupported(f"the e-mail was refused: {page['err'][:120]}")
                    if sent_email:
                        log.info("mail sign-in: still asked for the address %.0fs after Continue",
                                 time.time() - sent_email)
                    if (page.get("emailValue") or "").strip().lower() != self.email.lower():
                        await self.tab.eval(f"({FILL_JS})('input#email', {json.dumps(self.email)})")
                        await asyncio.sleep(0.4)
                    if await self.tab.eval(CLICK_CONTINUE_JS):
                        log.info("mail sign-in: e-mail requested")
                        sent_email, email_err = time.time(), page.get("err") or ""
            elif page.get("code"):
                last_known = time.time()
                new_err = page.get("err") if page.get("err") != err_before else ""
                if verifying and time.time() - verifying < VERIFY_S and not new_err:
                    pass                     # still checking the last one
                else:
                    if verifying or not self.waiting:
                        err = None
                        if verifying:
                            err = new_err or "that code was not accepted"
                            log.info("mail sign-in: code refused")
                        self.waiting = True
                        verifying = 0.0
                        await self.on_waiting(err)
                    # A second at a time, so the page is still watched while
                    # the person is in their mail: it may move on by itself.
                    try:
                        reply = await asyncio.wait_for(self._reply.get(), 1)
                    except asyncio.TimeoutError:
                        continue
                    err_before = page.get("err") or ""
                    if await self._use(reply):
                        verifying = time.time()
                    continue
            elif (host in ("claude.ai", "claude.com") and path.startswith("/oauth/authorize")
                  and same_client(href, self.request or "")):
                try:
                    state = await self.tab.eval(
                        f"({APPROVE_JS})({json.dumps(list(APPROVE_WORDS))}, {json.dumps(time.time() - approved > 8)})")
                except (RuntimeError, asyncio.TimeoutError):
                    state = ""               # moving on to the callback after a click
                if state in ("ready", "clicked"):
                    last_known = time.time()     # a button stuck busy still gives up
                if state == "clicked":
                    log.info("mail sign-in: approved")
                    approved = time.time()
            elif page.get("challenge") or not href or href == "about:blank":
                pass                         # a Cloudflare check or a load in progress
            elif host == CALLBACK_HOST:
                last_known = time.time()     # the callback page, before its code shows
            elif host in LINK_HOSTS and any(self.email.lower() in b.lower() for b in page.get("buttons") or []):
                # an account chooser in a browser that is already signed in
                last_known = time.time()
                if time.time() - approved > 8 and await self.tab.eval(
                        f"({CLICK_ACCOUNT_JS})({json.dumps(self.email.lower())})"):
                    log.info("mail sign-in: picked the signed-in account")
                    approved = time.time()
            if time.time() - last_known > STUCK_S:
                raise Unsupported(f"stuck on {host}{path} ({page.get('title', '')[:60]})")
            await asyncio.sleep(1)
        raise Unsupported("timed out")

    async def _use(self, reply: str) -> bool:
        """Put what the person pasted to work. True when a code was submitted
        and is now being checked; False when there was none to submit."""
        assert self.tab
        self.replied = True
        kind, value = classify_reply(reply)
        if kind == "link":
            code = await self._code_from_link(value)
            if not code:
                await self.on_waiting("that link showed no code; paste the code it shows instead")
                return False
            log.info("mail sign-in: code read off the e-mailed link")
            value = code
        if not await self.tab.eval(f"({FILL_JS})('input#code', {json.dumps(value)})"):
            self.waiting = False             # the code box is gone; ask again when it is back
            return False
        log.info("mail sign-in: code entered")
        await asyncio.sleep(0.4)
        await self.tab.eval(CLICK_CONTINUE_JS)
        await asyncio.sleep(2)
        return True

    async def _code_from_link(self, link: str) -> str | None:
        """The code the mailed link shows, read in a tab of its own so the
        sign-in tab keeps its code box. Nothing on that tab is clicked, and
        anything that goes wrong there costs only this link, not the sign-in."""
        try:
            return await asyncio.wait_for(self._read_link(link), 30)
        except Exception as exc:
            log.info("mail sign-in: the e-mailed link could not be read: %s", str(exc)[:120] or type(exc).__name__)
            return None

    async def _read_link(self, link: str) -> str | None:
        import websockets

        def devtools(path: str, method: str = "GET") -> bytes:
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method)
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.read()
        target: dict | None = None
        tab: _Tab | None = None
        try:
            target = json.loads(await asyncio.to_thread(devtools, "/json/new?about:blank", "PUT"))
            tab = _Tab(await websockets.connect(target["webSocketDebuggerUrl"],
                                                max_size=16 * 1024 * 1024, open_timeout=5))
            await tab.call("Page.navigate", url=link)
            text, until = "", time.time() + 15
            while time.time() < until:
                await asyncio.sleep(0.5)
                try:
                    page = await tab.eval("JSON.stringify([location.href, document.body ? document.body.innerText : ''])")
                except (RuntimeError, asyncio.TimeoutError):
                    continue                 # mid-navigation
                href, text = json.loads(page or '["", ""]')
                code = code_on_link_page(href, text)
                if code:
                    return code
            log.info("mail sign-in: the e-mailed link showed no code (%s)", " ".join(text.split())[:80])
            return None
        finally:
            if tab:
                await tab.close()
            if target:
                try:
                    await asyncio.to_thread(devtools, f"/json/close/{target['id']}")
                except Exception:
                    pass

    async def _close(self) -> None:
        if self.tab:
            tab, self.tab = self.tab, None
            await tab.close()
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, 5)
            except Exception:
                proc.kill()


def threading_drain(stream) -> None:
    import threading

    def drain():
        try:
            for _ in stream:
                pass
        except Exception:
            pass
    threading.Thread(target=drain, daemon=True).start()
