"""captcha.py without a browser: where a touch lands, and what is never sent."""
import asyncio
from pathlib import Path

import pytest

from divan import captcha


class StubPage:
    def __init__(self):
        self.sent = []
        self.ws = object()
        self.lock = asyncio.Lock()

    async def __call__(self, method, timeout=15, **params):
        self.sent.append((method, params))
        return {}

    async def close(self):
        self.ws = None


def _case(desk, box):
    c = captcha.Case(id="c1", chat_id="chat", port=1, url="u", title="t", selector=None,
                     whole=False, page=StubPage(), box=box)
    c.shown[1] = box
    desk.cases[c.id] = c
    return c


def test_a_tap_lands_in_the_box_and_never_outside():
    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 100, "y": 200, "w": 300, "h": 80})
        await desk.input("c1", [{"type": "tap", "x": 0.5, "y": 0.5}, {"type": "tap", "x": 9, "y": -3}], 1)
        presses = [p for m, p in c.page.sent if p.get("type") == "mousePressed"]
        assert (presses[0]["x"], presses[0]["y"]) == (250, 240)
        assert (presses[1]["x"], presses[1]["y"]) == (400, 200)     # held to the corner
    asyncio.run(run())


def test_a_tap_belongs_to_the_frame_it_was_made_on():
    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        c.shown[2] = {"x": 50, "y": 50, "w": 400, "h": 600}
        c.box = c.shown[2]
        await desk.input("c1", [{"type": "tap", "x": 1, "y": 1}], 1)
        press = next(p for m, p in c.page.sent if p.get("type") == "mousePressed")
        assert (press["x"], press["y"]) == (100, 100)
    asyncio.run(run())


def test_a_drag_is_pressed_moved_and_released():
    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 200, "h": 100})
        await desk.input("c1", [{"type": "drag", "points": [[0, 0.5, 0], [0.5, 0.5, 10], [1, 0.5, 20]]}], 1)
        kinds = [p.get("type") for m, p in c.page.sent if m == "Input.dispatchMouseEvent"]
        assert kinds[1] == "mousePressed" and kinds[-1] == "mouseReleased"
        assert c.page.sent[-1][1]["x"] == 200
    asyncio.run(run())



def test_a_scroll_turns_the_wheel_inside_the_box_and_no_further():
    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 100, "w": 800, "h": 600})
        await desk.input("c1", [{"type": "scroll", "x": 0.5, "y": 2, "dx": 0, "dy": 99999}], 1)
        (m, p), = c.page.sent
        assert (m, p["type"], p["x"], p["y"]) == ("Input.dispatchMouseEvent", "mouseWheel", 400, 700)
        assert (p["deltaX"], p["deltaY"]) == (0, captcha.SCROLL_MAX)
    asyncio.run(run())

def test_finish_tells_once_and_input_is_refused_after():
    async def run():
        told = []

        async def tell(what, c):
            told.append((what, c.state))
        desk = captcha.Desk(tell)
        _case(desk, {"x": 0, "y": 0, "w": 10, "h": 10})
        await desk.finish("c1", "solved")
        await desk.finish("c1", "cancelled")
        assert told == [("closed", "solved")]
        with pytest.raises(captcha.CaptchaError):
            await desk.input("c1", [{"type": "tap", "x": 0, "y": 0}])
    asyncio.run(run())


def test_runtime_enable_is_never_sent():
    src = Path(captcha.__file__).read_text()
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith(("#", "*")))
    assert '"Runtime.enable"' not in code


@pytest.mark.parametrize("frame", [0, -1, 99, "1", 1.5, True])
def test_unknown_frame_is_rejected_before_any_page_input(frame):
    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        c.sent["viewer"] = ("previous-image", 0.0)
        with pytest.raises(captcha.CaptchaError) as error:
            await desk.input(c.id, [{"type": "tap", "x": 0.5, "y": 0.5}], frame)
        assert error.value.code == "stale_frame"
        assert c.page.sent == []
        assert c.sent == {}
    asyncio.run(run())


