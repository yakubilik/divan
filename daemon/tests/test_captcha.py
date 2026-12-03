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
