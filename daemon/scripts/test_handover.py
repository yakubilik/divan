#!/usr/bin/env python3
"""A sign-in page handed to the phone, end to end (`divan handover`, captcha.py).

    python scripts/test_handover.py

A stand-in browser answers the DevTools protocol for one tab: a sign-in form
with a user name field, a password field and a button, which moves to /home
when both are filled and Enter is pressed. A second daemon (its own home and
port, `demo = true` so a chat needs no CLI) runs `divan serve`; the agent's
side is the real `divan handover` command, run with the chat's DIVAN_CHAT_ID;
the phone's side is a WebSocket client making the calls the app's card makes.

What it shows:

* the card's frames are the page, a tap focuses a field, text typed in the
  card lands in the form, and the command exits 0 once the address has /home;
* `handover.open` and `handover.closed` are in the chat's event log, and a
  handover open when the daemon stops is closed as `dropped` by the next start;
* what was typed is nowhere but the page: not in the event log (nor anywhere
  in the database file), not in the daemon's log, not in the command's output;
* `divan captcha` and the `captcha.*` calls an older app makes still work;
* Runtime.enable is never sent to the page.

`DIVAN_TEST_CHROME=/path/to/chrome` runs the sign-in part once more against a
real headless Chrome and a real HTML form, for a check by hand.
"""
from __future__ import annotations

import asyncio
import base64
import http
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="divan-handover-", dir="/tmp" if os.name == "posix" else None))
os.environ["DIVAN_HOME"] = str(TMP / "home")
sys.path.insert(0, str(ROOT))

import websockets                                           # noqa: E402
from websockets.asyncio.server import serve                 # noqa: E402

from divan import captcha                                   # noqa: E402
from divan.config import Config                             # noqa: E402

USER = "ada.lovelace.handover@example.org"
# Longer than the 200 characters the card used to be cut at: a password
# manager's paste.
SECRET = "Pw-" + "Zq9!xK7#" * 40 + "-end"

failures: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ── the stand-in browser ───────────────────────────────────────────────────