def test_keys_are_typed_whatever_frame_they_name_and_a_tap_is_not():
    """Keys go to the focused field. Refusing them for a frame gone by while
    they queued would drop letters the person's own field had already counted;
    a tap still belongs to the picture it was made on."""
    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        await desk.input(c.id, [{"type": "text", "text": "pw"}, {"type": "key", "key": "Enter"}], 99)
        assert c.page.sent[0] == ("Input.insertText", {"text": "pw"})
        assert [p["key"] for m, p in c.page.sent if m == "Input.dispatchKeyEvent"] == ["Enter", "Enter"]
        c.page.sent.clear()
        await desk.input(c.id, [{"type": "key", "key": "Tab", "shift": True}, {"type": "key", "key": "Tab"}])
        assert [p["modifiers"] for _, p in c.page.sent] == [8, 8, 0, 0]       # Shift+Tab goes back a field
        with pytest.raises(captcha.CaptchaError) as error:
            await desk.input(c.id, [{"type": "text", "text": "x"}, {"type": "tap", "x": 0.5, "y": 0.5}], 99)
        assert error.value.code == "stale_frame"
    asyncio.run(run())


def test_a_sign_in_page_is_shown_whole_and_left_where_it_was_scrolled():
    """A sign-in page is the whole page, never closed in on the focused field,
    which is only marked on it (never its value), so the person taps the next
    field as on a page of their own. The focused field is brought back into
    the window when it leaves it, but not after a scroll, until a tap or a key."""
    class FieldPage(StubPage):
        def __init__(self):
            super().__init__()
            self.field = {"x": 600, "y": 500, "w": 200, "h": 30, "secret": False}
            self.follow = []

        async def viewport(self):
            return {"w": 1280, "h": 800, "px": 0, "py": 0, "dpr": 1}

        async def focused(self, follow=True):
            self.follow.append(follow)
            return dict(self.field)

        async def __call__(self, method, **params):
            return {"data": str(self.field["y"])} if method == "Page.captureScreenshot" else {}

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 1280, "h": 800})
        c.page, c.whole, c.reason = FieldPage(), True, "login"

        async def frame():
            c.box_at = 0.0          # past BOX_FRESH_S: the focus is looked at again
            return await desk.frame(c.id, 720, "v")
        whole = {"x": 0, "y": 0, "w": 1280, "h": 800}
        first = await frame()
        assert c.box == whole and c.page.follow[-1] is True
        assert first["focus"] == {"x": 600 / 1280, "y": 500 / 800, "w": 200 / 1280, "h": 30 / 800, "secret": False}
        await desk.input(c.id, [{"type": "scroll", "x": 0.5, "y": 0.5, "dx": 0, "dy": 300}], c.seq)
        c.page.field["y"] = 200     # the page moved under the wheel
        await frame()
        assert c.box == whole and c.page.follow[-1] is False
        await desk.input(c.id, [{"type": "tap", "x": 0.5, "y": 0.5}], c.seq)
        await frame()
        assert c.box == whole and c.page.follow[-1] is True
    asyncio.run(run())


def test_expired_frame_forces_a_fresh_image_even_when_pixels_are_unchanged():
    async def run():
        from types import SimpleNamespace
        from divan.errors import Err
        from divan.server import Server

        class StillPage(StubPage):
            async def viewport(self):
                return {"w": 100, "h": 100, "px": 0, "py": 0, "dpr": 1}

            async def __call__(self, method, **params):
                assert method == "Page.captureScreenshot"
                return {"data": "dummy-image"}

        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        server = object.__new__(Server)
        server.captchas = desk
        viewer = SimpleNamespace(id="original")
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        c.page = StillPage()
        c.whole = True
        first = await desk.frame(c.id, viewer="original")
        for i in range(12):
            await desk.frame(c.id, viewer=f"other-{i}")
        assert first["frame"] not in c.shown
        assert (await desk.frame(c.id, viewer="original"))["same"]
        with pytest.raises(Err) as error:
            await server.h_captcha_input(viewer, {
                "id": c.id, "actions": [{"type": "tap"}], "frame": first["frame"],
            })
        assert error.value.code == "stale_frame"
        fresh = await server.h_captcha_frame(viewer, {"id": c.id})
        assert fresh["jpeg"] == first["jpeg"]
        assert fresh["frame"] in c.shown
        # Empty input checks compatibility without operating a page.
        await desk.input(c.id, [], fresh["frame"])
        await desk.input(c.id, [])
    asyncio.run(run())



