"""Seeing the computer's screen, and clicking on it.

The agent can already run anything on this machine, but there are things no
agent can do for you: a dialog that wants a real click, a browser sign-in, an
installer that asks a question no tool has an answer for. Until now the only way
through was to walk to the machine. This is the other way.

It is not AnyDesk and is not trying to be. There is no audio and no file
transfer. It is a few frames a second and a pointer — enough to press Allow and
get out, and deliberately not enough to tempt anyone into working this way.

The clipboard is the one exception, and only as text: a password manager's
password or a one-time code has to get onto the machine somehow, and typing it
character by character from a phone is how typos end up in sign-in forms. It
sits behind the same switch as the pointer.

More than one monitor is the exception to that, because a machine with two
screens keeps the dialog you came for on the other one. Displays are listed,
and a frame and a click both name the one they mean.

Why it is written here instead of installed: every VNC server on Windows wants
an administrator to install it, and this daemon runs on machines where nobody
has one. Capture is Pillow (already a dependency) and input is the Win32 API
through ctypes, so nothing new has to be installed for this to work at all.

The permission model is the one thing worth reading twice. Control is off until
somebody turns it on, the switch lives in config.toml so it survives nothing
being connected, and while it is on every connected device is told so — a
machine that can be driven remotely should never be quiet about it.
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import platform
import subprocess
import tempfile
import shutil
import sys
import time

from . import workers

log = logging.getLogger("rac.screen")

if sys.platform == "darwin" and shutil.which("screencapture") is None:
    # Pillow grabs a Mac screen by shelling out to `screencapture`, which lives
    # in /usr/sbin — on PATH in a terminal and not on PATH under launchd. A
    # daemon that starts at login would otherwise report "the screen could not
    # be captured: [Errno 2]" forever, which is a true sentence about the wrong
    # problem.
    os.environ["PATH"] = (os.environ.get("PATH", "") + ":/usr/sbin").lstrip(":")

# Frames are re-encoded on every grab, so the cost is paid per frame and the
# defaults matter. 1280 is legible on a phone held in two hands; JPEG 55 is
# where a screenshot of text stops looking chewed.
MAX_W = 1280
QUALITY = 55
# A floor under the interval between grabs. Capturing is the expensive half and
# it happens on a worker thread, but there is one screen and no point in two
# clients fighting over it faster than either can draw.
MIN_INTERVAL_S = 0.08


class ScreenError(RuntimeError):
    """Something this platform or this machine cannot do."""


# ── capture ──────────────────────────────────────────────────────────────────

_last_grab: tuple[float, tuple, bytes, dict] | None = None
_grab_lock = asyncio.Lock()

# Someone looking at the screen is someone using it. A display that has gone
# to sleep captures as solid black, which reads on the phone as "broken", and
# nothing in the viewer wakes it — so every frame tells the OS a user is here.
# On a Mac that is `caffeinate -u -d`: -u wakes a sleeping display and resets
# the idle timer, -d holds it on. One process at a time, renewed well before
# it runs out; when the frames stop, the machine's own display-sleep setting
# takes over again from that moment.
AWAKE_HOLD_S = 60
AWAKE_RENEW_S = 30
_awake_proc: "subprocess.Popen | None" = None
_awake_since = 0.0


def keep_awake() -> None:
    global _awake_proc, _awake_since
    now = time.time()
    try:
        if sys.platform == "darwin":
            alive = _awake_proc is not None and _awake_proc.poll() is None
            if alive and now - _awake_since < AWAKE_RENEW_S:
                return
            old = _awake_proc
            _awake_proc = subprocess.Popen(
                ["/usr/bin/caffeinate", "-u", "-d", "-t", str(AWAKE_HOLD_S)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            _awake_since = now
            if old is not None and old.poll() is None:
                old.terminate()
                old.wait(timeout=2)
        elif sys.platform == "win32":                           # pragma: no cover
            import ctypes
            ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED = 0x2, 0x1
            ctypes.windll.kernel32.SetThreadExecutionState(
                ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)
    except Exception as exc:
        # A frame is still worth more than an awake display.
        log.debug("could not keep the display awake: %s", exc)


def displays() -> list[dict]:
    """Every screen on this machine, primary first.

    The list is what a client offers as a picker, so it carries a label and a
    size and nothing a browser cannot be told. An empty list is a machine that
    could not be asked — one screen, whichever the platform hands over.
    """
    try:
        out = [{k: v for k, v in d.items() if k in ("id", "label", "w", "h", "primary")}
               for d in _displays_raw()]
    except Exception as exc:                                    # pragma: no cover
        log.warning("the displays could not be listed: %s", exc)
        return []
    return out


def _pick(display: str | None) -> dict | None:
    """The display a request meant, or None for "whatever is default".

    A named display that has since been unplugged falls back rather than
    failing: the frame is the thing being asked for, and the primary screen is
    a better answer than an error.
    """
    try:
        found = _displays_raw()
    except Exception:                                           # pragma: no cover
        return None
    if len(found) < 2:
        return None
    if display:
        for d in found:
            if d["id"] == str(display):
                return d
    return next((d for d in found if d.get("primary")), found[0])


def _grab_mac(d: dict | None = None) -> "Image.Image":          # noqa: F821
    """A Mac frame, with the pointer in it.

    Pillow shells out to `screencapture` too, but without -C — so every frame
    it returns has no cursor, and a screen you cannot see the pointer on is a
    screen you cannot aim at. Worth the twenty lines on its own; asking for
    JPEG instead of PNG on the way out then turns out to cut the whole grab
    from about 0.35s to about 0.14s, which is the difference between three
    frames a second and seven.
    """
    from PIL import Image
    fd, path = tempfile.mkstemp(".jpg")
    os.close(fd)
    try:
        cmd = ["screencapture", "-x", "-C", "-t", "jpg"]
        # -D names a display by its place in the active list, which is the same
        # order the list below is built in.
        if d is not None:
            cmd += ["-D", str(d.get("index", 1))]
        rc = subprocess.call(cmd + [path])
        if rc != 0:
            raise ScreenError(f"screencapture refused to take a picture (exit {rc})")
        img = Image.open(path)
        img.load()
        return img
    except FileNotFoundError as exc:
        raise ScreenError(f"screencapture is not on PATH: {exc}") from exc
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _grab_win(d: dict | None):                                  # pragma: no cover
    """A Windows frame, of one monitor or of the primary one.

    Pillow's default is the primary monitor alone, which on a two-screen desk
    is the one nothing important is ever on. `all_screens` grabs the whole
    virtual desktop instead and the crop below takes the monitor out of it —
    measured against the picture rather than against the numbers, because a
    display scaled to 150% reports coordinates that are not pixels, and the
    ratio between the two is the only honest way to convert.
    """
    from PIL import ImageGrab
    if d is None:
        return ImageGrab.grab()
    img = ImageGrab.grab(all_screens=True)
    vx, vy, vw, vh = _virtual_rect()
    if not vw or not vh:
        return img
    sx, sy = img.width / vw, img.height / vh
    box = (round((d["x"] - vx) * sx), round((d["y"] - vy) * sy),
           round((d["x"] - vx + d["w"]) * sx), round((d["y"] - vy + d["h"]) * sy))
    box = (max(0, box[0]), max(0, box[1]), min(img.width, box[2]), min(img.height, box[3]))
    return img.crop(box) if box[2] > box[0] and box[3] > box[1] else img


def _grab_sync(max_w: int, quality: int, display: str | None = None) -> tuple[bytes, dict]:
    try:
        from PIL import ImageGrab
    except Exception as exc:                                    # pragma: no cover
        raise ScreenError(f"Pillow is not available: {exc}") from exc
    d = _pick(display)
    keep_awake()
    try:
        if sys.platform == "darwin":
            img = _grab_mac(d)
        elif sys.platform == "win32":
            img = _grab_win(d)
        else:
            img = ImageGrab.grab()
    except ScreenError:
        raise
    except Exception as exc:
        # Headless Linux, a locked Windows session, a Mac that has not been
        # given Screen Recording permission: all land here, and all of them
        # mean the same thing to whoever is holding the phone.
        raise ScreenError(f"the screen could not be captured: {exc}") from exc

    full_w, full_h = img.size
    if max_w and full_w > max_w:
        img = img.convert("RGB").resize((max_w, round(full_h * max_w / full_w)))
    elif img.mode != "RGB":
        img = img.convert("RGB")

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    # `width`/`height` are the frame; `screen_w`/`screen_h` are the desktop it
    # was taken from. A click arrives normalised, so only the second pair is
    # ever used to place it — but the first is what the client lays out with.
    meta = {"width": img.size[0], "height": img.size[1],
            "screen_w": full_w, "screen_h": full_h, "ts": time.time(),
            "display": (d or {}).get("id")}
    return buf.getvalue(), meta


async def grab(max_w: int = MAX_W, quality: int = QUALITY,
               display: str | None = None) -> tuple[bytes, dict]:
    """One frame, as JPEG bytes plus what it is a picture of.

    Two clients asking at once get the same frame rather than two captures:
    the screen does not change between them, and grabbing is the part that
    costs something. What they asked for is part of the key — two phones on two
    monitors would otherwise be handed each other's screen.
    """
    global _last_grab
    key = (str(display or ""), int(max_w), int(quality))
    async with _grab_lock:
        now = time.time()
        if _last_grab and _last_grab[1] == key and now - _last_grab[0] < MIN_INTERVAL_S:
            _, _, data, meta = _last_grab
            return data, meta
        data, meta = await asyncio.to_thread(_grab_sync, max_w, quality, display)
        _last_grab = (now, key, data, meta)
        return data, meta


async def grab_b64(max_w: int = MAX_W, quality: int = QUALITY,
                   display: str | None = None) -> dict:
    """A frame shaped for the websocket, where bytes cannot travel as bytes."""
    data, meta = await grab(max_w, quality, display)
    return {**meta, "jpeg_b64": base64.b64encode(data).decode("ascii"), "bytes": len(data)}



# ── key tables ───────────────────────────────────────────────────────────────
# Both platforms' tables live up here rather than inside their own branch so a
# test on one machine can read the other's. The names are shared, so a client
# never has to know which machine it is driving: a letter, a digit or a
# punctuation character is its own name, and ' ' is the space bar — which is
# what a browser reports for it and what a shortcut like ⌃Space arrives as.

_LETTERS = "abcdefghijklmnopqrstuvwxyz"
_DIGITS = "0123456789"
#: Punctuation on a US layout, by the character on the unshifted key.
PUNCTUATION = "-=[]\\;',./`"

# Windows virtual-key codes. Letters and digits are their own ASCII capitals;
# punctuation is the VK_OEM_* set.
VK_WIN: dict[str, int] = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "space": 0x20, " ": 0x20,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "option": 0x12, "shift": 0x10,
    # Command has no key on Windows; the Windows key is the one in its place,
    # which is also what the Mac table makes of "win".
    "win": 0x5B, "cmd": 0x5B, "command": 0x5B, "meta": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    **{ch: ord(ch.upper()) for ch in _LETTERS},
    **{ch: ord(ch) for ch in _DIGITS},
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}

# macOS virtual keycodes (kVK_ANSI_*), which follow the physical layout of the
# first Apple keyboards and not the alphabet — hence the table.
VK_MAC: dict[str, int] = {
    "enter": 0x24, "return": 0x24, "tab": 0x30, "escape": 0x35, "esc": 0x35,
    "backspace": 0x33, "delete": 0x75, "space": 0x31, " ": 0x31,
    "up": 0x7E, "down": 0x7D, "left": 0x7B, "right": 0x7C,
    "home": 0x73, "end": 0x77, "pageup": 0x74, "pagedown": 0x79,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61,
    "f7": 0x62, "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06,
    "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E,
    "r": 0x0F, "y": 0x10, "t": 0x11, "o": 0x1F, "u": 0x20, "i": 0x22, "p": 0x23,
    "l": 0x25, "j": 0x26, "k": 0x28, "n": 0x2D, "m": 0x2E,
    "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "9": 0x19,
    "7": 0x1A, "8": 0x1C, "0": 0x1D,
    "=": 0x18, "-": 0x1B, "]": 0x1E, "[": 0x21, "'": 0x27, ";": 0x29, "\\": 0x2A,
    ",": 0x2B, "/": 0x2C, ".": 0x2F, "`": 0x32,
}

#: Spelled-out names for the punctuation keys, for a client that would rather
#: not put a backslash in JSON.
_PUNCT_NAMES = {"minus": "-", "equal": "=", "bracketleft": "[", "bracketright": "]",
                "backslash": "\\", "semicolon": ";", "quote": "'", "comma": ",",
                "period": ".", "slash": "/", "backquote": "`", "grave": "`"}


def key_name(raw: object) -> str:
    """A key as a client sent it, in the tables' own vocabulary.

    Lower case, except that a lone space stays a space — `str.strip` would
    turn the space bar into nothing at all, which is the bug that made ⌃Space
    an "unknown key".
    """
    name = str(raw if raw is not None else "")
    if name != " ":
        name = name.strip().lower()
    return _PUNCT_NAMES.get(name, name)


# ── input ────────────────────────────────────────────────────────────────────
# Windows and macOS. The rest of the file works anywhere Pillow can grab a
# screen, so looking is cross-platform even where touching is not — which is
# the right way round: a read-only view is the half people actually need.
#
# Both platforms are reached through ctypes rather than a package, for the
# reason at the top of the file: this daemon has to work on a machine where
# nobody can install anything. Windows is SendInput, macOS is Quartz, and
# neither needs a wheel of someone else's abstraction over forty lines.

def available() -> dict:
    """What this machine can actually do, so a client can say so up front.

    Looking and touching are asked separately because on most machines the
    answers differ, and a client that knows which half it has can say
    "view only" rather than letting somebody tap at a picture.
    """
    can_see, why = True, None
    try:
        from PIL import ImageGrab       # noqa: F401
    except Exception:
        can_see, why = False, "Pillow is not installed"

    can_touch, refusal = _control_state()
    return {
        "view": can_see,
        "control": can_touch,
        "os": platform.system(),
        "displays": displays() if can_see else [],
        # Whichever half is missing is the half worth explaining, and capture
        # comes first: a screen nobody can see cannot be driven either.
        "reason": why or refusal,
    }


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    # SendInput's structures. Written out rather than pulled from a package
    # because a package for this is three hundred lines of someone else's
    # abstraction over the forty below.
    INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
    MOUSEEVENTF = {
        "move": 0x0001, "absolute": 0x8000, "virtualdesk": 0x4000,
        "ldown": 0x0002, "lup": 0x0004,
        "rdown": 0x0008, "rup": 0x0010,
        "mdown": 0x0020, "mup": 0x0040,
        "wheel": 0x0800, "hwheel": 0x1000,
    }
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    # SM_*VIRTUALSCREEN: where the desktop made of every monitor begins and how
    # big it is. Absolute mouse coordinates are measured across it.
    _SM = {"vx": 76, "vy": 77, "vw": 78, "vh": 79}
    _MONITORINFOF_PRIMARY = 1

    class _MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", ctypes.c_wchar * 32)]

    _MONITORENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)
    _user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

    def _virtual_rect() -> tuple[int, int, int, int]:
        g = _user32.GetSystemMetrics
        return g(_SM["vx"]), g(_SM["vy"]), g(_SM["vw"]), g(_SM["vh"])

    def _displays_raw() -> list[dict]:
        """Every monitor Windows will admit to, primary first.

        Read on every call rather than cached: a laptop that has just been
        docked has a screen it did not have a second ago, and the list is two
        system calls.
        """
        found: list[dict] = []

        def each(hmon, hdc, rect, data):
            info = _MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if _user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                found.append({
                    "x": r.left, "y": r.top,
                    "w": r.right - r.left, "h": r.bottom - r.top,
                    "primary": bool(info.dwFlags & _MONITORINFOF_PRIMARY),
                    "device": info.szDevice,
                })
            return 1

        _user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(each), None)
        found.sort(key=lambda d: (not d["primary"], d["x"], d["y"]))
        for i, d in enumerate(found):
            d["id"] = str(i)
            d["index"] = i + 1
            d["label"] = (f"Display {i + 1}" + (" (main)" if d["primary"] else "")
                          + f" · {d['w']}×{d['h']}")
        return found

    def _send(*events: _INPUT) -> None:
        n = len(events)
        arr = (_INPUT * n)(*events)
        sent = _user32.SendInput(n, arr, ctypes.sizeof(_INPUT))
        if sent != n:
            raise ScreenError(f"SendInput was refused (error {ctypes.get_last_error()})")

    def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> _INPUT:
        return _INPUT(type=INPUT_MOUSE,
                      u=_INPUTUNION(mi=_MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, None)))

    def _key(vk: int, up: bool = False) -> _INPUT:
        return _INPUT(type=INPUT_KEYBOARD,
                      u=_INPUTUNION(ki=_KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, None)))

    def _char(ch: str, up: bool = False) -> _INPUT:
        flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
        return _INPUT(type=INPUT_KEYBOARD,
                      u=_INPUTUNION(ki=_KEYBDINPUT(0, ord(ch), flags, 0, None)))

    def _move_to(nx: float, ny: float, d: dict | None = None) -> _INPUT:
        # Absolute coordinates are 0..65535 across the primary monitor, and
        # across the whole virtual desktop only with VIRTUALDESK set. With one
        # screen the first is the same thing and cheaper to be sure of; with
        # two, the click has to be placed on the desktop by hand or every
        # second monitor lands back on the first.
        if d is None:
            x = max(0, min(65535, round(nx * 65535)))
            y = max(0, min(65535, round(ny * 65535)))
            return _mouse(MOUSEEVENTF["move"] | MOUSEEVENTF["absolute"], x, y)
        vx, vy, vw, vh = _virtual_rect()
        px = d["x"] + max(0.0, min(1.0, nx)) * max(0, d["w"] - 1)
        py = d["y"] + max(0.0, min(1.0, ny)) * max(0, d["h"] - 1)
        x = max(0, min(65535, round((px - vx) * 65535 / max(1, vw - 1))))
        y = max(0, min(65535, round((py - vy) * 65535 / max(1, vh - 1))))
        return _mouse(MOUSEEVENTF["move"] | MOUSEEVENTF["absolute"] | MOUSEEVENTF["virtualdesk"], x, y)

    # The keys worth naming (the table is at the top of the input section).
    # Anything not there is sent as text, which is what a phone keyboard
    # produces anyway.
    VK = VK_WIN

    BUTTONS = {"left": ("ldown", "lup"), "right": ("rdown", "rup"), "middle": ("mdown", "mup")}

    def _do(action: dict, d: dict | None = None) -> None:
        kind = action.get("kind")

        if kind == "move":
            _send(_move_to(float(action["x"]), float(action["y"]), d))

        elif kind in ("down", "up", "click", "double"):
            down, up = BUTTONS.get(action.get("button", "left"), BUTTONS["left"])
            events = [_move_to(float(action["x"]), float(action["y"]), d)] if "x" in action else []
            if kind == "down":
                events.append(_mouse(MOUSEEVENTF[down]))
            elif kind == "up":
                events.append(_mouse(MOUSEEVENTF[up]))
            else:
                events += [_mouse(MOUSEEVENTF[down]), _mouse(MOUSEEVENTF[up])]
                if kind == "double":
                    events += [_mouse(MOUSEEVENTF[down]), _mouse(MOUSEEVENTF[up])]
            _send(*events)

        elif kind == "scroll":
            events = [_move_to(float(action["x"]), float(action["y"]), d)] if "x" in action else []
            dy = int(action.get("dy") or 0)
            dx = int(action.get("dx") or 0)
            if dy:
                events.append(_mouse(MOUSEEVENTF["wheel"], data=dy))
            if dx:
                events.append(_mouse(MOUSEEVENTF["hwheel"], data=dx))
            if events:
                _send(*events)

        elif kind == "key":
            name = key_name(action.get("key"))
            vk = VK.get(name)
            if vk is None:
                raise ScreenError(f"unknown key: {name!r}")
            mods = [VK[key_name(m)] for m in (action.get("mods") or []) if key_name(m) in VK]
            events = [_key(m) for m in mods] + [_key(vk), _key(vk, up=True)]
            events += [_key(m, up=True) for m in reversed(mods)]
            _send(*events)

        elif kind == "text":
            text = str(action.get("text", ""))[:4096]
            if not text:
                return
            # One SendInput per character pair: a single call with a few
            # thousand events is refused, and the failure is silent.
            for ch in text:
                _send(_char(ch), _char(ch, up=True))

        else:
            raise ScreenError(f"unknown action: {kind}")


    def _control_state() -> tuple[bool, str | None]:
        return True, None


elif sys.platform == "darwin":
    import ctypes

    # Quartz, through the umbrella framework that exports it. Loading this
    # costs nothing on a Mac and the symbols below are the whole of what a
    # pointer and a keyboard need.
    try:
        _AS = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        _CF = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    except OSError as _exc:                                      # pragma: no cover
        _AS = _CF = None
        log.warning("Quartz could not be loaded, so this Mac is view-only: %s", _exc)

    class _CGPoint(ctypes.Structure):
        _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

    class _CGSize(ctypes.Structure):
        _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]

    class _CGRect(ctypes.Structure):
        _fields_ = [("origin", _CGPoint), ("size", _CGSize)]

    if _AS is not None:
        _AS.CGMainDisplayID.restype = ctypes.c_uint32
        _AS.CGDisplayBounds.restype = _CGRect
        _AS.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        _AS.CGGetActiveDisplayList.restype = ctypes.c_int32
        _AS.CGGetActiveDisplayList.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
        _AS.CGEventCreate.restype = ctypes.c_void_p
        _AS.CGEventCreate.argtypes = [ctypes.c_void_p]
        _AS.CGEventGetLocation.restype = _CGPoint
        _AS.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        _AS.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        _AS.CGEventCreateMouseEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, _CGPoint, ctypes.c_uint32]
        _AS.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        _AS.CGEventCreateKeyboardEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
        _AS.CGEventKeyboardSetUnicodeString.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_uint16)]
        _AS.CGEventSetType.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        _AS.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        _AS.CGEventSetIntegerValueField.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
        _AS.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        _AS.AXIsProcessTrusted.restype = ctypes.c_bool
        _CF.CFRelease.argtypes = [ctypes.c_void_p]

    # The constants, named rather than pasted at the call sites.
    _TAP_HID = 0                        # kCGHIDEventTap: in front of everything
    _EV = {"move": 5, "scroll": 22, "keydown": 10, "keyup": 11}
    # Per button: the down, up and dragged event a Mac expects. A drag that
    # posts MouseMoved instead of LeftMouseDragged does nothing at all in most
    # apps, which is why the pressed set below exists.
    _BTN = {"left": (0, 1, 2, 6), "right": (1, 3, 4, 7), "middle": (2, 25, 26, 27)}
    _F_CLICK_STATE = 1                  # kCGMouseEventClickState
    _F_SCROLL_AXIS1 = 11                # vertical, in lines
    _F_SCROLL_AXIS2 = 12                # horizontal, in lines
    _F_SCROLL_CONTINUOUS = 88           # 0 = wheel notches, not a trackpad

    # Modifier masks. `ctrl` stays Control and does not quietly become Command:
    # ^C in a terminal is the reason somebody reaches for their phone in the
    # first place, and a copy they did not ask for is no substitute.
    FLAGS = {
        "shift": 0x00020000,
        "ctrl": 0x00040000, "control": 0x00040000,
        "alt": 0x00080000, "option": 0x00080000,
        "cmd": 0x00100000, "command": 0x00100000, "win": 0x00100000,
    }

    # Virtual keycodes (kVK_*), from the table at the top of the input section.
    VK = VK_MAC

    # Which buttons a client is currently holding down, so a move in between
    # becomes a drag. One screen, one pointer, so one set for the process.
    _pressed: set[str] = set()

    def _displays_raw() -> list[dict]:
        """Every attached screen, in the order Quartz hands them over.

        That order is also `screencapture -D`'s, which is what makes the
        picture and the pointer agree about which screen is the second one.
        Sizes are points, not pixels — the same units the pointer is placed in.
        """
        if _AS is None:                                           # pragma: no cover
            return []
        ids = (ctypes.c_uint32 * 8)()
        count = ctypes.c_uint32(0)
        if _AS.CGGetActiveDisplayList(8, ids, ctypes.byref(count)) != 0:
            return []
        main = _AS.CGMainDisplayID()
        found: list[dict] = []
        for i in range(count.value):
            b = _AS.CGDisplayBounds(ids[i])
            found.append({
                "cgid": int(ids[i]), "index": i + 1,
                "x": int(b.origin.x), "y": int(b.origin.y),
                "w": int(b.size.width), "h": int(b.size.height),
                "primary": int(ids[i]) == int(main),
            })
        found.sort(key=lambda d: (not d["primary"], d["x"], d["y"]))
        for i, d in enumerate(found):
            d["id"] = str(i)
            d["label"] = (f"Display {i + 1}" + (" (main)" if d["primary"] else "")
                          + f" · {d['w']}×{d['h']}")
        return found

    def _control_state() -> tuple[bool, str | None]:
        """macOS asks twice: once to see the screen, once to touch it.

        Accessibility is checked on every call rather than cached, because the
        answer changes the moment somebody ticks the box in System Settings and
        nobody should have to restart a daemon to be believed.
        """
        if _AS is None:                                           # pragma: no cover
            return False, "Quartz could not be loaded on this Mac"
        if not _AS.AXIsProcessTrusted():
            return False, ("macOS has not granted this app Accessibility permission, "
                           "so clicks would go nowhere — System Settings › Privacy & "
                           "Security › Accessibility")
        return True, None

    def _post(ev: int | None) -> None:
        """Send one event and let go of it."""
        if not ev:
            raise ScreenError("the event could not be created")
        try:
            _AS.CGEventPost(_TAP_HID, ev)
        finally:
            _CF.CFRelease(ev)

    def _point(nx: float, ny: float, d: dict | None = None) -> _CGPoint:
        """Normalised 0..1 onto a display, in points.

        Read fresh every time instead of cached: the bounds change when the
        resolution does, and this is one C call. Points, not pixels — Quartz
        places a pointer in the global display space, so a Retina screen
        captured at 2880 wide is still driven at 1440, and no client has to
        know which of those numbers is real.
        """
        b = _AS.CGDisplayBounds(d["cgid"] if d else _AS.CGMainDisplayID())
        x = b.origin.x + max(0.0, min(1.0, nx)) * max(0.0, b.size.width - 1)
        y = b.origin.y + max(0.0, min(1.0, ny)) * max(0.0, b.size.height - 1)
        return _CGPoint(x, y)

    def _cursor() -> _CGPoint:
        """Where the pointer is now — for an action that arrived without one."""
        ev = _AS.CGEventCreate(None)
        try:
            return _AS.CGEventGetLocation(ev)
        finally:
            if ev:
                _CF.CFRelease(ev)

    def _at(action: dict, d: dict | None = None) -> _CGPoint:
        if "x" in action and "y" in action:
            return _point(float(action["x"]), float(action["y"]), d)
        return _cursor()

    def _mouse(etype: int, at: _CGPoint, button: int, clicks: int = 0) -> int | None:
        ev = _AS.CGEventCreateMouseEvent(None, etype, at, button)
        if ev and clicks:
            # Without this a Mac sees two separate clicks where a double-click
            # was meant, and nothing opens.
            _AS.CGEventSetIntegerValueField(ev, _F_CLICK_STATE, clicks)
        return ev

    def _clicks(action: dict) -> int:
        """Which click of a run this is. A browser counts them (`detail`) and
        sends the second press of a double-click as clicks=2; posted as a
        first click every time, a Mac would never see a double-click at all."""
        try:
            return max(1, min(3, int(action.get("clicks") or 1)))
        except (TypeError, ValueError):
            return 1

    def _type_text(text: str) -> None:
        """Type a string as text rather than as keys.

        One event per character: a single event carrying a long string is
        dropped by some apps without saying so, and what arrives here is a
        phone keyboard — a word at a time at the very most.
        """
        for ch in text:
            units = ch.encode("utf-16-le")
            buf = (ctypes.c_uint16 * (len(units) // 2)).from_buffer_copy(units)
            for down in (True, False):
                ev = _AS.CGEventCreateKeyboardEvent(None, 0, down)
                if not ev:
                    raise ScreenError("the keyboard event could not be created")
                _AS.CGEventKeyboardSetUnicodeString(ev, len(buf), buf)
                _post(ev)

    def _do(action: dict, d: dict | None = None) -> None:
        if _AS is None:                                           # pragma: no cover
            raise ScreenError("Quartz could not be loaded on this Mac")
        kind = action.get("kind")
        name = str(action.get("button", "left"))
        button, down_ev, up_ev, drag_ev = _BTN.get(name, _BTN["left"])

        if kind == "move":
            # A move while a button is held is a drag, and has to be posted as
            # one. Whichever button went down first wins; there is one pointer.
            held = next((b for b in ("left", "right", "middle") if b in _pressed), None)
            if held:
                b, _, _, drag = _BTN[held]
                _post(_mouse(drag, _at(action, d), b))
            else:
                _post(_mouse(_EV["move"], _at(action, d), 0))

        elif kind == "down":
            _pressed.add(name)
            _post(_mouse(down_ev, _at(action, d), button, clicks=_clicks(action)))

        elif kind == "up":
            _pressed.discard(name)
            _post(_mouse(up_ev, _at(action, d), button, clicks=_clicks(action)))

        elif kind in ("click", "double"):
            at = _at(action, d)
            _post(_mouse(down_ev, at, button, clicks=1))
            _post(_mouse(up_ev, at, button, clicks=1))
            if kind == "double":
                _post(_mouse(down_ev, at, button, clicks=2))
                _post(_mouse(up_ev, at, button, clicks=2))

        elif kind == "scroll":
            # Deltas arrive in Windows wheel notches, 120 to the notch, because
            # that is what a wheel produces and the client banks them into whole
            # ones. A Mac counts in lines, and three is what one notch scrolls
            # everywhere else.
            lines_y = round(int(action.get("dy") or 0) / 120) * 3
            lines_x = round(int(action.get("dx") or 0) / 120) * 3
            if not (lines_y or lines_x):
                return
            if "x" in action:
                _post(_mouse(_EV["move"], _at(action, d), 0))
            ev = _AS.CGEventCreate(None)
            if not ev:
                raise ScreenError("the scroll event could not be created")
            # Built by hand rather than with CGEventCreateScrollWheelEvent,
            # which is variadic — and a variadic call through ctypes is a
            # different thing on Apple silicon than it is anywhere else.
            _AS.CGEventSetType(ev, _EV["scroll"])
            _AS.CGEventSetIntegerValueField(ev, _F_SCROLL_CONTINUOUS, 0)
            _AS.CGEventSetIntegerValueField(ev, _F_SCROLL_AXIS1, lines_y)
            # Axis 2 counts the other way round from a Windows wheel: positive
            # there scrolls the view right, positive here scrolls it left.
            _AS.CGEventSetIntegerValueField(ev, _F_SCROLL_AXIS2, -lines_x)
            _post(ev)

        elif kind == "key":
            key = key_name(action.get("key"))
            code = VK.get(key)
            if code is None:
                raise ScreenError(f"unknown key: {key!r}")
            flags = 0
            for mod in (action.get("mods") or []):
                flags |= FLAGS.get(str(mod).lower(), 0)
            for pressed in (True, False):
                ev = _AS.CGEventCreateKeyboardEvent(None, code, pressed)
                if not ev:
                    raise ScreenError("the keyboard event could not be created")
                if flags:
                    # Set on the event rather than posted as separate modifier
                    # presses: the app reads the flags off the keystroke, and
                    # a modifier left hanging by a dropped event is worse than
                    # a keystroke that never lands.
                    _AS.CGEventSetFlags(ev, flags)
                _post(ev)

        elif kind == "text":
            _type_text(str(action.get("text", ""))[:4096])

        else:
            raise ScreenError(f"unknown action: {kind}")

else:                                                            # pragma: no cover
    def _displays_raw() -> list[dict]:
        return []

    def _control_state() -> tuple[bool, str | None]:
        return False, "clicking is only implemented on Windows and macOS so far"

    def _do(action: dict, d: dict | None = None) -> None:
        raise ScreenError("clicking is only implemented on Windows and macOS so far")


def control_state() -> tuple[bool, str | None]:
    """Whether this machine will take a click right now, and why not."""
    return _control_state()


INPUT_HOLD_S = 15.0
_input_lock = asyncio.Lock()
_held_inputs: dict[str, tuple[object, dict, dict | None, float]] = {}
_input_timer: asyncio.TimerHandle | None = None
_releases: set[asyncio.Task] = set()


def release_soon(owner=None, *, expired: bool = False) -> None:
    if not any(owner is None or value[0] == owner for value in _held_inputs.values()):
        return
    task = asyncio.create_task(release_inputs(owner, expired=expired))
    _releases.add(task)
    task.add_done_callback(_releases.discard)


async def close_inputs() -> None:
    await asyncio.gather(*_releases, return_exceptions=True)
    await release_inputs()


def _arm_release() -> None:
    global _input_timer
    if _input_timer:
        _input_timer.cancel()
        _input_timer = None
    if _held_inputs:
        delay = max(0, min(v[3] for v in _held_inputs.values()) - time.monotonic())
        _input_timer = asyncio.get_running_loop().call_later(
            delay, lambda: release_soon(expired=True))


async def _release(owner=None, expired: bool = False) -> None:
    for button, (who, action, display, until) in list(_held_inputs.items()):
        if (owner is not None and who != owner) or (expired and until > time.monotonic()):
            continue
        try:
            await workers.thread(_do, {**action, "kind": "up", "button": button}, display)
        except Exception:
            log.exception("could not release remote screen button %s", button)
        finally:
            _held_inputs.pop(button, None)
            if "_pressed" in globals():
                _pressed.discard(button)
    _arm_release()


async def release_inputs(owner=None, *, expired: bool = False) -> None:
    """Release owned buttons even when remote control has been disabled."""
    async with _input_lock:
        await _release(owner, expired)


async def act(action: dict, display: str | None = None, *, owner=None, allowed=None) -> None:
    """Serialize pointer state and retain its owner until release or expiry."""
    async with _input_lock:
        if allowed is not None and not allowed():
            return
        if any(who != owner for who, *_ in _held_inputs.values()):
            await _release()
        chosen = _pick(display)
        kind = action.get("kind")
        button = action.get("button", "left")
        if button not in ("left", "right", "middle"):
            button = "left"
        if kind == "down":
            # Register before awaiting: cancellation still has a release owner.
            _held_inputs[button] = (owner, {**action, "button": button}, chosen,
                                    time.monotonic() + INPUT_HOLD_S)
        try:
            await workers.thread(_do, action, chosen)
        finally:
            if kind == "up":
                _held_inputs.pop(button, None)
            if kind == "move":
                for key, (who, held, at, _) in list(_held_inputs.items()):
                    if who == owner:
                        _held_inputs[key] = (who, {**held, **action}, chosen,
                                             time.monotonic() + INPUT_HOLD_S)
            _arm_release()


# ── clipboard ────────────────────────────────────────────────────────────────
# Text only, and only so much of it. A password, a code, a paragraph — not a
# file, not a picture, and not a log someone forgot was on the clipboard. The
# switch is the pointer's: the server refuses both calls while control is off.

#: Characters, in either direction. A clipboard bigger than this is something
#: nobody meant to send across.
CLIPBOARD_MAX = 256 * 1024


def _utf8_env() -> dict:
    # pbcopy and pbpaste pick their encoding off the locale, and launchd starts
    # the daemon with none — which turns every letter outside ASCII into a question mark.
    return {**os.environ, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}


def _mac_tool(name: str) -> str:
    path = f"/usr/bin/{name}"
    return path if os.path.exists(path) else name


if sys.platform == "win32":                                      # pragma: no cover
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CF_UNICODETEXT = 13
    _GMEM_MOVEABLE = 0x0002
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _k32.GlobalAlloc.restype = wintypes.HGLOBAL
    _k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalLock.restype = ctypes.c_void_p
    _k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalFree.argtypes = [wintypes.HGLOBAL]

    def _open_clipboard() -> None:
        # Whoever copied last may still be holding it for a moment; asking a
        # few times is what every Windows clipboard tool ends up doing.
        for _ in range(20):
            if _user32.OpenClipboard(None):
                return
            time.sleep(0.02)
        raise ScreenError(f"the clipboard is busy (error {ctypes.get_last_error()})")

    def _clip_get_sync() -> str:
        _open_clipboard()
        try:
            h = _user32.GetClipboardData(_CF_UNICODETEXT)
            if not h:
                return ""
            p = _k32.GlobalLock(h)
            if not p:
                return ""
            try:
                return ctypes.wstring_at(p)
            finally:
                _k32.GlobalUnlock(h)
        finally:
            _user32.CloseClipboard()

    def _clip_set_sync(text: str) -> None:
        # A browser sends "\n"; Notepad and every edit box want "\r\n".
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        data = text.encode("utf-16-le") + b"\0\0"
        h = _k32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        if not h:
            raise ScreenError("no memory for the clipboard")
        p = _k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        _k32.GlobalUnlock(h)
        _open_clipboard()
        try:
            _user32.EmptyClipboard()
            if not _user32.SetClipboardData(_CF_UNICODETEXT, h):
                _k32.GlobalFree(h)
                raise ScreenError(f"the clipboard refused the text (error {ctypes.get_last_error()})")
        finally:
            _user32.CloseClipboard()

elif sys.platform == "darwin":
    def _clip_get_sync() -> str:
        try:
            out = subprocess.run([_mac_tool("pbpaste"), "-Prefer", "txt"], capture_output=True,
                                 env=_utf8_env(), timeout=5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ScreenError(f"the clipboard could not be read: {exc}") from exc
        if out.returncode != 0:
            raise ScreenError(f"pbpaste failed (exit {out.returncode})")
        return out.stdout.decode("utf-8", "replace")

    def _clip_set_sync(text: str) -> None:
        try:
            out = subprocess.run([_mac_tool("pbcopy")], input=text.encode("utf-8"),
                                 capture_output=True, env=_utf8_env(), timeout=5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ScreenError(f"the clipboard could not be written: {exc}") from exc
        if out.returncode != 0:
            raise ScreenError(f"pbcopy failed (exit {out.returncode})")

else:                                                            # pragma: no cover
    def _clip_get_sync() -> str:
        raise ScreenError("the clipboard is only implemented on Windows and macOS so far")

    def _clip_set_sync(text: str) -> None:
        raise ScreenError("the clipboard is only implemented on Windows and macOS so far")


async def clipboard_get() -> dict:
    """The machine's clipboard, as text. Cut at CLIPBOARD_MAX, and says so."""
    text = await asyncio.to_thread(_clip_get_sync)
    truncated = len(text) > CLIPBOARD_MAX
    return {"text": text[:CLIPBOARD_MAX], "truncated": truncated}


async def clipboard_set(text: str) -> dict:
    """Put text on the machine's clipboard. Too much is refused, not cut: half
    a pasted password is worse than an error."""
    if not isinstance(text, str):
        raise ScreenError("the clipboard takes text only")
    if len(text) > CLIPBOARD_MAX:
        raise ScreenError(f"that is more than {CLIPBOARD_MAX} characters, too much for the clipboard")
    await asyncio.to_thread(_clip_set_sync, text)
    return {"chars": len(text)}