class SignInTab:
    """One tab over the DevTools protocol: a sign-in form, drawn nowhere, kept
    as state. A click focuses the field under it, insertText types into the
    focused field, Tab moves on, Enter (or the button) signs in."""

    W, H = 800, 600
    FIELDS = {"user": (300, 200, 200, 30), "password": (300, 260, 200, 30)}
    BUTTON = (300, 320, 200, 40)

    def __init__(self) -> None:
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.reset()
        self.methods: list[str] = []

    def reset(self) -> None:
        self.url = f"{self.base}/login?next=%2Fhome"
        self.title = "Sign in"
        self.focus: str | None = None
        self.values = {"user": "", "password": ""}
        self.signed_in: dict | None = None

    def _hit(self, x: float, y: float, r: tuple) -> bool:
        return r[0] <= x <= r[0] + r[2] and r[1] <= y <= r[1] + r[3]

    def _submit(self) -> None:
        if self.values["user"] and self.values["password"]:
            self.signed_in = dict(self.values)
            self.url, self.title, self.focus = f"{self.base}/home", "Home", None

    def answer(self, method: str, p: dict) -> dict:
        self.methods.append(method)
        if method == "Page.getLayoutMetrics":
            vp = {"clientWidth": self.W, "clientHeight": self.H, "pageX": 0, "pageY": 0}
            return {"cssVisualViewport": vp, "visualViewport": vp}
        if method == "Page.captureScreenshot":
            # A picture of the page's state: which field has the focus and
            # how much is in each. The real one has pixels; the test only
            # needs it to change when the page does.
            seen = f"{self.url}|{self.focus}|{len(self.values['user'])}|{len(self.values['password'])}|{p.get('clip')}"
            return {"data": base64.b64encode(seen.encode()).decode()}
        if method == "Page.getNavigationHistory":
            return {"currentIndex": 0, "entries": [{"url": self.url, "title": self.title}]}
        if method == "DOM.getDocument":
            return {"root": {"nodeId": 1}}
        if method == "DOM.querySelectorAll":
            return {"nodeIds": []}
        if method == "DOM.querySelector":
            return {"nodeId": 7 if p.get("selector") == "#welcome" and self.url.endswith("/home") else 0}
        if method == "Runtime.evaluate":
            if str(p.get("expression")).startswith(captcha.FOCUS_JS) and self.focus:
                x, y, w, h = self.FIELDS[self.focus]
                return {"result": {"type": "object", "value": {
                    "x": x, "y": y, "w": w, "h": h, "secret": self.focus == "password"}}}
            return {"result": {"type": "object", "value": None}}
        if method == "Input.dispatchMouseEvent" and p.get("type") == "mousePressed":
            x, y = p["x"], p["y"]
            self.focus = next((k for k, r in self.FIELDS.items() if self._hit(x, y, r)), None)
            if self._hit(x, y, self.BUTTON):
                self._submit()
        elif method == "Input.insertText" and self.focus:
            self.values[self.focus] += p.get("text", "")
        elif method == "Input.dispatchKeyEvent" and p.get("type") == "keyDown":
            if p.get("key") == "Enter":
                self._submit()
            elif p.get("key") == "Tab":
                self.focus = {"user": "password", "password": None, None: "user"}[self.focus]
            elif p.get("key") == "Backspace" and self.focus:
                self.values[self.focus] = self.values[self.focus][:-1]
        return {}

    def tab_json(self) -> list[dict]:
        return [{"type": "page", "id": "1", "url": self.url, "title": self.title,
                 "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/page/1"}]

    async def start(self):
        async def handler(ws):
            try:
                async for raw in ws:
                    m = json.loads(raw)
                    await ws.send(json.dumps({"id": m["id"], "result": self.answer(m["method"], m.get("params") or {})}))
            except websockets.ConnectionClosed:
                pass             # the daemon went (the restart below)

        def http_side(connection, request):
            if request.path.startswith("/json"):
                return connection.respond(http.HTTPStatus.OK, json.dumps(self.tab_json()))
            return None

        self.server = await serve(handler, "127.0.0.1", self.port, process_request=http_side)
        return self


# ── the phone ──────────────────────────────────────────────────────────────

class Phone:
    """One paired device on the socket: requests, and the events in between."""

    def __init__(self, ws) -> None:
        self.ws, self.rid, self.events = ws, 0, []
        self.waiting: dict[int, asyncio.Future] = {}
        self.arrived = asyncio.Event()
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                if m.get("type") == "event":
                    self.events.append(m)
                    self.arrived.set()
                elif m.get("id") in self.waiting:
                    self.waiting.pop(m["id"]).set_result(m)
        except Exception:
            pass

    async def call(self, typ: str, data: dict | None = None) -> dict:
        self.rid += 1
        fut = asyncio.get_running_loop().create_future()
        self.waiting[self.rid] = fut
        await self.ws.send(json.dumps({"id": self.rid, "type": typ, "data": data or {}}))
        m = await asyncio.wait_for(fut, 30)
        if m["type"] == "error":
            raise RuntimeError(f"{typ}: {m['data']}")
        return m["data"]

    async def event(self, pred, timeout: float = 20) -> dict:
        deadline = time.monotonic() + timeout
        seen = 0
        while True:
            for e in self.events[seen:]:
                if pred(e):
                    return e
            seen = len(self.events)
            self.arrived.clear()
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("no such event")
            try:
                await asyncio.wait_for(self.arrived.wait(), left)
            except asyncio.TimeoutError:
                pass

    async def frame(self, hid: str, rpc: str = "handover.frame", viewer: str | None = None) -> dict:
        """The next frame with a picture in it, as the card's loop asks."""
        for _ in range(50):
            f = await self.call(rpc, {"id": hid, "width": 720, **({"viewer": viewer} if viewer else {})})
            if f.get("jpeg") or f.get("state") != "open":
                return f
        raise TimeoutError("no frame")


