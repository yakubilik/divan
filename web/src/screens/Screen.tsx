import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MEDIA, T } from '../lib/theme';
import { Icon, P, Spinner } from '../ui/kit';
import { Button, Cell, EmptyState, Pill, SectionHeader } from '../ui/divan';
import { useFleet } from '../lib/fleet';
import { screenUrl } from '../lib/actions';
import { refusedFor, refusalText } from '../lib/refusal';
import { copyText } from '../lib/clipboard';
import { locale as uiLocale, t as tl } from '../lib/i18n';
import {
  CLIPBOARD_MAX, clipboardChord, clipboardMods, controlBlocker, localIsMac, shortcutKey,
  type ScreenCaps,
} from '../lib/screen';

/* The computer's own screen, in the panel.
 *
 * The same two daemon calls the phone makes — a JPEG over HTTP and
 * `screen.input` with coordinates between 0 and 1 — and the browser turns out
 * to be the easier client of the two. There are real mouse and keyboard events
 * here, so nothing has to be guessed from a finger, and `getBoundingClientRect`
 * already accounts for the zoom transform: a click is where the browser says it
 * is, whatever CSS did to the picture on the way.
 *
 * The clipboard rides along as text. A paste here puts this computer's text
 * on the other one's clipboard and then presses its own paste shortcut; a copy
 * presses its copy shortcut and brings the result back. Both sit behind the
 * same switch as the pointer, on the daemon's side. */

type Caps = ScreenCaps;

/** The keys worth naming, in the daemon's own vocabulary. Anything else
 *  printable is sent as text, which is what a keyboard produces anyway. */
const KEYS: Record<string, string> = {
  Enter: 'enter', Tab: 'tab', Escape: 'escape', Backspace: 'backspace', Delete: 'delete',
  ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
  Home: 'home', End: 'end', PageUp: 'pageup', PageDown: 'pagedown',
  F1: 'f1', F2: 'f2', F3: 'f3', F4: 'f4', F5: 'f5', F6: 'f6',
  F7: 'f7', F8: 'f8', F9: 'f9', F10: 'f10', F11: 'f11', F12: 'f12',
};

const MAX_ZOOM = 5;
/** Frame watchdog intervals: an in-flight download is given time to finish over
 *  a slow link before it is replaced at a smaller width; an idle gap restarts sooner. */
export const screenTiming = { stallMs: 30_000, idleMs: 4_000, checkMs: 2_000 };

/** Keep pan offsets inside the scaled picture so no empty margin enters the stage
 *  once the picture is larger than its box. */
export function clampPan(
  pan: { x: number; y: number },
  zoom: number,
  fit: { w: number; h: number },
  box: { w: number; h: number },
): { x: number; y: number } {
  if (zoom <= 1.001 || !fit.w || !fit.h || !box.w || !box.h) return { x: 0, y: 0 };
  const maxX = Math.max(0, (fit.w * zoom - box.w) / 2);
  const maxY = Math.max(0, (fit.h * zoom - box.h) / 2);
  return {
    x: Math.max(-maxX, Math.min(maxX, pan.x)),
    y: Math.max(-maxY, Math.min(maxY, pan.y)),
  };
}
/** A pointer that reported every pixel would send a hundred messages a second
 *  to move an arrow the computer redraws seven times a second. */
const MOVE_MS = 45;
/** How long a copy shortcut is given to land on the other clipboard before it
 *  is read back. Most apps take a frame; a terminal can take a few. */
const COPY_SETTLE_MS = 150;
/** A paste shortcut whose paste event never arrives (the browser had nothing
 *  it would hand over) still pastes whatever the other computer already holds. */
const PASTE_FALLBACK_MS = 400;