def test_a_frame_names_the_host_the_page_is_on_now():
    """The place a person types a password into is said by the page's own
    address as it is now, not as it was when the handover opened, and never by
    its title. A page that moves to another site and looks the same is drawn
    again, so the new host reaches a view that already has the picture."""
    class MovingPage(StubPage):
        url = "https://accounts.example.com/signin"

        async def viewport(self):
            return {"w": 100, "h": 100, "px": 0, "py": 0, "dpr": 1}

        async def current_url(self):
            return self.url

        async def focused(self, follow=True):
            return None

        async def __call__(self, method, **params):
            return {"data": "same-picture"} if method == "Page.captureScreenshot" else {}

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        c.page, c.whole, c.reason, c.title = MovingPage(), True, "login", "accounts.example.com"
        assert (await desk.frame(c.id, viewer="v"))["host"] == "accounts.example.com"
        c.page.url = "https://look-alike.example.net/signin"
        moved = await desk.frame(c.id, viewer="v")
        assert not moved.get("same") and moved["host"] == "look-alike.example.net"
        c.page.url = "blob:https://maker.example.org/6d1c"
        assert (await desk.frame(c.id, viewer="v"))["host"] == "maker.example.org"
        c.page.url = "about:blank"
        assert (await desk.frame(c.id, viewer="v"))["host"] == ""
    asyncio.run(run())


def test_input_is_refused_when_the_tab_moved_to_another_host():
    class MovingPage(StubPage):
        url = "https://accounts.example.com/signin"

        async def viewport(self):
            return {"w": 100, "h": 100, "px": 0, "py": 0, "dpr": 1}

        async def current_url(self):
            return self.url

        async def focused(self, follow=True):
            return None

        async def __call__(self, method, **params):
            self.sent.append((method, params))
            return {"data": "same-picture"} if method == "Page.captureScreenshot" else {}

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        c.page, c.whole, c.reason = MovingPage(), True, "login"
        f = await desk.frame(c.id, viewer="v")
        assert f["host"] == "accounts.example.com"
        c.page.sent.clear()
        await desk.input(c.id, [{"type": "text", "text": "ok"}], host="accounts.example.com")
        assert c.page.sent == [("Input.insertText", {"text": "ok"})]
        c.page.sent.clear()
        c.page.url = "https://other.example.net/signin"
        for kw in ({"host": "accounts.example.com"}, {}):
            c.sent["v"] = ("digest", 9e9)
            with pytest.raises(captcha.CaptchaError) as exc:
                await desk.input(c.id, [{"type": "text", "text": "secret"}], **kw)
            assert exc.value.code == "stale_frame"
            assert c.page.sent == []
            assert c.sent == {}
        fresh = await desk.frame(c.id, viewer="v")
        assert fresh["host"] == "other.example.net"
    asyncio.run(run())


def test_page_focused_evaluates_single_arrow_function_call():
    import shutil
    import subprocess

    assert not captcha.FOCUS_JS.rstrip().endswith("()")

    class EvalPage(StubPage):
        current_expr = ""
        focused = captcha.Page.focused

        async def __call__(self, method, **params):
            self.current_expr = params["expression"]
            node = shutil.which("node")
            if node:
                script = (
                    "let scrolled = false;"
                    "global.innerHeight = 400; global.innerWidth = 600;"
                    "const el = { tagName: 'INPUT', type: 'password',"
                    "  scrollIntoView: () => { scrolled = true; },"
                    "  getBoundingClientRect: () => ({ left: 10, top: scrolled ? 50 : 500,"
                    "    right: 210, bottom: scrolled ? 80 : 530, width: 200, height: 30 }) };"
                    "global.document = { body: {}, activeElement: el };"
                    f"console.log(JSON.stringify({self.current_expr}));"
                )
                out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout
                import json
                return {"result": {"value": json.loads(out)}}
            return {"result": {"value": {"x": 10, "y": 50, "w": 200, "h": 30, "secret": True}}}

    async def run():
        pg = EvalPage()
        got = await pg.focused(follow=True)
        assert got == {"x": 10.0, "y": 50.0, "w": 200.0, "h": 30.0, "secret": True}
        if shutil.which("node"):
            stay = await pg.focused(follow=False)
            assert stay["y"] == 500.0 and stay["secret"] is True
    asyncio.run(run())