# ── the daemon and the agent's command ─────────────────────────────────────

class Daemon:
    def __init__(self, env: dict, port: int) -> None:
        self.env, self.port, self.proc = env, port, None
        self.out = TMP / "daemon.out"

    def start(self) -> None:
        log = open(self.out, "a")
        self.proc = subprocess.Popen([sys.executable, "-m", "divan", "serve"], cwd=ROOT, env=self.env,
                                     stdout=log, stderr=subprocess.STDOUT)
        log.close()
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=1) as r:
                    if b'"ok":true' in r.read():
                        return
            except Exception:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.2)
        raise RuntimeError("the daemon did not start: " + self.out.read_text()[-800:])

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)


async def command(env: dict, *args: str) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        sys.executable, "-m", "divan", *args, cwd=str(ROOT), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)


async def finished(proc: asyncio.subprocess.Process, timeout: float = 30) -> tuple[int, str]:
    out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    return proc.returncode, out.decode(errors="replace")


async def sign_in(phone: Phone, chat_id: str, tab_port: int, env: dict, url_part: str,
                  typed_into, landed) -> None:
    """The login handover: the command, the card, the typing, the outcome."""
    start = len(phone.events)
    agent = await command({**env, "DIVAN_CHAT_ID": chat_id}, "handover", "--reason", "login",
                          "--port", str(tab_port), "--url-match", url_part, "--until", "url:/home",
                          "--timeout", "120")
    opened = await phone.event(lambda e: e["event"] == "handover.open" and e["chat_id"] == chat_id
                               and phone.events.index(e) >= start)
    hid = opened["data"]["handover_id"]
    check(opened["seq"] is not None and opened["data"]["reason"] == "login",
          "handover.open arrives as a durable event of the chat, reason login", str(opened))
    check("?" not in opened["data"]["url"], "its address is stored without the query",
          opened["data"]["url"])

    f = await phone.frame(hid)
    check(bool(f.get("jpeg")) and f.get("reason") == "login" and f.get("focus") is None,
          "the card's first frame is the page, with no field focused yet", str({k: f.get(k) for k in ("w", "h", "focus")}))

    # Every view on this one phone starts with no picture: the card, Full
    # screen over it, the card again after the chat is reopened. The page is
    # still, and each is sent it all the same; asking again is `same`.
    views = {}
    for v in ("card-1", "full-1", "card-2"):
        views[v] = await phone.call("handover.frame", {"id": hid, "width": 720, "viewer": v})
    again = await phone.call("handover.frame", {"id": hid, "width": 720, "viewer": "full-1"})
    check(all(x.get("jpeg") == f["jpeg"] for x in views.values()) and again.get("same") is True,
          "a second and a third view on the same phone are each sent the still page; one that has it is not",
          str({k: sorted(x) for k, x in views.items()}))
    w, h = f["w"], f["h"]
    fx, fy, fw, fh = typed_into["user"]
    await phone.call("handover.input", {"id": hid, "frame": f["frame"],
                                        "actions": [{"type": "tap", "x": (fx + fw / 2) / w, "y": (fy + fh / 2) / h}]})
    await asyncio.sleep(0.8)          # past BOX_FRESH_S, so the focus is looked at again
    f = await phone.frame(hid)
    check(isinstance(f.get("focus"), dict) and f["focus"]["secret"] is False,
          "a tap on the user name field focuses it, and the card is told where it is", str(f.get("focus")))
    check(f["w"] == w, "the view stays the whole page with a field focused", f"{f['w']} of {w}")
    await phone.call("handover.input", {"id": hid, "frame": f["frame"], "actions": [{"type": "text", "text": USER}]})
    await phone.call("handover.input", {"id": hid, "frame": f["frame"], "actions": [{"type": "key", "key": "Tab"}]})
    await asyncio.sleep(0.8)
    f = await phone.frame(hid)
    check(isinstance(f.get("focus"), dict) and f["focus"]["secret"] is True,
          "Tab moves to the password field, and the card knows it is one", str(f.get("focus")))
    await phone.call("handover.input", {"id": hid, "frame": f["frame"], "actions": [{"type": "text", "text": SECRET}]})
    await phone.call("handover.input", {"id": hid, "frame": f["frame"], "actions": [{"type": "key", "key": "Enter"}]})

    code, out = await finished(agent, 60)
    got = await landed()
    check(got == {"user": USER, "password": SECRET},
          f"the text typed in the card is in the form, all {len(SECRET)} characters of the password",
          f"{len((got or {}).get('password', ''))} chars")
    check(code == 0, "`divan handover` exits 0 once the address has /home", f"{code}: {out}")
    check("outcome: done" in out, "and says only `outcome: done`", out)
    check(USER not in out and SECRET not in out and SECRET[:12] not in out,
          "its output has none of what was typed")
    closed = await phone.event(lambda e: e["event"] == "handover.closed"
                               and e["data"].get("handover_id") == hid)
    check(closed["seq"] is not None and closed["data"]["state"] == "done",
          "handover.closed arrives, durable, state done", str(closed["data"]))


