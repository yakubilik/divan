import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, Image, PanResponder, PixelRatio, Pressable, ScrollView,
  StyleSheet, View, type LayoutRectangle,
} from 'react-native';
import { useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import * as Haptics from 'expo-haptics';
import * as ScreenOrientation from 'expo-screen-orientation';
import * as Clipboard from 'expo-clipboard';
import { useStore, useT } from '../src/store';
import { client } from '../src/ws';
import { addressOf, useAddressOf } from '../src/reach';
import { useColors } from '../src/theme';
import { Icon, Spinner, Text, TextInput } from '../src/components/ui';
import { alert } from '../src/components/overlay';
import {
  CLIPBOARD_MAX, COPY_SETTLE_MS, FRAME_IDLE_MS, FRAME_STALL_MS, FULL_FRAME, WATCHDOG_MS, bankWheel, clipboardMods,
  controlBlocker, frameWidth, nextBudget, nextTap, tapActions, type FrameBudget, type ScreenCaps, type TapRun,
} from '../src/screen';

/** The computer's screen, in your hand.
 *
 *  Deliberately small in scope: a few frames a second and a pointer, for the
 *  dialog no agent can answer and the button no tool can press. Everything here
 *  is a thin skin over two daemon calls — a JPEG over HTTP, and `screen.input`
 *  with coordinates between 0 and 1. The phone never learns the resolution, so
 *  nothing here breaks when a monitor is plugged in.
 *
 *  The canvas stays black in both themes. It is a picture of a screen with the
 *  letterbox showing, and there is no light-mode version of that.
 *
 *  The clipboard rides along as text, behind the same switch as the pointer:
 *  Paste puts the phone's text on the computer's clipboard and presses its
 *  paste shortcut; Copy from remote presses its copy shortcut and brings the
 *  result back to the phone.
 */

/** How long a touch can rest before it stops being a tap and starts being a
 *  right-click, and how far it can travel before it stops being a tap at all. */
const LONG_PRESS_MS = 450;
const TAP_SLOP = 8;
/** How far two fingers have to disagree before it is a pinch, and how far they
 *  have to travel together before it is anything at all. */
const PINCH_SLOP = 14;
const MAX_ZOOM = 5;

interface ViewXf { s: number; tx: number; ty: number }

/** Keep the picture over the canvas. At 1x there is nowhere to go, and at any
 *  other scale the edges may not come further in than the edge of the box. */
function clampXf(v: ViewXf, w: number, h: number): ViewXf {
  const lx = ((v.s - 1) * w) / 2;
  const ly = ((v.s - 1) * h) / 2;
  return { s: v.s, tx: Math.max(-lx, Math.min(lx, v.tx)), ty: Math.max(-ly, Math.min(ly, v.ty)) };
}

interface Fit { x: number; y: number; w: number; h: number }

/** Where the frame actually sits inside the box it is drawn in. `contain`
 *  letterboxes, and a touch in the letterbox is not a touch on the screen —
 *  without this every click lands offset by the size of the black bar. */
function fit(box: LayoutRectangle | null, aspect: number): Fit | null {
  if (!box || !box.width || !box.height || !aspect) return null;
  const boxAspect = box.width / box.height;
  if (boxAspect > aspect) {
    const w = box.height * aspect;
    return { x: (box.width - w) / 2, y: 0, w, h: box.height };
  }
  const h = box.width / aspect;
  return { x: 0, y: (box.height - h) / 2, w: box.width, h };
}

// The arrows and the escape key are the same everywhere; copy and paste are
// not. The daemon takes 'ctrl' at face value and does not quietly turn it into
// Command on a Mac — ^C in a terminal is half the reason anyone opens this
// screen — so the client is the one that has to know which machine it is
// driving, and it is told in screen.info.
const keysFor = (mac: boolean): { label: string; key: string; mods?: string[] }[] => [
  { label: 'esc', key: 'escape' },
  { label: 'tab', key: 'tab' },
  { label: '⏎', key: 'enter' },
  { label: '⌫', key: 'backspace' },
  { label: '←', key: 'left' },
  { label: '↑', key: 'up' },
  { label: '↓', key: 'down' },
  { label: '→', key: 'right' },
  { label: mac ? '⌘C' : '^C', key: 'c', mods: [mac ? 'cmd' : 'ctrl'] },
  { label: mac ? '⌘V' : '^V', key: 'v', mods: [mac ? 'cmd' : 'ctrl'] },
];

export default function Screen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const T = useT();
  const c = useColors();
  const host = useStore((s) => s.host);
  const conn = useStore((s) => s.conn);
  const hostInfo = useStore((s) => s.hostInfo);

  // Seeded from the last host.status, which carries the screen's state, so the
  // first paint already knows whether a tap will land.
  const pushed = (hostInfo as { screen?: ScreenCaps } | null)?.screen ?? null;
  const [caps, setCaps] = useState<ScreenCaps | null>(pushed);
  const [error, setError] = useState<string | null>(null);
  // What just happened that is not an error: a copy that came back, a tap that
  // was not sent and why.
  const [note, setNote] = useState<string | null>(null);
  const [box, setBox] = useState<LayoutRectangle | null>(null);
  const [aspect, setAspect] = useState(16 / 9);
  const [typing, setTyping] = useState(false);
  const [busy, setBusy] = useState(false);
  // Pinch to zoom, two fingers to move it. Plain state rather than an
  // Animated.Value because the gesture maths has to read it back on every
  // touch, and a native-driven value only reports home to JS now and then.
  const [xf, setXf] = useState<ViewXf>({ s: 1, tx: 0, ty: 0 });
  const xfRef = useRef(xf);
  xfRef.current = xf;

  // A computer can have more than one screen, and the dialog you came for is
  // on the other one. Empty means whichever it calls primary.
  const [display, setDisplay] = useState('');
  const displayRef = useRef('');
  displayRef.current = display;

  // Two frames alternating. One <Image> swapping its uri goes blank between
  // pictures, which at five a second is a strobe; loading into the hidden one
  // and then showing it means the view is never empty.
  const [slots, setSlots] = useState<[string | null, string | null]>([null, null]);
  const [front, setFront] = useState(0);
  const tick = useRef(0);
  const alive = useRef(true);

  const at = useAddressOf(host);
  const base = at ? `http://${at.host}:${at.port}` : null;
  useEffect(() => {
    if (!base) {
      askedAt.current = 0;
      setSlots([null, null]);
    }
  }, [base]);

  // Which slot is on screen, in a ref as well as in state. `nextFrame` is
  // called from a timer set before the state has settled, and reading `front`
  // off that render loaded the next picture into the slot already showing —
  // which then fired `onLoadEnd` for the front slot, where nothing asks for
  // another frame. Two pictures in and the view froze while input kept working,
  // which is exactly what it looked like from the phone.
  const frontRef = useRef(0);
  // When the last picture was drawn, and when the one on its way was asked for
  // (0: none is).
  const lastAt = useRef(0);
  const askedAt = useRef(0);
  // How big and how sharp the next picture is asked for: smaller after a slow
  // one, back up after quick ones.
  const budget = useRef<FrameBudget>(FULL_FRAME);

  const nextFrame = useCallback(() => {
    const nowAt = host && addressOf(host);
    if (!alive.current || !nowAt || !host) return;
    const nowBase = `http://${nowAt.host}:${nowAt.port}`;
    tick.current += 1;
    // As many pixels as the phone can actually draw, and more again when zoomed
    // in. A 1280-wide frame stretched across a 3440-wide desktop is mush, and
    // the grab is no slower for the extra — JPEG straight out of the capture
    // costs about the same at any size. The line it comes down is another
    // matter, and `budget` is how it is heard.
    const b = boxRef.current;
    const w = frameWidth(b ? PixelRatio.getPixelSizeForLayoutSize(b.width) : 1280, xfRef.current.s, budget.current);
    const uri = `${nowBase}/screen.jpg?token=${encodeURIComponent(host.token)}&w=${w}&q=${budget.current.q}`
      + `&display=${encodeURIComponent(displayRef.current)}&t=${tick.current}`;
    const back = frontRef.current === 0 ? 1 : 0;
    askedAt.current = Date.now();
    setSlots((s) => (back === 1 ? [s[0], uri] : [uri, s[1]]));
  }, [base, host]);

  // Each frame asks for the next one once it has arrived, so the phone never
  // queues requests it cannot draw — a slow link simply runs at fewer frames a
  // second, and on smaller ones, instead of falling further behind with every one.
  const onFrame = useCallback(() => {
    if (!alive.current) return;
    if (askedAt.current) budget.current = nextBudget(budget.current, Date.now() - askedAt.current);
    askedAt.current = 0;
    frontRef.current = frontRef.current === 0 ? 1 : 0;
    setFront(frontRef.current);
    setError(null);
    lastAt.current = Date.now();
    setTimeout(() => nextFrame(), 60);
  }, [nextFrame]);

  // A chain is only as good as its weakest link, and this one is a picture
  // loading. A frame that never arrives and never errors — a dropped request on
  // a sleeping radio — ends the stream silently. So a picture still on its way
  // after FRAME_STALL_MS is asked for again, smaller, and a chain with nothing
  // on its way is started again. A picture that is merely slow is left to
  // arrive: asking again for it starts its download over.
  useEffect(() => {
    if (!caps?.view) return;
    const t = setInterval(() => {
      const now = Date.now();
      if (askedAt.current ? now - askedAt.current > FRAME_STALL_MS
        : !!lastAt.current && now - lastAt.current > FRAME_IDLE_MS) {
        if (askedAt.current) budget.current = nextBudget(budget.current, Infinity);
        lastAt.current = now;
        nextFrame();
      }
    }, WATCHDOG_MS);
    return () => clearInterval(t);
  }, [caps?.view, nextFrame]);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  // A desktop is landscape and a phone is not, and the difference between the
  // two is whether this is a screen you can work on or a stamp. The route takes
  // the rotation for itself and hands it back on the way out; the rest of the
  // app stays the portrait app it was written as.
  useEffect(() => {
    ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.LANDSCAPE).catch(() => {});
    return () => { ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {}); };
  }, []);

  useEffect(() => {
    if (conn !== 'online') return;
    let gone = false;
    client.call<any>('screen.info', {})
      .then((r) => { if (!gone) { setCaps(r); if (r.view) { lastAt.current = Date.now(); nextFrame(); } } })
      .catch((e) => !gone && setError(e?.message ?? T('scrCouldNotAsk')));
    return () => { gone = true; };
  }, [conn]);

  // Every host.status says whether control is on and whether this computer
  // can take it. Asked once on open and never again, a switch flipped from the
  // panel left this screen ignoring every tap without a word.
  useEffect(() => {
    if (!pushed) return;
    setCaps((prev) => ({ ...(prev ?? {}), ...pushed }));
  }, [pushed?.enabled, pushed?.control, pushed?.reason, pushed?.view]);

  /** A refusal is usually news (control turned off elsewhere, an Accessibility
   *  grant gone), so the screen asks again what is allowed. */
  const refused = useCallback((e: any, fallback: string) => {
    setError(e?.message ?? fallback);
    if (e?.code === 'control_disabled' || e?.code === 'control_unavailable') {
      client.call<any>('screen.info', {}).then((r) => alive.current && setCaps(r)).catch(() => {});
    }
  }, []);

  const send = useCallback((...actions: any[]) => {
    client.call('screen.input', { actions, display: displayRef.current }).catch((e: any) => {
      refused(e, T('scrNotThrough'));
    });
  }, [refused]);

  const remoteMods = clipboardMods(caps?.os);

  /** The phone's text onto the computer's clipboard, then its own paste. */
  const paste = useCallback(async () => {
    let text = '';
    try { text = (await Clipboard.getStringAsync()) ?? ''; } catch { /* nothing to hand over */ }
    if (text.length > CLIPBOARD_MAX) {
      setError(T('scrClipboardTooLong', { n: text.length, max: CLIPBOARD_MAX }));
      return;
    }
    if (text) {
      try {
        await client.call('screen.clipboard.set', { text });
      } catch (e: any) {
        refused(e, T('scrClipboardNotSet'));
        return;
      }
    }
    Haptics.selectionAsync().catch(() => {});
    send({ kind: 'key', key: 'v', mods: remoteMods });
    setNote(text ? T('scrPasted', { n: text.length }) : T('scrClipboardEmpty'));
  }, [send, refused, remoteMods]);

  /** The computer's copy, then its clipboard onto the phone. */
  const copyFromRemote = useCallback(async () => {
    try {
      await client.call('screen.input', {
        actions: [{ kind: 'key', key: 'c', mods: remoteMods }], display: displayRef.current,
      });
      await new Promise((r) => setTimeout(r, COPY_SETTLE_MS));
      const r = await client.call<{ text?: string; truncated?: boolean }>('screen.clipboard.get', {});
      const text = r?.text ?? '';
      if (!text) { setNote(T('scrRemoteClipboardEmpty')); return; }
      await Clipboard.setStringAsync(text);
      Haptics.selectionAsync().catch(() => {});
      setNote(T('scrCopiedToPhone', { n: text.length }) + (r.truncated ? T('scrCutShort') : ''));
    } catch (e: any) {
      refused(e, T('scrCopyNotBack'));
    }
  }, [refused, remoteMods]);

  const enable = useCallback(async () => {
    setBusy(true);
    try {
      const r = await client.call<any>('screen.enable', { enabled: true });
      setCaps((prev) => (prev ? { ...prev, enabled: r.enabled } : prev));
    } catch (e: any) {
      alert(T('error'), e?.message ?? T('scrControlNotOn'));
    } finally { setBusy(false); }
  }, [T]);

  // ── touch ──────────────────────────────────────────────────────────────
  // One finger is the pointer, two fingers are the wheel. Everything is turned
  // into 0..1 before it leaves the phone.
  const gesture = useRef({
    startX: 0, startY: 0, startAt: 0, moved: false,
    dragging: false, longTimer: null as ReturnType<typeof setTimeout> | null,
    // The long press has already sent its right-click: the rest of this touch
    // sends nothing, or the lift lands as a left-click on the menu it opened.
    menued: false,
    wheel: { x: 0, y: 0 }, two: false,
    // What the second finger found when it arrived, where the pair of them
    // were at the last move, and what they turned out to mean.
    startDist: 0, startMidX: 0, startMidY: 0, lastMidX: 0, lastMidY: 0,
    startS: 1, startTx: 0, startTy: 0,
    mode: null as null | 'zoom' | 'pan' | 'wheel',
    // The taps of a double- or triple-click so far.
    taps: null as TapRun | null,
  }).current;
  const fitRef = useRef<Fit | null>(null);
  fitRef.current = fit(box, aspect);
  const boxRef = useRef<LayoutRectangle | null>(null);
  boxRef.current = box;
  const canvas = useRef<View | null>(null);
  // Where the canvas sits in the window, so a touch can be measured against it.
  const origin = useRef({ x: 0, y: 0 });

  /** A touch in the canvas's own coordinates, before the zoom.
   *
   *  `locationX` is measured against whichever view the touch happened to land
   *  on, and inside a scaled parent that view reports it already divided by the
   *  scale. Undoing the zoom a second time is then an error that grows with it:
   *  at 1x nothing moved, at 3x the click landed somewhere else entirely — and
   *  two fingers on two different views could not even agree where they were.
   *  `pageX` is measured against the window and is the same number for both. */
  const local = useCallback((t: { pageX: number; pageY: number }) => ({
    x: t.pageX - origin.current.x,
    y: t.pageY - origin.current.y,
  }), []);

  /** A point on the canvas as 0..1 across the computer's screen, or null off
   *  the picture. `edge` holds it to the picture's edge instead: a drag that
   *  goes past the picture takes the pointer to the edge of the screen and
   *  lets go there, not wherever it started. */
  const norm = useCallback((px: number, py: number, edge = false) => {
    const f = fitRef.current;
    const b = boxRef.current;
    const v = xfRef.current;
    if (!f || !b) return null;
    // Undo the zoom before anything else. A finger lands on the picture as it
    // is drawn, not as it was laid out, and at 3x those are a long way apart.
    const cx = b.width / 2, cy = b.height / 2;
    const ux = cx + (px - cx - v.tx) / v.s;
    const uy = cy + (py - cy - v.ty) / v.s;
    const x = (ux - f.x) / f.w;
    const y = (uy - f.y) / f.h;
    if (edge) return { x: Math.max(0, Math.min(1, x)), y: Math.max(0, Math.min(1, y)) };
    if (x < 0 || x > 1 || y < 0 || y > 1) return null;
    return { x, y };
  }, []);

  /** Two fingers are down: what they are about is measured from here. */
  const seedTwo = (t0: { pageX: number; pageY: number }, t1: { pageX: number; pageY: number }) => {
    const a = local(t0), b2 = local(t1);
    gesture.two = true;
    gesture.mode = null;
    gesture.startDist = Math.hypot(a.x - b2.x, a.y - b2.y);
    gesture.startMidX = gesture.lastMidX = (a.x + b2.x) / 2;
    gesture.startMidY = gesture.lastMidY = (a.y + b2.y) / 2;
    gesture.startS = xfRef.current.s;
    gesture.startTx = xfRef.current.tx;
    gesture.startTy = xfRef.current.ty;
    gesture.wheel = { x: 0, y: 0 };
  };

  const controllable = !!caps?.control && !!caps?.enabled;
  const blocker = controlBlocker(caps, T);
  // The pan responder below cannot read `blocker` off a later render either.
  const blockerRef = useRef<string | null>(null);
  blockerRef.current = blocker;
  // The pan responder below is built once and never rebuilt, so it cannot read
  // this off the render that made it: caps arrive after the first paint, and a
  // handler that closed over `false` would refuse every touch for the life of
  // the screen — which is exactly what it did.
  const controllableRef = useRef(false);
  controllableRef.current = controllable;

  const pan = useRef(PanResponder.create({
    onStartShouldSetPanResponder: () => true,
    onMoveShouldSetPanResponder: () => true,
    onPanResponderGrant: (e) => {
      const t = e.nativeEvent;
      const at = local(t);
      gesture.two = false;
      gesture.startX = at.x;
      gesture.startY = at.y;
      gesture.startAt = Date.now();
      gesture.moved = false;
      gesture.dragging = false;
      gesture.menued = false;
      gesture.wheel = { x: 0, y: 0 };
      gesture.mode = null;
      // Two fingers usually land in the same instant, and then there is no
      // move on which the second one arrives: they are measured from here.
      const [t0, t1] = t.touches ?? [];
      if (t0 && t1) seedTwo(t0, t1);
      if (gesture.two || !controllableRef.current) return;
      // Resting a finger is a right-click. It fires on the timer rather than on
      // release so it feels like the platform's own long-press.
      gesture.longTimer = setTimeout(() => {
        if (gesture.moved) return;
        const p = norm(gesture.startX, gesture.startY);
        if (!p) return;
        Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => {});
        send({ kind: 'click', button: 'right', x: p.x, y: p.y });
        gesture.menued = true;
      }, LONG_PRESS_MS);
    },
    onPanResponderMove: (e, g) => {
      const touches = e.nativeEvent.touches ?? [];
      if (Math.abs(g.dx) > TAP_SLOP || Math.abs(g.dy) > TAP_SLOP) gesture.moved = true;

      // ── two fingers ───────────────────────────────────────────────────
      // Zooming is not driving, so it works on a screen you are only allowed
      // to watch. Only the wheel below needs permission.
      if (touches.length > 1) {
        const [t0, t1] = touches;
        const a = local(t0), b2 = local(t1);
        const dist = Math.hypot(a.x - b2.x, a.y - b2.y);
        const midX = (a.x + b2.x) / 2;
        const midY = (a.y + b2.y) / 2;
        const box = boxRef.current;

        if (!gesture.two) {
          // The second finger has just landed. Seed from here rather than from
          // wherever the first one started, and let go of any drag in progress
          // — a drag that ends in a pinch never meant to be a drag.
          seedTwo(t0, t1);
          if (gesture.dragging && controllableRef.current) send({ kind: 'up', button: 'left' });
          gesture.dragging = false;
          if (gesture.longTimer) { clearTimeout(gesture.longTimer); gesture.longTimer = null; }
          return;
        }

        if (!gesture.mode) {
          // Fingers changing their distance is a pinch. Fingers keeping it and
          // travelling together are the wheel at 1x, and the picture itself
          // once there is more of it than fits.
          if (Math.abs(dist - gesture.startDist) > PINCH_SLOP) gesture.mode = 'zoom';
          else if (Math.hypot(midX - gesture.startMidX, midY - gesture.startMidY) > PINCH_SLOP)
            gesture.mode = xfRef.current.s > 1.01 ? 'pan' : 'wheel';
          else return;
        }
        // How far the pair went since the last move, or since they landed on
        // the move that decided what they meant. The responder's own dx and dy
        // are the travel since the touch began, and adding those up on every
        // move turned a short swipe into pages.
        const stepX = midX - gesture.lastMidX;
        const stepY = midY - gesture.lastMidY;
        gesture.lastMidX = midX;
        gesture.lastMidY = midY;

        if (gesture.mode === 'zoom' && box && gesture.startDist > 0) {
          const s = Math.max(1, Math.min(MAX_ZOOM, gesture.startS * (dist / gesture.startDist)));
          const cx = box.width / 2, cy = box.height / 2;
          // Hold whatever is under the pinch still while the scale changes
          // around it, or zooming walks the picture off under the fingers.
          const k = s / gesture.startS;
          const tx = (gesture.startMidX - cx) - k * (gesture.startMidX - cx - gesture.startTx);
          const ty = (gesture.startMidY - cy) - k * (gesture.startMidY - cy - gesture.startTy);
          setXf(clampXf({ s, tx, ty }, box.width, box.height));
          return;
        }

        if (gesture.mode === 'pan' && box) {
          setXf(clampXf({
            s: xfRef.current.s,
            tx: gesture.startTx + (midX - gesture.startMidX),
            ty: gesture.startTy + (midY - gesture.startMidY),
          }, box.width, box.height));
          return;
        }

        if (gesture.mode === 'wheel') {
          if (!controllableRef.current) return;
          // Wheel notches are whole numbers, so travel is banked until there is
          // one to send rather than rounded away on every frame: the page moves
          // as far as the fingers did.
          const w = bankWheel(gesture.wheel, stepX, stepY);
          gesture.wheel = w.bank;
          if (w.dy || w.dx) {
            const p = norm(gesture.startMidX, gesture.startMidY);
            send({ kind: 'scroll', dy: w.dy, dx: w.dx, ...(p ?? {}) });
          }
        }
        return;
      }

      // ── one finger ────────────────────────────────────────────────────
      if (gesture.two) return;           // a finger lifted off a pinch: not a drag
      if (gesture.menued) return;
      if (!controllableRef.current) return;
      if (!gesture.moved) return;
      if (gesture.longTimer) { clearTimeout(gesture.longTimer); gesture.longTimer = null; }
      if (!gesture.dragging) {
        const from = norm(gesture.startX, gesture.startY);
        if (!from) return;
        gesture.dragging = true;
        send({ kind: 'down', button: 'left', x: from.x, y: from.y });
      }
      const here = local(e.nativeEvent);
      const p = norm(here.x, here.y, true);
      if (p) send({ kind: 'move', x: p.x, y: p.y });
    },
    onPanResponderRelease: (e) => {
      if (gesture.longTimer) { clearTimeout(gesture.longTimer); gesture.longTimer = null; }
      if (gesture.two) { gesture.two = false; gesture.mode = null; return; }
      if (gesture.menued) { gesture.menued = false; return; }
      if (!controllableRef.current) {
        // A tap that cannot be sent says why instead of vanishing.
        if (!gesture.moved && blockerRef.current) setNote(blockerRef.current);
        return;
      }
      const up = local(e.nativeEvent);
      if (gesture.dragging) {
        // Let go where the finger did, held to the picture's edge.
        const p = norm(up.x, up.y, true);
        send({ kind: 'up', button: 'left', ...(p ?? {}) });
        gesture.dragging = false;
        gesture.taps = null;
        return;
      }
      // A tap: where it lifted, or where it landed if that was off the picture.
      const here = norm(up.x, up.y) ? up : { x: gesture.startX, y: gesture.startY };
      const run = nextTap(gesture.taps, Date.now(), here.x, here.y);
      const p = norm(run.x, run.y);
      if (!p) return;
      gesture.taps = run;
      Haptics.selectionAsync().catch(() => {});
      send(...tapActions(run.n, p.x, p.y));
    },
    onPanResponderTerminate: () => {
      if (gesture.longTimer) { clearTimeout(gesture.longTimer); gesture.longTimer = null; }
      if (gesture.dragging && controllableRef.current) send({ kind: 'up', button: 'left' });
      gesture.dragging = false;
      gesture.menued = false;
      gesture.two = false;
      gesture.mode = null;
    },
  })).current;

  const blocked = caps && !caps.view;

  return (
    <View style={{ flex: 1, backgroundColor: '#000' }}>
      <View
        ref={canvas}
        style={{ flex: 1, overflow: 'hidden' }}
        onLayout={(e) => {
          setBox(e.nativeEvent.layout);
          // Measured rather than taken from the layout: the layout is relative
          // to the parent, and what a touch reports is relative to the window.
          canvas.current?.measureInWindow?.((x, y) => { origin.current = { x, y }; });
        }}
        {...pan.panHandlers}
      >
        {/* The zoom lives on this wrapper, not on the touch target: the gesture
            maths works in canvas coordinates and undoes the transform itself,
            and a scaled view would hand it numbers already halfway there. */}
        <View style={[StyleSheet.absoluteFillObject, {
          transform: [{ translateX: xf.tx }, { translateY: xf.ty }, { scale: xf.s }],
        }]}>
        {[0, 1].map((i) => slots[i] ? (
          <Image
            key={i}
            source={{ uri: slots[i]! }}
            resizeMode="contain"
            fadeDuration={0}
            onLoad={(e) => {
              // The aspect comes off the frame itself rather than a guess, so a
              // 16:10 Mac and a 16:9 PC both land where the finger went.
              const { width, height } = e.nativeEvent.source ?? ({} as any);
              if (width && height) setAspect(width / height);
            }}
            onLoadEnd={() => { if (i !== front) onFrame(); }}
            onError={() => {
              // Often a line too slow for the picture: the next one is smaller.
              askedAt.current = 0;
              budget.current = nextBudget(budget.current, Infinity);
              setError(T('scrCouldNotRead'));
              setTimeout(() => nextFrame(), 1500);
            }}
            style={[StyleSheet.absoluteFillObject, { opacity: i === front ? 1 : 0 }]}
          />
        ) : null)}
        </View>

        {!slots[front] && !error && (
          <View style={[StyleSheet.absoluteFillObject, { alignItems: 'center', justifyContent: 'center' }]}>
            <ActivityIndicator color={c.accent} />
          </View>
        )}
      </View>

      {/* Over the picture, not above it. A bar across the top costs the desktop
          a strip of height it cannot spare on a phone held sideways, and what
          it bought was a name you already knew. These read on any wallpaper
          because they bring their own shade with them. */}
      <Pressable onPress={() => router.back()} hitSlop={10}
        style={({ pressed }) => [{ position: 'absolute', top: insets.top + 8, left: insets.left + 10,
                                   width: 34, height: 34, borderRadius: 17, alignItems: 'center',
                                   justifyContent: 'center', backgroundColor: 'rgba(0,0,0,0.45)' },
                                  pressed && { opacity: 0.6 }]}>
        <Icon name="chevron_left" size={24} color="#fff" />
      </Pressable>

      <View style={{ position: 'absolute', top: insets.top + 8, right: insets.right + 10,
                     flexDirection: 'row', alignItems: 'center', gap: 8 }}>
        {(caps?.displays?.length ?? 0) > 1 && (() => {
          const list = caps!.displays!;
          const at = Math.max(0, list.findIndex((d: any) => d.id === (display || list.find((x: any) => x.primary)?.id || list[0].id)));
          return (
            <Pressable
              hitSlop={10}
              onPress={() => {
                const next = list[(at + 1) % list.length];
                setDisplay(next.id);
                displayRef.current = next.id;
                setSlots([null, null]);
                frontRef.current = 0;
                setFront(0);
                setXf({ s: 1, tx: 0, ty: 0 });
                Haptics.selectionAsync().catch(() => {});
                nextFrame();
              }}
              style={{ paddingHorizontal: 10, height: 30, borderRadius: 15, alignItems: 'center',
                       justifyContent: 'center', backgroundColor: 'rgba(0,0,0,0.45)' }}
            >
              <Text style={{ fontSize: 12, fontWeight: '600', color: '#fff' }}>
                {T('scrScreenOf', { n: at + 1, of: list.length })}
              </Text>
            </Pressable>
          );
        })()}
        {xf.s > 1.01 && (
          <Pressable onPress={() => setXf({ s: 1, tx: 0, ty: 0 })} hitSlop={10}
            style={{ paddingHorizontal: 10, height: 30, borderRadius: 15, alignItems: 'center',
                     justifyContent: 'center', backgroundColor: 'rgba(0,0,0,0.45)' }}>
            <Text style={{ fontSize: 12, fontWeight: '600', color: '#fff' }}>{xf.s.toFixed(1)}×</Text>
          </Pressable>
        )}
        {controllable && (
          <Pressable onPress={() => { void paste(); }} hitSlop={10} accessibilityLabel={T('scrPaste')}
            style={{ paddingHorizontal: 12, height: 30, borderRadius: 15, alignItems: 'center',
                     justifyContent: 'center', backgroundColor: 'rgba(0,0,0,0.45)' }}>
            <Text style={{ fontSize: 12, fontWeight: '600', color: '#fff' }}>{T('scrPaste')}</Text>
          </Pressable>
        )}
        {controllable && (
          <Pressable onPress={() => { void copyFromRemote(); }} hitSlop={10} accessibilityLabel={T('scrCopyFromRemote')}
            style={{ paddingHorizontal: 12, height: 30, borderRadius: 15, alignItems: 'center',
                     justifyContent: 'center', backgroundColor: 'rgba(0,0,0,0.45)' }}>
            <Text style={{ fontSize: 12, fontWeight: '600', color: '#fff' }}>{T('scrCopyFromRemote')}</Text>
          </Pressable>
        )}
        {controllable && (
          <Pressable onPress={() => setTyping((t) => !t)} hitSlop={10}
            style={{ paddingHorizontal: 12, height: 30, borderRadius: 15, alignItems: 'center',
                     justifyContent: 'center', backgroundColor: typing ? c.accent : 'rgba(0,0,0,0.45)' }}>
            <Text style={{ fontSize: 12, fontWeight: '600', color: '#fff' }}>{T('scrKeys')}</Text>
          </Pressable>
        )}
      </View>

      {/* Only when there is something to say. With control on, the screen says
          it by doing what it is told. Three lines, because the Accessibility
          sentence is the whole answer to "why does nothing happen" and cut to
          one line it said nothing. */}
      {!controllable && !!blocker && (
        <View style={{ position: 'absolute', top: insets.top + 12, alignSelf: 'center',
                       paddingHorizontal: 12, paddingVertical: 5, borderRadius: 13,
                       backgroundColor: 'rgba(0,0,0,0.6)', maxWidth: '60%' }}>
          <Text numberOfLines={3} accessibilityLabel={T('scrWhyNoControl')} style={{ fontSize: 12, color: '#fff' }}>
            {blocked ? (caps?.reason ?? T('scrNoScreenHere')) : blocker}
          </Text>
        </View>
      )}

      {caps && caps.control && !caps.enabled && (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16,
                       paddingVertical: 10, backgroundColor: c.card }}>
          <Text style={{ fontSize: 14, flex: 1 }}>
            {T('scrWatchingOnly')}
          </Text>
          <Pressable onPress={enable} disabled={busy}
            style={({ pressed }) => [{ paddingHorizontal: 16, height: 34, borderRadius: 10, alignItems: 'center',
                                       justifyContent: 'center', backgroundColor: c.accent },
                                      (pressed || busy) && { opacity: 0.6 }]}>
            {busy ? <Spinner color="#fff" /> : <Text style={{ fontSize: 14, fontWeight: '600', color: '#fff' }}>{T('scrTurnOn')}</Text>}
          </Pressable>
        </View>
      )}

      {!!note && note !== blocker && (
        <View style={{ paddingHorizontal: 16, paddingVertical: 8, backgroundColor: c.card }}>
          <Text accessibilityLabel={T('scrNote')} style={{ fontSize: 12, color: c.ink }}>{note}</Text>
        </View>
      )}

      {!!error && (
        <View style={{ paddingHorizontal: 16, paddingVertical: 10, backgroundColor: c.card }}>
          <Text style={{ fontSize: 12, color: c.accentText }}>{error}</Text>
        </View>
      )}

      {typing && controllable && (
        <View style={{ paddingBottom: insets.bottom + 6, backgroundColor: c.card }}>
          <ScrollView horizontal showsHorizontalScrollIndicator={false}
            contentContainerStyle={{ gap: 8, paddingHorizontal: 12, paddingVertical: 8 }}>
            {keysFor(caps?.os === 'Darwin').map((k) => (
              <Pressable
                key={k.label}
                onPress={() => { Haptics.selectionAsync().catch(() => {}); send({ kind: 'key', key: k.key, mods: k.mods }); }}
                style={({ pressed }) => [{ minWidth: 46, height: 34, paddingHorizontal: 10, borderRadius: 8,
                                           alignItems: 'center', justifyContent: 'center', backgroundColor: c.fill },
                                          pressed && { backgroundColor: c.lineStrong }]}
              >
                <Text style={{ fontSize: 14 }}>{k.label}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <TextInput
            autoFocus
            value=""
            onChangeText={(t) => { if (t) send({ kind: 'text', text: t }); }}
            onSubmitEditing={() => send({ kind: 'key', key: 'enter' })}
            placeholder={T('scrTypeOnto')}
            placeholderTextColor={c.faint}
            autoCapitalize="none" autoCorrect={false} spellCheck={false}
            blurOnSubmit={false}
            style={{ marginHorizontal: 12, marginBottom: 6, height: 40, borderRadius: 10,
                     paddingHorizontal: 12, fontSize: 15, backgroundColor: c.fill, color: c.ink }}
          />
        </View>
      )}
    </View>
  );
}
