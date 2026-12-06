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
        c.sent["viewer"] = "previous-image"
        with pytest.raises(captcha.CaptchaError) as error:
            await desk.input(c.id, [{"type": "tap", "x": 0.5, "y": 0.5}], frame)
        assert error.value.code == "stale_frame"
        assert c.page.sent == []
        assert c.sent == {}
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


def test_the_view_follows_the_focused_field_and_stays_in_the_page():
    vp = {"w": 1280, "h": 800}
    assert captcha.around(None, vp) == {"x": 0, "y": 0, "w": 1280, "h": 800}
    box = captcha.around({"x": 600, "y": 400, "w": 200, "h": 30}, vp)
    assert box["w"] == captcha.FOCUS_MIN_W and box["x"] <= 600 and box["x"] + box["w"] >= 800
    assert box["y"] <= 400 and box["y"] + box["h"] >= 430
    corner = captcha.around({"x": 1250, "y": 790, "w": 20, "h": 8}, vp)
    assert corner["x"] + corner["w"] == 1280 and corner["y"] + corner["h"] == 800
    mark = captcha._within({"x": 600, "y": 400, "w": 200, "h": 30, "secret": True}, box)
    assert 0 <= mark["x"] <= 1 and 0 <= mark["y"] <= 1 and mark["secret"] is True
    assert set(mark) == {"x", "y", "w", "h", "secret"}       # never the field's value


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
    """Every agent is told: a captcha, a sign-in page or a 2FA code goes
    through `divan handover`, never through a password asked for in the chat,
    and the flags it names are the command's own."""
    import subprocess
    import sys

    from divan import preamble
    from divan.config import Config
    from divan.providers.base import ProviderConfig

    line = preamble.captcha_line()
    assert f"{sys.executable} -m divan handover --reason captcha|login|code" in line
    assert "never ask for a password or a code in the chat" in line
    assert "`outcome: done`" in line and "never what they typed" in line
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None)
    for tool in ("claude", "codex"):
        assert line in preamble.build(Config(), pc, tool), tool
    helped = subprocess.run([sys.executable, "-m", "divan", "handover", "--help"], cwd=Path(__file__).parents[1],
                            capture_output=True, text=True, timeout=60)
    assert helped.returncode == 0, helped.stderr
    for flag in ("--reason", "--url-match", "--port", "--selector", "--until", "--timeout"):
        assert flag in helped.stdout, flag
    for flag in ("--reason", "--url-match", "--port", "--until"):
        assert flag in line, flag
    assert "{captcha,login,code}" in helped.stdout