def test_discovery_and_pages_stay_on_this_users_local_ports(monkeypatch, tmp_path):
    import io
    import json
    import os
    from types import SimpleNamespace

    seen_cmds = []

    active_dir = tmp_path / "profile"
    active_dir.mkdir()
    (active_dir / "DevToolsActivePort").write_text("9333\n/devtools/browser/1\n")
    link_dir = tmp_path / "linked"
    link_dir.mkdir()
    target = tmp_path / "elsewhere"
    target.write_text("9444\n")
    (link_dir / "DevToolsActivePort").symlink_to(target)

    def fake_run(cmd, **kw):
        seen_cmds.append(cmd)
        text = (
            "chrome --remote-debugging-port=9222\n"
            f"chrome --remote-debugging-port=0 --user-data-dir={active_dir}\n"
            f"chrome --remote-debugging-port=0 --user-data-dir={link_dir}\n"
        )
        return SimpleNamespace(stdout=text, returncode=0)

    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        probe.listen(1)
        probe_port = probe.getsockname()[1]
        assert captcha._port_owned(probe_port) is True
    assert captcha._port_owned(probe_port) is False

    monkeypatch.setattr(captcha.subprocess, "run", fake_run)
    ports = captcha.debug_ports()
    if hasattr(os, "getuid"):
        assert seen_cmds[0][:3] == ["ps", "-U", str(os.getuid())]
        assert ports == [9222, 9333]
    else:
        assert 9222 in ports

    monkeypatch.setattr(captcha, "_port_owned", lambda p: p == 9222)
    with pytest.raises(captcha.CaptchaError) as refused:
        captcha.pages(9999)
    assert refused.value.code == "no_browser"

    listing = [
        {"type": "page", "url": "https://a.example", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/ok"},
        {"type": "page", "url": "https://b.example", "webSocketDebuggerUrl": "ws://127.0.0.1:9999/devtools/page/wrong-port"},
        {"type": "page", "url": "https://c.example", "webSocketDebuggerUrl": "ws://other.example:9222/devtools/page/remote"},
        {"type": "page", "url": "https://d.example", "webSocketDebuggerUrl": "ws://u:p@127.0.0.1:9222/devtools/page/auth"},
        {"type": "page", "url": "https://e.example", "webSocketDebuggerUrl": "wss://127.0.0.1:9222/devtools/page/tls"},
    ]
    monkeypatch.setattr(captcha.urllib.request, "urlopen",
                        lambda url, timeout=3: io.BytesIO(json.dumps(listing).encode()))
    kept = captcha.pages(9222)
    assert [t["url"] for t in kept] == ["https://a.example"]


def test_selector_is_used_alone_for_login_and_preferred_for_captcha():
    class BoxPage(StubPage):
        boxes = captcha.Page.boxes

        async def viewport(self):
            return {"w": 1280, "h": 800, "px": 0, "py": 0, "dpr": 1}

        async def __call__(self, method, **params):
            if method == "DOM.getDocument":
                return {"root": {"nodeId": 1}}
            if method == "DOM.querySelectorAll":
                sel = params["selector"]
                if sel == "#otp":
                    return {"nodeIds": [10]}
                if sel == "#missing":
                    return {"nodeIds": []}
                return {"nodeIds": [20]}
            if method == "DOM.getBoxModel":
                if params["nodeId"] == 10:
                    return {"model": {"border": [10, 10, 90, 10, 90, 50, 10, 50]}}      # 80x40
                return {"model": {"border": [0, 0, 400, 0, 400, 400, 0, 400]}}          # 400x400 widget
            return {}

    async def run():
        pg = BoxPage()
        assert [b["node"] for b in await pg.boxes("#otp", known=False)] == [10]
        assert await pg.boxes("#missing", known=False) == []
        assert [b["node"] for b in await pg.boxes("#otp", known=True)] == [10]
        assert [b["node"] for b in await pg.boxes("#missing", known=True)] == [20]
    asyncio.run(run())


def test_open_skips_a_tab_already_held_by_an_open_handover(monkeypatch):
    tabs = [
        {"type": "page", "url": "https://a.example", "title": "A",
         "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/1"},
        {"type": "page", "url": "https://b.example", "title": "B",
         "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/2"},
    ]
    monkeypatch.setattr(captcha, "pages", lambda port: list(tabs))

    class FakePage(StubPage):
        def __init__(self, ws_url):
            super().__init__()
            self.ws_url = ws_url

        async def connect(self):
            return None

        async def boxes(self, extra=None, *, known=True):
            return [{"node": 1, "x": 0, "y": 0, "w": 100, "h": 100, "sel": "iframe"}]

    monkeypatch.setattr(captcha, "Page", FakePage)

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        first = await desk.open(port=9222)
        second = await desk.open(port=9222)
        try:
            assert first.url == "https://a.example"
            assert second.url == "https://b.example"
        finally:
            await desk.close_all()
    asyncio.run(run())


def test_selector_handover_waits_for_consecutive_misses_across_a_reload(monkeypatch):
    monkeypatch.setattr(captcha, "WATCH_EVERY_S", 0.005)

    class ReloadingPage(StubPage):
        looks = [False, False, True, False, False, False]

        async def has(self, selector):
            return self.looks.pop(0) if self.looks else False

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        c.page, c.reason, c.selector, c.deadline = ReloadingPage(), "login", "#login-form", 9e12
        await asyncio.wait_for(desk._watch(c), 1.0)
        assert c.state == "solved"
        assert c.page.looks == []
    asyncio.run(run())


def test_cancelling_a_waiting_open_cancels_the_handover_unless_stopping():
    from types import SimpleNamespace
    from divan.server import Server

    class ReadyCase:
        def __init__(self, cid):
            self.id = cid
            self.state = "open"
            self.done = asyncio.Event()

        def public(self):
            return {"id": self.id, "state": self.state}

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        srv = object.__new__(Server)
        srv.captchas = desk
        srv.stopping = False

        async def fake_open(**kw):
            c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
            c.id = f"case-{len(desk.cases)}"
            desk.cases[c.id] = c
            return c

        desk.open = fake_open
        task = asyncio.create_task(srv.h_captcha_open(SimpleNamespace(id="cli"), {"wait": True}))
        await asyncio.sleep(0.02)
        cid = next(iter(desk.cases))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert desk.cases[cid].state == "cancelled"

        desk.cases.clear()
        srv.stopping = True
        task2 = asyncio.create_task(srv.h_captcha_open(SimpleNamespace(id="cli"), {"wait": True}))
        await asyncio.sleep(0.02)
        cid2 = next(iter(desk.cases))
        task2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task2
        assert desk.cases[cid2].state == "open"
    asyncio.run(run())


def test_selector_scoped_login_reports_focused_field_within_box():
    class ScopedPage(StubPage):
        field = {"x": 150, "y": 220, "w": 100, "h": 20, "secret": True}

        async def viewport(self):
            return {"w": 800, "h": 600, "px": 0, "py": 0, "dpr": 1}

        async def boxes(self, extra=None, *, known=True):
            assert extra == "#login-form" and known is False
            return [{"node": 1, "x": 106, "y": 106, "w": 188, "h": 188, "sel": "#login-form"}]

        async def focused(self, follow=True):
            return dict(self.field)

        async def __call__(self, method, **params):
            return {"data": "crop"} if method == "Page.captureScreenshot" else {}

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, None)
        c.page, c.whole, c.reason, c.selector = ScopedPage(), False, "login", "#login-form"
        c.shown.clear()
        got = await desk.frame(c.id, 720, "v")
        # Box with PAD=6 around (106, 106, 188, 188) is (100, 100, 200, 200).
        assert got["focus"] == {"x": 0.25, "y": 0.6, "w": 0.5, "h": 0.1, "secret": True}
        c.page.field = {"x": 10, "y": 10, "w": 40, "h": 20, "secret": False}
        c.box_at = 0.0
        outside = await desk.frame(c.id, 720, "v")
        assert outside["focus"] is None
    asyncio.run(run())


