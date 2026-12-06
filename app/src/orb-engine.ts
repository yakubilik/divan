/** `thinking-orbs/engine` as the vendored React Native port's drawing reads it:
 *  the two things it takes from the library's engine, with one thing done to
 *  each frame
 *  that the browser does to it on the web.
 *
 *  The engine hands some dots an opacity a hair over 1 (`weaving` only, in
 *  about four frames in ten, up to 1.02). The web painter writes it into an
 *  `rgba(…, a)` colour, and the canvas clamps an alpha to 1 when it parses
 *  one, so on libraries.dev those dots are fully bright. The port passes the
 *  same number to Skia as a float colour, which does not clamp it, and those
 *  dots came out black on the phone. So the opacity is clamped here, the way
 *  the canvas clamps it, and the port's drawing code is left as it ships: its
 *  one engine import points at this file (`vendor/thinking-orbs-native/VENDORED.md`).
 *
 *  Nothing else is touched: a frame is made fresh on every call, so it is
 *  clamped in place, and `resolvePreset` is the engine's own.
 */
import { MODE_FRAMES as ENGINE_FRAMES } from 'thinking-orbs/engine';
import type { ModeFrame, OrbFrame } from 'thinking-orbs/engine';

export { resolvePreset } from 'thinking-orbs/engine';

/** A frame's opacities, as a canvas would read them. */
export function asCanvasReads(frame: OrbFrame): OrbFrame {
  for (const d of frame.dots) if (d.a != null && d.a > 1) d.a = 1;
  for (const l of frame.lines) if (l.a != null && l.a > 1) l.a = 1;
  return frame;
}

export const MODE_FRAMES = Object.fromEntries(
  Object.entries(ENGINE_FRAMES).map(([mode, build]) => [
    mode, ((size, t, opts) => asCanvasReads((build as ModeFrame)(size, t, opts))) as ModeFrame,
  ]),
) as typeof ENGINE_FRAMES;