async def drive(env: dict, port: int, token: str, tab: SignInTab, daemon: Daemon) -> None:
    uri = f"ws://127.0.0.1:{port}/ws?token={token}"
    async with websockets.connect(uri, max_size=16 * 1024 * 1024) as ws:
        phone = Phone(ws)
        await phone.call("hello", {"device_name": "test phone", "lang": "en"})
        chat = await phone.call("chat.create", {"provider": "claude", "cwd": str(TMP / "projects")})
        cid = chat["id"]

        print("a sign-in, typed into the card")
        async def landed():
            return tab.signed_in
        await sign_in(phone, cid, tab.port, env, "/login", SignInTab.FIELDS, landed)

        got = await phone.call("chat.get", {"chat_id": cid})
        names = [e["event"] for e in got["events"]]
        check("handover.open" in names and "handover.closed" in names,
              "both are in the chat's event log, as chat.get gives it", str(names))

        print("`divan captcha` and the captcha.* calls of an older app")
        tab.reset()
        start = len(phone.events)
        agent = await command({**env, "DIVAN_CHAT_ID": cid}, "captcha", "--port", str(tab.port), "--whole",
                              "--timeout", "120")
        old = await phone.event(lambda e: e["event"] == "captcha" and e["data"].get("what") == "open"
                                and phone.events.index(e) >= start)
        hid = old["data"]["id"]
        listed = await phone.call("captcha.list", {})
        check(any(c["id"] == hid for c in listed["captchas"]), "captcha.list lists it, as before")
        f = await phone.frame(hid, rpc="captcha.frame")
        check(bool(f.get("jpeg")) and "focus" not in f, "captcha.frame sends the picture, as before")
        await phone.call("captcha.input", {"id": hid, "frame": f["frame"], "actions": [{"type": "tap", "x": 0.5, "y": 0.5}]})
        check("Input.dispatchMouseEvent" in tab.methods, "captcha.input lands a click in the page")
        await phone.call("captcha.finish", {"id": hid})
        code, out = await finished(agent)
        check(code == 0, "`divan captcha` exits 0 when the phone says done", f"{code}: {out}")
        closed = await phone.event(lambda e: e["event"] == "captcha" and e["data"].get("what") == "closed"
                                   and e["data"].get("id") == hid)
        check(closed["data"]["state"] == "solved", "the old `captcha` closed event still says solved",
              str(closed["data"]))

        print("a handover open when the daemon stops")
        tab.reset()
        start = len(phone.events)
        agent = await command({**env, "DIVAN_CHAT_ID": cid}, "handover", "--reason", "code",
                              "--port", str(tab.port), "--timeout", "120")
        opened = await phone.event(lambda e: e["event"] == "handover.open" and phone.events.index(e) >= start)
        dangling = opened["data"]["handover_id"]
        phone.reader.cancel()
    daemon.stop()
    code, out = await finished(agent)
    check(code != 0, "the agent's command does not say done when the daemon goes", f"{code}: {out}")
    daemon.start()
    async with websockets.connect(uri, max_size=16 * 1024 * 1024) as ws:
        phone = Phone(ws)
        await phone.call("hello", {"device_name": "test phone", "lang": "en"})
        got = await phone.call("chat.get", {"chat_id": cid})
        ends = [e["data"] for e in got["events"] if e["event"] == "handover.closed"
                and e["data"].get("handover_id") == dangling]
        check(len(ends) == 1 and ends[0]["state"] == "dropped",
              "after the restart it is closed, state dropped, once", str(ends))
        phone.reader.cancel()