# ── handovers: login and code (`divan handover`) ─────────────────────────────

def test_until_is_read_or_refused():
    assert captcha.parse_until(None) is None and captcha.parse_until("") is None
    assert captcha.parse_until("url:/home") == ("url", "/home")
    assert captcha.parse_until("selector:#welcome .x") == ("selector", "#welcome .x")
    assert captcha.parse_until("gone") == ("gone", "")
    for bad in ("url:", "title:x", "somewhere"):
        with pytest.raises(captcha.CaptchaError) as error:
            captcha.parse_until(bad)
        assert error.value.code == "bad_until"


def test_a_password_manager_paste_is_typed_whole():
    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
        long = "k" * 900
        await desk.input("c1", [{"type": "text", "text": long}], 1)
        assert c.page.sent == [("Input.insertText", {"text": long})]
        c.page.sent.clear()
        await desk.input("c1", [{"type": "text", "text": "x" * 5000}], 1)
        assert len(c.page.sent[0][1]["text"]) == captcha.TEXT_MAX >= 1000
    asyncio.run(run())


class _ShotPage(StubPage):
    """A page whose screenshot is whatever `picture` says: still until a test
    changes it."""
    picture = "still-page"

    async def viewport(self):
        return {"w": 100, "h": 100, "px": 0, "py": 0, "dpr": 1}

    async def __call__(self, method, **params):
        assert method == "Page.captureScreenshot"
        return {"data": self.picture}


