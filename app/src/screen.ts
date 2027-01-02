/** The remote screen's small decisions, kept apart from the view so a check
 *  can read them without a phone. The same rules as the panel's
 *  (`web/src/lib/screen.ts`): which modifier the other computer copies with,
 *  and what to say when it will not take a tap. */
import { t, type Key } from './i18n';

export interface ScreenCaps {
  view: boolean; control: boolean; enabled: boolean;
  os?: string; reason?: string | null;
  displays?: { id: string; label: string; w: number; h: number; primary: boolean }[];
}

/** The daemon refuses more than this, so the phone does not send it. */
export const CLIPBOARD_MAX = 256 * 1024;

/** How long a copy shortcut is given to land on the other clipboard before it
 *  is read back. */
export const COPY_SETTLE_MS = 150;

export const remoteIsMac = (os?: string) => (os ?? '').toLowerCase() === 'darwin';

/** The modifier the other computer copies and pastes with. The daemon never
 *  turns `ctrl` into Command, so the client has to know. */
export const clipboardMods = (os?: string): string[] => [remoteIsMac(os) ? 'cmd' : 'ctrl'];

/** Why a tap on the picture will not reach the computer, in words — or null
 *  when it will. Whatever the daemon said comes first: it knows (the
 *  Accessibility switch on a Mac is the usual one). */
export function controlBlocker(caps: ScreenCaps | null, T: (key: Key) => string = t): string | null {
  if (!caps) return T('scrStillAsking');
  if (!caps.view) return caps.reason || T('scrNoScreen');
  if (!caps.control) return caps.reason || T('scrOnlyWatched');
  if (!caps.enabled) return T('scrControlOff');
  return null;
}

// ── the picture ──────────────────────────────────────────────────────────────

/** How often the view looks at whether its stream of pictures has stopped. */
export const WATCHDOG_MS = 2000;
/** How long a picture that was asked for may take before it is given up on
 *  and asked for again. A picture still on its way is never replaced before
 *  this: on a slow line every replacement started the download again from
 *  nothing, and no picture ever finished. */
export const FRAME_STALL_MS = 25_000;
/** With nothing on its way and nothing drawn for this long, the chain of
 *  pictures has broken somewhere and is started again. */
export const FRAME_IDLE_MS = 4000;

/** How much of the phone's own sharpness the next picture is asked at, and its
 *  JPEG quality. A slow picture makes the next one smaller, a quick one lets it
 *  grow back, so a slow line still moves rather than sitting on one frame. */
export interface FrameBudget { scale: number; q: number }
export const FULL_FRAME: FrameBudget = { scale: 1, q: 72 };
const SLOW_FRAME_MS = 1500;
const QUICK_FRAME_MS = 500;
const MIN_SCALE = 0.35;
const MIN_Q = 40;

export function nextBudget(b: FrameBudget, tookMs: number): FrameBudget {
  if (tookMs > SLOW_FRAME_MS) return { scale: Math.max(MIN_SCALE, b.scale * 0.7), q: Math.max(MIN_Q, b.q - 10) };
  if (tookMs < QUICK_FRAME_MS) return { scale: Math.min(1, b.scale * 1.25), q: Math.min(FULL_FRAME.q, b.q + 8) };
  return b;
}

/** The width in pixels to ask for: as many as the phone draws across the view,
 *  more when zoomed in, less on a slow line. The computer serves at most 3840. */
export function frameWidth(layoutPx: number, zoom: number, b: FrameBudget): number {
  return Math.max(480, Math.min(3840, Math.round(layoutPx * Math.min(zoom, 2) * b.scale)));
}

// ── touches ──────────────────────────────────────────────────────────────────

/** Taps this close together in time and place are one run: a double-click, a
 *  triple-click. Points, on the phone's screen. */
export const MULTI_TAP_MS = 350;
export const MULTI_TAP_SLOP = 24;

/** One run of taps: when and where the last one landed, and how many so far.
 *  Every tap of a run lands where the first one did, as a double-click has to. */
export interface TapRun { at: number; x: number; y: number; n: number }

export function nextTap(prev: TapRun | null, at: number, x: number, y: number): TapRun {
  if (prev && at - prev.at <= MULTI_TAP_MS && Math.hypot(x - prev.x, y - prev.y) <= MULTI_TAP_SLOP) {
    return { at, x: prev.x, y: prev.y, n: Math.min(3, prev.n + 1) };
  }
  return { at, x, y, n: 1 };
}

/** What a tap sends, the `n`th of its run. The first is a plain click. The
 *  ones after it carry their place in the run, which is how a Mac tells a
 *  double-click from two clicks; a PC sees two quick clicks at one spot. */
export function tapActions(n: number, x: number, y: number): Record<string, unknown>[] {
  if (n <= 1) return [{ kind: 'click', button: 'left', x, y }];
  return [{ kind: 'down', button: 'left', x, y, clicks: n }, { kind: 'up', button: 'left', x, y, clicks: n }];
}

/** Wheel notches per point the two fingers travel. One notch is 120, as on a
 *  Windows wheel; a finger moving a centimetre is a line or two. */
export const WHEEL_PER_PT = 3;

/** Two fingers' travel since the last move, into whole wheel notches. What is
 *  left over is kept for the next move rather than rounded away. Fingers going
 *  down pull the page down with them, which is the wheel turned towards the
 *  top: positive `dy`, as on Windows. Fingers going right show what is to the
 *  left: negative `dx`. */
export function bankWheel(bank: { x: number; y: number }, moveX: number, moveY: number):
    { bank: { x: number; y: number }; dx: number; dy: number } {
  const y = bank.y + moveY * WHEEL_PER_PT;
  const x = bank.x + moveX * WHEEL_PER_PT;
  const dy = Math.trunc(y / 120) * 120;
  const dx = Math.trunc(x / 120) * 120;
  return { bank: { x: x - dx, y: y - dy }, dy, dx: dx ? -dx : 0 };
}