export function Screen() {
  const { hosts, order, focus, setFocus, call } = useFleet();
  const key = focus && hosts[focus] ? focus : order[0] ?? null;
  const slot = key ? hosts[key] : undefined;

  const [caps, setCaps] = useState<Caps | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [aspect, setAspect] = useState(16 / 9);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [busy, setBusy] = useState(false);
  const [slots, setSlots] = useState<[string | null, string | null]>([null, null]);
  const [front, setFront] = useState(0);
  const [live, setLive] = useState(false);
  const [fs, setFs] = useState(false);
  // Which screen of that computer. Empty is "whichever it calls primary",
  // which is every single-monitor machine and the first answer on the rest.
  const [display, setDisplay] = useState('');
  // Read by the frame loop and by every click, both of which run from handlers
  // older than the render that changed it.
  const displayRef = useRef('');
  displayRef.current = display;

  const rootRef = useRef<HTMLDivElement | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const picRef = useRef<HTMLDivElement | null>(null);
  const frontRef = useRef(0);
  // Read inside timers and load handlers, where a stale `live` would keep
  // asking for frames after the picture was turned off.
  const liveRef = useRef(false);
  const tick = useRef(0);
  const alive = useRef(true);
  const lastAt = useRef(0);
  const lastMove = useRef(0);
  const held = useRef<string | null>(null);
  const pasteArmed = useRef<number | null>(null);
  const capsRef = useRef<Caps | null>(null);
  capsRef.current = caps;
  const askingKeyRef = useRef<string | null>(null);
  const inFlightRef = useRef(false);
  const maxWidthRef = useRef(3840);
  const lastWidthRef = useRef(3840);
  const wheelBank = useRef({ x: 0, y: 0 });
  const zoomRef = useRef(1);
  zoomRef.current = zoom;
  const panRef = useRef({ x: 0, y: 0 });
  panRef.current = pan;
  const panDrag = useRef<{ x: number; y: number; px: number; py: number } | null>(null);
  // A line under the picture for what just happened that is not an error: a
  // copy that came back, a click that was not sent and why.
  const [note, setNote] = useState<string | null>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  // What W15's status line says about the picture: the size the computer is
  // actually sending, and how long the last frame took to arrive. Both are
  // measured here rather than reported by the daemon, which is the only way
  // either of them can be true of this link.
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [lag, setLag] = useState<number | null>(null);
  const askedAt = useRef(0);

  const machineName = slot?.info?.name?.replace('.local', '') || slot?.cfg.name || '';
  const base = slot ? `http://${slot.cfg.host}:${slot.cfg.port}` : null;
  const controllable = !!caps?.control && !!caps?.enabled;
  const blocker = controlBlocker(caps);
  const remoteMods = clipboardMods(caps?.os);
  const mac = useMemo(() => localIsMac(), []);

  // Every host.status carries the screen's state, so a switch flipped from the
  // phone — or an Accessibility grant that has just gone — reaches this view
  // without anyone reopening it. Asked once and never again, a stale `enabled`
  // is a picture that silently ignores every click.
  const pushed = (slot?.info as { screen?: Partial<Caps> } | null | undefined)?.screen;
  useEffect(() => {
    if (!pushed) return;
    setCaps((c) => {
      const next = c ? { ...c, ...pushed } : c;
      capsRef.current = next;
      return next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pushed?.enabled, pushed?.control, pushed?.reason, pushed?.view]);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; liveRef.current = false; };
  }, []);

  // ── frames ────────────────────────────────────────────────────────────
  const resetZoom = useCallback(() => {
    zoomRef.current = 1;
    panRef.current = { x: 0, y: 0 };
    setZoom(1);
    setPan({ x: 0, y: 0 });
  }, []);

  const nextFrame = useCallback(() => {
    if (!alive.current || !liveRef.current || !base || !slot) return;
    tick.current += 1;
    // What the element is actually drawn at, in device pixels, and more again
    // when zoomed in. Anything less and a 3440-wide desktop arrives as mush.
    const wide = Math.round((box.w || 1280) * (window.devicePixelRatio || 1) * Math.min(zoom, 2));
    const w = Math.max(640, Math.min(maxWidthRef.current, 3840, wide));
    const uri = screenUrl(slot.cfg, w, displayRef.current, tick.current);
    if (!uri) {
      // The computer has refused this token; asking for frames would only be
      // refused again (lib/refusal.ts).
      liveRef.current = false;
      inFlightRef.current = false;
      setLive(false);
      setError(refusalText(refusedFor(slot.cfg.token)).long);
      return;
    }
    lastWidthRef.current = w;
    inFlightRef.current = true;
    askedAt.current = Date.now();
    const backSlot = frontRef.current === 0 ? 1 : 0;
    setSlots((s) => (backSlot === 1 ? [s[0], uri] : [uri, s[1]]));
  }, [base, slot, box.w, zoom]);

  // Each frame asks for the next once it has arrived, so a slow link runs at
  // fewer frames a second rather than falling further behind with every one.
  const onFrame = useCallback(() => {
    if (!alive.current || !liveRef.current) return;
    inFlightRef.current = false;
    frontRef.current = frontRef.current === 0 ? 1 : 0;
    setFront(frontRef.current);
    setError(null);
    lastAt.current = Date.now();
    if (askedAt.current) setLag(Date.now() - askedAt.current);
    window.setTimeout(() => nextFrame(), 60);
  }, [nextFrame]);

  /* Opening this view asks the computer what it can do and stops there.
   * The picture is a JPEG several times a second for as long as it runs, and a
   * panel left on this tab overnight would spend the night taking screenshots
   * of an empty desk — so it starts when someone asks for it and stops when
   * they are done, rather than following whichever tab happens to be open. */
  const start = useCallback(() => {
    if (liveRef.current) return;
    liveRef.current = true;
    inFlightRef.current = false;
    maxWidthRef.current = 3840;
    setLive(true);
    setError(null);
    lastAt.current = Date.now();
    nextFrame();
  }, [nextFrame]);

  const stop = useCallback(() => {
    liveRef.current = false;
    inFlightRef.current = false;
    wheelBank.current = { x: 0, y: 0 };
    panDrag.current = null;
    setLive(false);
    setSlots([null, null]);
    frontRef.current = 0;
    setFront(0);
  }, []);

  useEffect(() => {
    if (!key) return;
    let gone = false;
    stop();
    capsRef.current = null;
    setCaps(null); setError(null); setDisplay('');
    maxWidthRef.current = 3840;
    resetZoom();
    askingKeyRef.current = key;
    call<Caps>(key, 'screen.info', {})
      .then((r) => {
        if (!gone) {
          capsRef.current = r;
          setCaps(r);
          setError(null);
        }
      })
      .catch((e: any) => !gone && setError(e?.message ?? tl('screenThisComputerDidNot')))
      .finally(() => { if (askingKeyRef.current === key) askingKeyRef.current = null; });
    return () => {
      gone = true;
      if (askingKeyRef.current === key) askingKeyRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  useEffect(() => {
    if (!key || slot?.status !== 'online' || capsRef.current || askingKeyRef.current === key) return;
    let gone = false;
    askingKeyRef.current = key;
    call<Caps>(key, 'screen.info', {})
      .then((r) => {
        if (!gone) {
          capsRef.current = r;
          setCaps(r);
          setError(null);
        }
      })
      .catch((e: any) => !gone && setError(e?.message ?? tl('screenThisComputerDidNot')))
      .finally(() => { if (askingKeyRef.current === key) askingKeyRef.current = null; });
    return () => {
      gone = true;
      if (askingKeyRef.current === key) askingKeyRef.current = null;
    };
  }, [key, slot?.status, slot?.lastOnline, call]);

  // A request that neither arrives nor errors ends the stream in silence. An
  // active transfer is given `stallMs` before it is replaced at half width.
  useEffect(() => {
    if (!live) return;
    const t = window.setInterval(() => {
      if (!liveRef.current) return;
      const now = Date.now();
      if (inFlightRef.current) {
        if (askedAt.current && now - askedAt.current > screenTiming.stallMs) {
          maxWidthRef.current = Math.max(640, Math.floor(lastWidthRef.current / 2));
          lastAt.current = now;
          nextFrame();
        }
      } else if (lastAt.current && now - lastAt.current > screenTiming.idleMs) {
        lastAt.current = now;
        nextFrame();
      }
    }, screenTiming.checkMs);
    return () => window.clearInterval(t);
  }, [live, nextFrame]);

  /* Full screen is the whole view, header included: the thing you reach for
   * first once the picture fills the wall is the button that gives the mouse
   * back. */
  useEffect(() => {
    const onFs = () => setFs(document.fullscreenElement === rootRef.current);
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);

  const pickDisplay = useCallback((id: string) => {
    displayRef.current = id;
    setDisplay(id);
    setSlots([null, null]);
    frontRef.current = 0;
    setFront(0);
    inFlightRef.current = false;
    maxWidthRef.current = 3840;
    resetZoom();
    // The loop is driven by frames arriving, so throwing the two in flight away
    // breaks the chain: it has to be started again by hand rather than left to
    // the watchdog, which would show a black rectangle for four seconds first.
    if (liveRef.current) { lastAt.current = Date.now(); nextFrame(); }
  }, [nextFrame, resetZoom]);

  const toggleFs = useCallback(() => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void rootRef.current?.requestFullscreen?.();
  }, []);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setBox({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    setBox({ w: el.clientWidth, h: el.clientHeight });
    return () => ro.disconnect();
  }, []);

  // ── input ─────────────────────────────────────────────────────────────
  /** Ask again what the computer allows — after it has refused something,
   *  because the refusal is usually news (control turned off elsewhere, an
   *  Accessibility grant gone). */
  const refreshCaps = useCallback(() => {
    if (!key) return;
    call<Caps>(key, 'screen.info', {}).then((r) => alive.current && setCaps(r)).catch(() => {});
  }, [key, call]);

  const refused = useCallback((e: any, fallback: string) => {
    setError(e?.message ?? fallback);
    if (e?.code === 'control_disabled' || e?.code === 'control_unavailable') refreshCaps();
  }, [refreshCaps]);

  const send = useCallback((...actions: any[]) => {
    if (!key) return;
    call(key, 'screen.input', { actions, display: displayRef.current }).catch(
      (e: any) => refused(e, tl('screenThatDidNotGo')));
  }, [key, call, refused]);

  /** Local text onto the other clipboard, then the other computer's paste. */
  const pasteToRemote = useCallback(async (text: string) => {
    if (!key) return;
    if (text.length > CLIPBOARD_MAX) {
      setError(tl('screenClipboardTooLong', { n: text.length.toLocaleString(uiLocale()), max: CLIPBOARD_MAX.toLocaleString(uiLocale()) }));
      return;
    }
    if (text) {
      try {
        await call(key, 'screen.clipboard.set', { text });
      } catch (e: any) {
        refused(e, tl('screenTheClipboardCouldNot'));
        return;
      }
    }
    send({ kind: 'key', key: 'v', mods: remoteMods });
  }, [key, call, send, refused, remoteMods]);

  /** The other computer's copy, then its clipboard onto this one. */
  const copyFromRemote = useCallback(async () => {
    if (!key) return;
    try {
      await call(key, 'screen.input', {
        actions: [{ kind: 'key', key: 'c', mods: remoteMods }], display: displayRef.current,
      });
      await new Promise((r) => window.setTimeout(r, COPY_SETTLE_MS));
      const r = await call<{ text?: string; truncated?: boolean }>(key, 'screen.clipboard.get', {});
      const text = r?.text ?? '';
      if (!text) { setNote(tl('screenTheClipboardOnIs', { v1: machineName || tl('screenThatComputer') })); return; }
      const ok = await copyText(text);
      setNote(ok
        ? tl('screenCopiedCharactersFrom', { v1: text.length.toLocaleString(uiLocale()), v2: machineName || tl('screenThatComputer'), v3: r.truncated ? tl('screenCutShort') : '' })
        : tl('screenTheTextCameBack'));
    } catch (e: any) {
      refused(e, tl('screenTheCopyDidNot'));
    }
  }, [key, call, refused, remoteMods, machineName]);

  /** A click that cannot be sent is said out loud rather than swallowed. */
  const explain = useCallback(() => {
    if (blocker) setNote(blocker);
  }, [blocker]);

  /** Where a browser event landed on the picture, 0..1. The rect already has
   *  the zoom transform in it, so nothing has to be undone by hand. */
  const norm = useCallback((e: { clientX: number; clientY: number }) => {
    const r = picRef.current?.getBoundingClientRect();
    if (!r || !r.width || !r.height) return null;
    const x = (e.clientX - r.left) / r.width;
    const y = (e.clientY - r.top) / r.height;
    if (x < 0 || x > 1 || y < 0 || y > 1) return null;
    return { x, y };
  }, []);

  const mods = (e: { ctrlKey: boolean; altKey: boolean; shiftKey: boolean; metaKey: boolean }) => {
    const m: string[] = [];
    if (e.ctrlKey) m.push('ctrl');
    if (e.altKey) m.push('alt');
    if (e.shiftKey) m.push('shift');
    if (e.metaKey) m.push('cmd');
    return m;
  };

  const enable = async () => {
    if (!key) return;
    setBusy(true);
    try {
      const r = await call<{ enabled: boolean }>(key, 'screen.enable', { enabled: !caps?.enabled });
      setCaps((c) => (c ? { ...c, enabled: r.enabled } : c));
    } catch (e: any) {
      setError(e?.message ?? tl('screenCouldNotChangeThat'));
    } finally { setBusy(false); }
  };

  // The keyboard is listened for on the window rather than the element, because
  // the keys worth sending — tab, escape, the arrows — are exactly the ones a
  // focused element never sees.
  useEffect(() => {
    if (!controllable || !live) return;
    const typingHere = () => {
      const el = document.activeElement as HTMLElement | null;
      return !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable);
    };
    const outsidePopup = () => {
      const el = document.activeElement as HTMLElement | null;
      return !!el && !!rootRef.current && !rootRef.current.contains(el)
        && el !== document.body && el !== document.documentElement
        && !!el.closest?.('[role="dialog"], [role="menu"]');
    };
    const onKey = (e: KeyboardEvent) => {
      if (typingHere() || outsidePopup()) return;
      const chord = clipboardChord(e, mac);
      if (chord === 'paste') {
        // Not prevented: the browser's paste event is the only way to read
        // this computer's clipboard on a panel served over plain http, and it
        // carries the text. If it never comes, paste what is already there.
        e.stopPropagation();
        if (pasteArmed.current) window.clearTimeout(pasteArmed.current);
        pasteArmed.current = window.setTimeout(() => {
          pasteArmed.current = null;
          send({ kind: 'key', key: 'v', mods: remoteMods });
        }, PASTE_FALLBACK_MS);
        return;
      }
      if (chord === 'copy') { e.preventDefault(); e.stopPropagation(); void copyFromRemote(); return; }
      const named = KEYS[e.key];
      if (named) { e.preventDefault(); e.stopPropagation(); send({ kind: 'key', key: named, mods: mods(e) }); return; }
      if (e.metaKey || e.ctrlKey || e.altKey) {
        // A shortcut: send the key with its modifiers rather than the
        // character the browser would have produced.
        const k = shortcutKey(e);
        if (k) { e.preventDefault(); e.stopPropagation(); send({ kind: 'key', key: k, mods: mods(e) }); }
        return;
      }
      if (e.key.length === 1) { e.preventDefault(); e.stopPropagation(); send({ kind: 'text', text: e.key }); }
    };
    const onPaste = (e: ClipboardEvent) => {
      if (typingHere() || outsidePopup()) return;
      e.preventDefault();
      if (pasteArmed.current) { window.clearTimeout(pasteArmed.current); pasteArmed.current = null; }
      void pasteToRemote(e.clipboardData?.getData('text/plain') ?? '');
    };
    window.addEventListener('keydown', onKey, true);
    document.addEventListener('paste', onPaste);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      document.removeEventListener('paste', onPaste);
      if (pasteArmed.current) { window.clearTimeout(pasteArmed.current); pasteArmed.current = null; }
    };
  }, [controllable, live, send, mac, remoteMods, copyFromRemote, pasteToRemote]);

  // ── layout ────────────────────────────────────────────────────────────
  // `contain`, worked out here rather than left to CSS: a click in the
  // letterbox is not a click on the screen, and the element has to end where
  // the picture does or the arithmetic above is off by the size of the bar.
  const fit = useMemo(() => {
    if (!box.w || !box.h || !aspect) return { w: 0, h: 0 };
    return box.w / box.h > aspect
      ? { w: Math.round(box.h * aspect), h: box.h }
      : { w: box.w, h: Math.round(box.w / aspect) };
  }, [box, aspect]);

  useEffect(() => {
    setPan((p) => {
      const next = clampPan(p, zoomRef.current, fit, box);
      panRef.current = next;
      return next.x === p.x && next.y === p.y ? p : next;
    });
  }, [fit, box]);

  const onMove = (e: React.MouseEvent) => {
    if (panDrag.current) {
      const next = clampPan(
        { x: panDrag.current.px + (e.clientX - panDrag.current.x), y: panDrag.current.py + (e.clientY - panDrag.current.y) },
        zoomRef.current, fit, box,
      );
      panRef.current = next;
      setPan(next);
      return;
    }
    if (!controllable) return;
    const now = Date.now();
    if (now - lastMove.current < MOVE_MS) return;
    lastMove.current = now;
    const p = norm(e);
    if (p) send({ kind: 'move', x: p.x, y: p.y });
  };

  // `detail` is the browser's own count of a run of clicks, and it travels
  // with the press: the second press of a double-click goes as clicks=2, which
  // is how a Mac knows it was one. A separate `double` on top of the two
  // presses the browser already sent was four clicks, and opened nothing.
  const onDown = (e: React.MouseEvent) => {
    if (e.button === 2) return;
    if (!controllable) {
      if (zoomRef.current > 1.01 && e.button === 0) {
        panDrag.current = { x: e.clientX, y: e.clientY, px: panRef.current.x, py: panRef.current.y };
        return;
      }
      explain();
      return;
    }
    const p = norm(e);
    if (!p) return;
    held.current = e.button === 1 ? 'middle' : 'left';
    send({ kind: 'down', button: held.current, x: p.x, y: p.y, clicks: Math.max(1, e.detail || 1) });
  };

  const onUp = (e: React.MouseEvent) => {
    if (panDrag.current) { panDrag.current = null; return; }
    if (!controllable || !held.current) return;
    const p = norm(e);
    send({ kind: 'up', button: held.current, ...(p ?? {}), clicks: Math.max(1, e.detail || 1) });
    held.current = null;
  };

  const onContext = (e: React.MouseEvent) => {
    e.preventDefault();
    if (!controllable) { explain(); return; }
    const p = norm(e);
    if (p) send({ kind: 'click', button: 'right', x: p.x, y: p.y });
  };

  const onWheel = (e: React.WheelEvent) => {
    // Pinch on a trackpad arrives as ctrl+wheel, which is the browser's own
    // signal for "zoom this" — keeping the point under the cursor fixed.
    if (e.ctrlKey) {
      e.preventDefault();
      const z0 = zoomRef.current;
      const z1 = Math.max(1, Math.min(MAX_ZOOM, z0 * (e.deltaY < 0 ? 1.1 : 1 / 1.1)));
      const br = boxRef.current?.getBoundingClientRect();
      const cx = br && br.width ? e.clientX - (br.left + br.width / 2) : 0;
      const cy = br && br.height ? e.clientY - (br.top + br.height / 2) : 0;
      const p0 = panRef.current;
      const nextPan = clampPan(
        { x: cx - (cx - p0.x) * (z1 / z0), y: cy - (cy - p0.y) * (z1 / z0) },
        z1, fit, box,
      );
      zoomRef.current = z1;
      panRef.current = nextPan;
      setZoom(z1);
      setPan(nextPan);
      return;
    }
    if (zoomRef.current > 1.01 && (e.altKey || e.metaKey || !controllable)) {
      e.preventDefault();
      const nextPan = clampPan(
        { x: panRef.current.x - e.deltaX, y: panRef.current.y - e.deltaY },
        zoomRef.current, fit, box,
      );
      panRef.current = nextPan;
      setPan(nextPan);
      return;
    }
    if (!controllable) return;
    const p = norm(e);
    // Bank continuous trackpad deltas into whole 120-unit wheel notches.
    const unit = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 360 : 3;
    wheelBank.current.y += -e.deltaY * unit;
    wheelBank.current.x += e.deltaX * unit;
    const rawDy = Math.trunc(wheelBank.current.y / 120) * 120;
    const rawDx = Math.trunc(wheelBank.current.x / 120) * 120;
    if (rawDy || rawDx) {
      wheelBank.current.y -= rawDy;
      wheelBank.current.x -= rawDx;
      const dy = Math.max(-360, Math.min(360, rawDy));
      const dx = Math.max(-360, Math.min(360, rawDx));
      send({ kind: 'scroll', dy, dx, ...(p ?? {}) });
    }
  };

  if (!slot) {
    return (
      <EmptyState
        title={tl('screenNoComputerToWatch')}
        body={tl('screenTheRemoteScreenIs')}
      />
    );
  }

  const blocked = caps && !caps.view;

  return (
    <div ref={rootRef} style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column',
                                height: '100%', minHeight: 0, background: T.bg }}>
      {/* Web15 W15's head and its machines: the page says what it is at the size
          every Divan page head is set at, and the computers are the frame's own
          chips — a run of them with the one being watched filled — rather than
          the menu this screen used to pick a machine from. Which computer is
          being watched is the fleet's own `focus`, so pressing a chip does
          exactly what choosing from that menu did. */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '14px 14px 10px', flexWrap: 'wrap' }}>
        <SectionHeader kind="page" title={tl('shellRemoteScreen')} note={machineName} />
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', minWidth: 0 }}>
          {order.filter((k) => hosts[k]).map((k) => (
            <Pill
              key={k} label={hosts[k].info?.name?.replace('.local', '') || hosts[k].cfg.name}
              face={k === key ? 'ink' : 'surface'}
              dot={hosts[k].status === 'online' ? 'running' : null}
              title={k === key ? undefined : tl('screenWatchThisComputerInstead')}
              onClick={() => setFocus(k)}
            />
          ))}
        </div>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '0 14px 10px', borderBottom: `1px solid ${T.line}` }}>
        {(caps?.displays?.length ?? 0) > 1 && caps!.displays!.map((d) => {
          const on = (display || caps!.displays!.find((x) => x.primary)?.id
            || caps!.displays![0].id) === d.id;
          return (
            <Pill
              key={d.id} label={d.label} face={on ? 'ink' : 'surface'}
              title={tl('screenWhichScreenOfThat')} onClick={() => pickDisplay(d.id)}
            />
          );
        })}
        {zoom > 1.01 && (
          <Pill label={`${zoom.toFixed(1)}×`} onClick={resetZoom} title={tl('screenBackToActualSize')} />
        )}
        <div style={{ flex: 1 }} />
        {caps?.view && (
          <Button
            small face={live ? 'outline' : 'ink'} label={live ? tl('screenDisconnect') : tl('pairConnect')}
            onClick={live ? stop : start}
          />
        )}
        {caps && caps.control && (
          <Button
            small face={caps.enabled ? 'outline' : 'amber'} disabled={busy}
            label={busy ? tl('screenAsking') : caps.enabled ? tl('screenStopControlling') : tl('screenTakeControl')}
            onClick={enable}
          />
        )}
        <Button
          small face="outline" icon={fs ? P.shrink : P.expand}
          label={fs ? tl('screenLeaveFullScreen') : tl('screenFullScreen')} onClick={toggleFs}
        />
        <span style={{ fontSize: 12.5, color: controllable && live ? T.amber : T.ink3 }}>
          {blocked ? (caps?.reason ?? tl('screenNoScreenHere'))
            : !live ? tl('screenNotConnected')
            : controllable ? tl('screenControlIsOn')
            : caps?.control === false ? (caps.reason ?? tl('screenViewOnly'))
            : caps ? tl('screenWatchingControlIsOff') : tl('screenAsking2')}
        </span>
      </div>

      <div ref={boxRef} style={{ flex: 1, minHeight: 0, background: MEDIA.stage, display: 'flex',
                                 alignItems: 'center', justifyContent: 'center', overflow: 'hidden', position: 'relative' }}>
        {live && fit.w > 0 && (
          <div
            ref={picRef}
            data-screen-pic=""
            onMouseMove={onMove}
            onMouseDown={onDown}
            onMouseUp={onUp}
            onMouseLeave={onUp}
            onContextMenu={onContext}
            onWheel={onWheel}
            style={{
              width: fit.w, height: fit.h, position: 'relative',
              transform: pan.x || pan.y
                ? `scale(${zoom}) translate(${pan.x / zoom}px, ${pan.y / zoom}px)`
                : `scale(${zoom})`,
              cursor: controllable ? 'crosshair' : 'default',
            }}
          >
            {[0, 1].map((i) => slots[i] && (
              <img
                key={i}
                src={slots[i]!}
                alt=""
                draggable={false}
                onLoad={(e) => {
                  const img = e.currentTarget;
                  if (img.naturalWidth && img.naturalHeight) {
                    setAspect(img.naturalWidth / img.naturalHeight);
                    setSize({ w: img.naturalWidth, h: img.naturalHeight });
                  }
                  if (i !== front) onFrame();
                }}
                onError={() => {
                  if (!liveRef.current || i === frontRef.current) return;
                  inFlightRef.current = false;
                  setError(tl('screenTheScreenCouldNot'));
                  window.setTimeout(() => nextFrame(), 1500);
                }}
                style={{ position: 'absolute', inset: 0, width: '100%', height: '100%',
                         opacity: i === front ? 1 : 0, userSelect: 'none' }}
              />
            ))}
          </div>
        )}
        {live && !slots[front] && !error && (
          <div style={{ position: 'absolute' }}><Spinner size={18} color={MEDIA.inkDim} /></div>
        )}
        {!live && (
          <div style={{ position: 'absolute', display: 'flex', flexDirection: 'column',
                        alignItems: 'center', gap: 14, padding: 24, textAlign: 'center' }}>
            {/* On the stage rather than on the page: what is behind this is
                the black a picture sits on, which does not follow the theme,
                so the words on it are the media's own ink and not `ink2`. */}
            <Icon path={P.monitor} size={26} color={MEDIA.inkDim} />
            <div style={{ fontSize: 13.5, color: MEDIA.inkDim, maxWidth: 340, lineHeight: 1.5 }}>
              {blocked ? (caps?.reason ?? tl('screenThereIsNoScreen'))
                : caps ? tl('screenNothingIsBeingWatched')
                : tl('screenAskingThisComputerAbout')}
            </div>
            {caps?.view && <Button label={tl('pairConnect')} onClick={start} />}
          </div>
        )}
      </div>

      {/* W15's own line under the picture. Four of its six readings exist on
          this link and are measured here; the two that do not are left off
          rather than made up — this panel carries no audio at all, and
          TODO(daemon): nothing reports who else is watching the same screen
          (`connected_devices` is sockets on the daemon, not viewers). */}
      {live && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap',
          padding: '7px 14px', borderTop: `1px solid ${T.line}`,
        }}>
          <Cell text={tl('screenLiveScreen', { machineName })} />
          {!!size && <Cell text={`${size.w} × ${size.h}`} />}
          {lag != null && <Cell text={tl('screenLatencyMs', { lag })} />}
          <Cell text={tl('screenQualityAuto')} />
          <Cell text={tl('screenNoAudio')} />
        </div>
      )}
      {/* Why a click will not land, said where the clicking happens. Not only
          after a click: the Accessibility message on a Mac is the whole answer
          to "why does nothing happen", and it should be on screen first. */}
      {live && !controllable && !!blocker && caps?.view && (
        <div data-screen-blocker="" role="status" style={{
          padding: '8px 14px', fontSize: 12.5, color: T.amber, borderTop: `1px solid ${T.line}`,
        }}>{blocker}</div>
      )}
      {!!note && note !== blocker && (
        <div data-screen-note="" role="status" style={{
          padding: '8px 14px', fontSize: 12.5, color: T.ink2, borderTop: `1px solid ${T.line}`,
        }}>{note}</div>
      )}
      {!!error && (
        <div style={{
          padding: '8px 14px', fontSize: 12.5, color: T.red, borderTop: `1px solid ${T.line}`,
        }}>{error}</div>
      )}
      {controllable && live && (
        <div style={{
          padding: '7px 14px', fontSize: 12.5, color: T.ink3, borderTop: `1px solid ${T.line}`,
        }}>
          {tl('screenClickDragAndType')}{' '}{mac ? '⌘' : tl('screenCtrl')}{tl('screenVPastesThisComputer')}{' '}{mac ? '⌘' : tl('screenCtrl')}{tl('screenCBringsItsSelection')}
        </div>
      )}
    </div>
  );
}