def _frames():
    from types import SimpleNamespace
    from divan.server import Server

    desk = captcha.Desk(lambda *_: asyncio.sleep(0))
    server = object.__new__(Server)
    server.captchas = desk
    c = _case(desk, {"x": 0, "y": 0, "w": 100, "h": 100})
    c.page, c.whole = _ShotPage(), True
    phone = SimpleNamespace(id="phone-1")

    async def ask(viewer=None, dev=phone):
        d = {"id": c.id, "width": 720}
        if viewer is not None:
            d["viewer"] = viewer
        return await server.h_handover_frame(dev, d)
    return c, ask


def test_a_second_view_on_the_same_phone_is_sent_the_picture_of_a_still_page():
    """The chat's card, then Full screen over it, then the card after the chat
    is left and opened again (or a push tap): each is a new view on the same
    phone and starts with no picture, so each is sent the still page's jpeg."""
    async def run():
        c, ask = _frames()
        card = await ask("card-1")
        assert card.get("jpeg") == "still-page"
        assert (await ask("card-1")).get("same") is True        # nothing new for the card
        full = await ask("full-1")                              # Full screen, same phone
        assert full.get("jpeg") == "still-page" and "same" not in full
        again = await ask("card-2")                             # the chat opened again
        assert again.get("jpeg") == "still-page"
        assert (await ask("full-1")).get("same") is True and (await ask("card-2")).get("same") is True
        # Each picture sent is a frame a tap can be made on.
        for f in (card, full, again):
            assert f["frame"] in c.shown
    asyncio.run(run())


def test_back_from_full_screen_the_card_is_sent_the_page_as_it_is_now():
    """The page changed under the full screen and then sat still: the card
    returning is told about it, not `same` against the full screen's picture."""
    async def run():
        c, ask = _frames()
        assert (await ask("card"))["jpeg"] == "still-page"
        c.page.picture = "grid-after-a-tap"
        assert (await ask("full"))["jpeg"] == "grid-after-a-tap"
        assert (await ask("full")).get("same") is True          # still now
        back = await ask("card")                                # the same card's key, even
        assert back.get("jpeg") == "grid-after-a-tap"
        assert (await ask("card-after-full"))["jpeg"] == "grid-after-a-tap"
    asyncio.run(run())


def test_an_older_app_is_one_view_per_phone_and_a_view_that_went_quiet_is_drawn_again(monkeypatch):
    async def run():
        c, ask = _frames()
        assert (await ask())["jpeg"] == "still-page"            # no viewer key: the device
        assert (await ask()).get("same") is True
        from types import SimpleNamespace
        other = await ask(dev=SimpleNamespace(id="phone-2"))
        assert other["jpeg"] == "still-page"                    # another phone is another view
        assert c.sent.keys() >= {"phone-1", "phone-2"}
        # Its full screen closed and opened again after a pause: drawn afresh.
        monkeypatch.setattr(captcha, "VIEWER_IDLE_S", 0.0)
        assert (await ask())["jpeg"] == "still-page"
    asyncio.run(run())


def test_views_long_gone_are_forgotten():
    async def run():
        c, ask = _frames()
        for i in range(40):
            await ask(f"view-{i}")
        assert len(c.sent) == 40          # all still recent
        for k in list(c.sent):
            c.sent[k] = (c.sent[k][0], 0.0)
        await ask("one-more")
        assert set(c.sent) == {"phone-1/one-more"}
    asyncio.run(run())