def nowhere_but_the_page(home: Path) -> None:
    """What was typed is in none of the places it could have leaked to."""
    print("where the typed text is not")
    needles = [USER.encode(), SECRET.encode(), SECRET[:24].encode()]
    dbs = [p for p in home.glob("db.sqlite*") if p.is_file()]
    blob = b"".join(p.read_bytes() for p in dbs)
    check(len(blob) > 0 and not any(n in blob for n in needles),
          "not in the database, event log included", ", ".join(str(p.name) for p in dbs))
    every = [p for p in home.rglob("*") if p.is_file()]
    check(not any(n in p.read_bytes() for p in every for n in needles),
          f"nor in any of the {len(every)} files of the daemon's home")
    logs = [p for p in (home / "logs").rglob("*") if p.is_file()] + [TMP / "daemon.out"]
    text = b"".join(p.read_bytes() for p in logs)
    check(b"handover" in text or b"login" in text, "the daemon's log does have the handover in it",
          text[-300:].decode(errors="replace"))
    check(not any(n in text for n in needles), "and not what was typed")


async def real_chrome(chrome: str, env: dict, port: int, token: str) -> None:
    """The same sign-in against a real browser and a real form (by hand)."""
    page = TMP / "site"
    page.mkdir()
    (page / "login.html").write_text(
        "<!doctype html><title>Sign in</title><form"
        " onsubmit=\"localStorage.u=this.u.value;localStorage.p=this.p.value;"
        "location.href='home.html';return false\">"
        "<input name=u style='font-size:20px;margin:20px'><br>"
        "<input name=p type=password style='font-size:20px;margin:20px'><br>"
        "<button>Sign in</button></form>")
    (page / "home.html").write_text("<!doctype html><title>Home</title><p id=welcome>welcome</p>")
    web = subprocess.Popen([sys.executable, "-m", "http.server", str(free_port()), "-b", "127.0.0.1"],
                           cwd=page, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    web_port = int(web.args[3])
    # Port 0: the browser picks one (a shared computer's wrapper may insist)
    # and says which on stderr.
    profile = Path(os.environ.get("DIVAN_TEST_CHROME_PROFILE") or TMP / "chrome")
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "DevToolsActivePort").unlink(missing_ok=True)
    browser = subprocess.Popen([chrome, "--headless=new", "--remote-debugging-port=0",
                                f"--user-data-dir={profile}", "--no-first-run", "--use-mock-keychain",
                                "--window-size=800,600", f"http://127.0.0.1:{web_port}/login.html"],
                               stdout=subprocess.DEVNULL, stderr=open(TMP / "chrome.err", "w"))
    try:
        cdp = 0
        for _ in range(150):
            try:
                said = re.search(r"DevTools listening on ws://127\.0\.0\.1:(\d+)/", (TMP / "chrome.err").read_text())
                cdp = cdp or int(said.group(1))
                if any("login" in t.get("url", "") for t in captcha.pages(cdp)):
                    break
            except Exception:
                pass
            await asyncio.sleep(0.2)
        # The fields as the page lays them out, for the tap.
        tabs = captcha.pages(cdp)
        pg = captcha.Page(next(t for t in tabs if "login" in t["url"])["webSocketDebuggerUrl"])
        await pg.connect()
        # The tab has its address before its form: asked until the field is there.
        for _ in range(50):
            doc = await pg("DOM.getDocument", depth=-1)
            nid = (await pg("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector="input[name=u]"))["nodeId"]
            if nid:
                break
            await asyncio.sleep(0.2)
        q = (await pg("DOM.getBoxModel", nodeId=nid))["model"]["border"]
        await pg.close()
        fields = {"user": (min(q[0::2]), min(q[1::2]), max(q[0::2]) - min(q[0::2]), max(q[1::2]) - min(q[1::2]))}

        async def landed():
            # What the page itself kept when the form was sent, read on /home.
            for _ in range(50):
                t = next((t for t in captcha.pages(cdp) if "home" in t["url"]), None)
                if t:
                    p = captcha.Page(t["webSocketDebuggerUrl"])
                    await p.connect()
                    r = await p("Runtime.evaluate", returnByValue=True,
                                expression="({user: localStorage.u, password: localStorage.p})")
                    await p.close()
                    return r["result"]["value"]
                await asyncio.sleep(0.2)
            return None

        uri = f"ws://127.0.0.1:{port}/ws?token={token}"
        async with websockets.connect(uri, max_size=16 * 1024 * 1024) as ws:
            phone = Phone(ws)
            await phone.call("hello", {"device_name": "test phone", "lang": "en"})
            chat = await phone.call("chat.create", {"provider": "claude", "cwd": str(TMP / "projects")})
            print("the same against a real headless Chrome")
            await sign_in(phone, chat["id"], cdp, env, "login.html", fields, landed)
            phone.reader.cancel()
    finally:
        browser.terminate()
        web.terminate()
        for p in (browser, web):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


async def main_async(env: dict, port: int, token: str, daemon: Daemon) -> None:
    tab = await SignInTab().start()
    try:
        await drive(env, port, token, tab, daemon)
    finally:
        tab.server.close()
    check("Runtime.enable" not in tab.methods, "Runtime.enable was never sent to the page")
    chrome = os.environ.get("DIVAN_TEST_CHROME")
    if chrome:
        await real_chrome(chrome, env, port, token)


def main() -> None:
    (TMP / "projects").mkdir(parents=True)
    bare = TMP / "bin"
    bare.mkdir()
    port = free_port()
    cfg = Config.load()
    cfg.bind = ["127.0.0.1"]
    cfg.allowed_roots = [str(TMP / "projects")]
    cfg.auto_update = False
    cfg.demo = True
    # Written down before the device: adding one writes only the device,
    # and the daemon started below reads these from the file.
    cfg.save()
    _, token = cfg.add_device("test")
    home = Path(os.environ["DIVAN_HOME"])
    (TMP / "userhome").mkdir()
    env = {"DIVAN_HOME": str(home), "DIVAN_PORT": str(port), "PATH": f"{bare}:/usr/bin:/bin",
           "HOME": str(TMP / "userhome"), "PYTHONPATH": str(ROOT),
           "DIVAN_LANG_DIR": str(TMP / "lang"), "DIVAN_SHARED_LANG_DIR": str(TMP / "shared-lang")}
    daemon = Daemon(env, port)
    daemon.start()
    try:
        asyncio.run(main_async(env, port, token, daemon))
    finally:
        daemon.stop()
    nowhere_but_the_page(home)
    if failures:
        print(f"\n{len(failures)} failed; files kept in {TMP}")
        sys.exit(1)
    shutil.rmtree(TMP, ignore_errors=True)
    print("\nall passed")


if __name__ == "__main__":
    main()