def test_until_url_does_not_count_a_match_the_opening_address_already_had():
    start = "https://site.example/login?next=/home"
    r = captcha.url_reached
    assert not r("/home", start, start)                                   # at open: not done
    assert not r("/home", "https://site.example/login?next=/home&error=1", start)
    assert not r("/home", "https://site.example/two-step?next=/home", start)
    assert not r("/home", "https://site.example/login?next=/home#again", start)
    assert r("/home", "https://site.example/home", start)
    assert r("/home", "https://site.example/home?welcome=1", start)
    # No match at open: any address with it, as before.
    plain = "https://site.example/login?next=%2Fhome"
    assert r("/home", "https://site.example/home", plain)
    assert not r("/home", plain, plain) and not r("/home", "", plain)
    # Already in the opening page's own path: another page with it.
    deep = "https://site.example/account/sign-in"
    assert not r("/account", deep + "?error=1", deep)
    assert r("/account", "https://site.example/account/feed", deep)


def test_a_handover_with_no_chat_is_pushed_with_its_reason(monkeypatch):
    """The computer's own sign-in hit a login or code page: the push opens the
    full screen, which needs the reason to title it and mask a password."""
    from types import SimpleNamespace
    from divan import server as srv

    sent = []

    async def push(tokens, host, text, data):
        sent.append(data)
    monkeypatch.setattr(srv, "send_push", push)

    async def run():
        s = object.__new__(srv.Server)
        s.cfg = SimpleNamespace(host_name="mac", devices={})

        async def broadcast(_):
            return None
        s.broadcast = broadcast
        s._phones = lambda: [SimpleNamespace(id="d1", push_token="tok", lang="en")]
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        for reason in ("login", "code", "captcha"):
            c = _case(desk, {"x": 0, "y": 0, "w": 10, "h": 10})
            c.chat_id, c.reason = None, reason
            await s._captcha_told("open", c)
        assert [(d["kind"], d["reason"]) for d in sent] == [("captcha", "login"), ("captcha", "code"),
                                                           ("captcha", "captcha")]
        assert all(d["captcha_id"] == "c1" and d["chat_id"] is None for d in sent)
    asyncio.run(run())


def test_outcome_is_all_the_agent_hears():
    desk = captcha.Desk(lambda *_: asyncio.sleep(0))
    c = _case(desk, {"x": 0, "y": 0, "w": 10, "h": 10})
    c.reason = "login"
    assert c.public()["outcome"] is None
    for state, outcome in (("solved", "done"), ("cancelled", "cancelled"), ("timeout", "timeout"),
                           ("gone", "cancelled")):
        c.state = state
        assert c.public()["outcome"] == outcome and c.public()["reason"] == "login"


def test_a_login_ends_when_the_page_reaches_until():
    class Nav(StubPage):
        url = "https://site.example/login"
        current_url = captcha.Page.current_url

        async def __call__(self, method, timeout=15, **params):
            self.sent.append((method, params))
            if method == "Page.getNavigationHistory":
                return {"currentIndex": 0, "entries": [{"url": self.url}]}
            return {}

    async def run():
        desk = captcha.Desk(lambda *_: asyncio.sleep(0))
        c = _case(desk, {"x": 0, "y": 0, "w": 10, "h": 10})
        c.page, c.reason, c.whole, c.start_url = Nav(), "login", True, Nav.url
        c.until = ("url", "/home")
        assert not await desk._over(c)
        c.page.url = "https://site.example/two-step"
        assert not await desk._over(c)
        c.page.url = "https://site.example/home"
        assert await desk._over(c)
        c.until = None                       # no --until: the page leaving its address
        c.page.url = Nav.url + "#again"
        assert not await desk._over(c)
        c.page.url = "https://site.example/code"
        assert await desk._over(c)
        # Opened at an address that already has /home in its query.
        c.until, c.start_url = ("url", "/home"), "https://site.example/login?next=/home"
        c.page.url = c.start_url
        assert not await desk._over(c)
        c.page.url = "https://site.example/home"
        assert await desk._over(c)
        assert all(m != "Runtime.enable" for m, _ in c.page.sent)
    asyncio.run(run())


def test_a_restart_closes_an_open_handover_as_dropped(tmp_path):
    from divan.db import DB
    path = tmp_path / "db.sqlite"
    db = DB(path)
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="ask", cwd="/tmp")
    db.append_event(chat["id"], "handover.open", {"handover_id": "h-open", "reason": "login"})
    db.append_event(chat["id"], "handover.open", {"handover_id": "h-done", "reason": "code"})
    db.append_event(chat["id"], "handover.closed", {"handover_id": "h-done", "reason": "code", "state": "done"})
    db._c.close()

    db = DB(path)          # the daemon starting again
    closed = [e["data"] for e in db.events(chat["id"]) if e["event"] == "handover.closed"]
    assert closed == [{"handover_id": "h-done", "reason": "code", "state": "done"},
                      {"handover_id": "h-open", "reason": "login", "state": "dropped"}]
    db._c.close()
    db = DB(path)          # and once only
    assert len([e for e in db.events(chat["id"]) if e["event"] == "handover.closed"]) == 2


def test_the_preamble_sends_sign_ins_and_codes_to_a_handover(tmp_path):
    """Every agent is told: a sign-in is its own to try first with what the
    computer holds; with no credential it asks the person once, for the password
    the safe way or a window to sign in themselves, and opens that card only on
    a yes; a captcha or a code it cannot reach goes to them unasked. A card is
    opened only when the person's own message started the turn or the work whose
    result woke it (never in a routine: there the window is offered when they
    next write), said where it is, offered again after a timeout, checked first
    and driven headless at phone size. How a password is taken is the secret lines'
    to say, and the flags it names are the command's own."""
    import subprocess
    import sys

    from divan import preamble, security
    from divan.config import Config
    from divan.providers.base import ProviderConfig

    line = preamble.captcha_line()
    assert f"{sys.executable} -P -m divan handover --reason captcha|login|code" in line
    assert "A sign-in in a browser you drive is yours first" in line and "never solve one" in line
    for rule in ("Never retry a password a site refused", "signing in is not signing up", "or use a solving service",
                 # no credential: one message, two safe ways, a card only on a yes
                 "With no credential, ask the person in one message: the password the safe way",
                 "or shall you open the page in a window for them to sign in; open that card only on a yes",
                 "goes to them unasked: say you are opening the window",
                 # only for somebody who is there, said where it is, and again after a timeout
                 "Open a card only when the person's own message started this turn, or the work whose result "
                 "woke you", "a card waits 10 minutes",
                 "say \"the window is just below\"", "offer it again after a timeout",
                 "otherwise open none: say what is needed, and offer the window when they next write",
                 # a card that shows something
                 "First check with a DevTools screenshot that the page shows the sign-in form",
                 "headless at phone size (`--headless=new --window-size=430,900`)",
                 "a headed one on a sleeping screen streams nothing"):
        assert rule in line, rule
    # Taking a password and keeping it off a command line are the secret lines' (kept short).
    assert "stdin" not in line and "plain text" not in line and len(line) - len(sys.executable) < 1600
    assert "`outcome: done`" in line and "never what they typed" in line
    # The numbers and words it names are the card's own.
    assert captcha.DEFAULT_TIMEOUT_S == 10 * 60
    # The commands it suggests are not refused, nor put to the person.
    for cmd in ("security dump-keychain | grep svce",
                "/opt/browsers/chrome-bin --headless=new --window-size=430,900 --remote-debugging-port=0 "
                "--user-data-dir=\"$HOME/.divan/browser/site\" https://site.example/login",
                f"{sys.executable} -P -m divan handover --reason login --port 9222 --url-match site.example "
                "--until url:/home"):
        assert security.prints_secret(cmd) is None, cmd
        assert security.destructive_reason(cmd, cwd=str(tmp_path)) is None, cmd
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None)
    for tool in ("claude", "codex", "gemini"):
        assert line in preamble.build(Config(), pc, tool), tool
    helped = subprocess.run([sys.executable, "-m", "divan", "handover", "--help"], cwd=Path(__file__).parents[1],
                            capture_output=True, text=True, timeout=60)
    assert helped.returncode == 0, helped.stderr
    for flag in ("--reason", "--url-match", "--port", "--selector", "--until", "--timeout"):
        assert flag in helped.stdout, flag
    for flag in ("--reason", "--url-match", "--port", "--until"):
        assert flag in line, flag
    assert "{captcha,login,code}" in helped.stdout
