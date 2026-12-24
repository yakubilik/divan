/** The send disc at the end of a composer: a dark disc with a ring of liquid
 *  metal round it and a soft glow, once there is something to send.
 *
 *  The metal is metal-fx's (https://libraries.dev/metal), the way its "AI chat
 *  composer send button" demo draws it: the `circle` variant, the chromatic
 *  preset, the light rim along the top inside edge, at nine tenths of full
 *  strength.
 *
 *  It is decoration and is laid behind the button, never round it. metal-fx
 *  keeps what it wraps invisible until it has drawn a first frame, and there
 *  are ways for that frame never to come (`useRing`); a button inside it went
 *  with it, and the box had an empty place where Send or Stop should be. The
 *  button and its disc are the panel's own and are there whatever the metal
 *  does.
 *
 *  The ChatGPT rule for the fill: with nothing to send the disc is the quiet
 *  one every other box has (`.dv-send:disabled`), no metal on it, and it lights
 *  up the moment there is text, a file, a dictation to end or a turn to stop.
 *  The metal is there only while it is lit.
 *
 *  The disc is dark in both themes: the page's own charcoal at night and the
 *  ink by day, both tokens, written on the elements themselves so the palette
 *  checks can read every ink against what it sits on; the ring takes
 *  metal-fx's tuning for the theme around it. Without WebGL2,
 *  and in the tests' jsdom, the bare disc is drawn, without the ring.
 */
import { useLayoutEffect, useState } from 'react';
import { useFetched } from '../lib/fetched';
import { T, useTheme } from '../lib/theme';
import { Icon, P, Spinner } from '../ui/kit';
import { pours } from './PlusMenu';
import { stillness } from './Voice';
import { CardBoundary } from './Widget';

/** Fetched the first time a disc lights up, not with the panel: it is a
 *  WebGL engine the page does not need until then, and it writes its
 *  stylesheet into whatever document it is imported in. */
const loadMetal = () => import('metal-fx').then((m) => m.MetalFx);

/** How long a disc is lit before its ring is mounted, ms. */
const RING_AFTER = 60;

/** Whether the ring is up: a moment after the disc lights, gone with it.
 *
 *  Every ring on the page shares one WebGL context, which metal-fx throws away
 *  with the last ring. The browser reports that loss a moment later, and
 *  metal-fx puts it down to whichever context it holds by then: a ring mounted
 *  as the last one left (going from one working chat to another, a send that
 *  goes straight on to Stop) was marked lost before it had drawn anything, and
 *  never drew. The wait lets the old one's report arrive first. */
function useRing(lit: boolean): boolean {
  const [up, setUp] = useState(false);
  useLayoutEffect(() => {
    if (!lit) return;
    const wait = window.setTimeout(() => setUp(true), RING_AFTER);
    return () => { window.clearTimeout(wait); setUp(false); };
  }, [lit]);
  return up && lit;
}

/** What a press does now: nothing (`idle`), send, wait for the send that is
 *  going, or stop the agent's turn. */
export type SendMode = 'idle' | 'send' | 'sending' | 'stop';

export function SendButton({ size, glyph, mode, disabled, onClick, label }: {
  /** The disc's diameter, in pixels. */
  size: number;
  glyph: number;
  mode: SendMode;
  disabled?: boolean;
  onClick: () => void;
  label: string;
}) {
  const [metal] = useState(pours);
  const [still] = useState(stillness);
  const { scheme } = useTheme();
  // A disc that cannot be pressed now (a file still uploading, a choice in
  // error) wears the quiet fill whatever it would do; a send under way keeps
  // its spinner on the dark disc.
  const lit = mode === 'sending' || (mode !== 'idle' && !disabled);
  const ring = useRing(lit && metal);
  const MetalFx = useFetched(loadMetal, ring);
  const face = !lit ? { fill: T.line2, ink: T.ink3 }
    : scheme === 'dark' ? { fill: T.bg, ink: T.ink } : { fill: T.ink, ink: T.onInk };
  // The wrapper takes the button's size, so the phone layout's 44 pixel press
  // (divan-app.css, §2) grows the disc and its ring together.
  return (
    <span
      className={`dv-send-metal${lit ? ' is-lit' : ''}`}
      style={{ display: 'inline-flex', position: 'relative', flexShrink: 0, borderRadius: '50%', background: face.fill }}
    >
      {ring && MetalFx && (
        // It throws where the browser has no graphics context left to give.
        <CardBoundary fallback={null}>
          <MetalFx
            aria-hidden="true" variant="circle" preset="chromatic" theme={scheme} innerShadow
            strength={0.9} paused={still} normalizeHostStyles={false}
            style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: face.fill, pointerEvents: 'none' }}
          >
            {null}
          </MetalFx>
        </CardBoundary>
      )}
      <button
        type="button" className="dv-send dv-send-disc" data-send={mode} aria-label={label} title={label}
        disabled={disabled} onClick={onClick}
        style={{
          position: 'relative', zIndex: 1, width: size, height: size, cursor: disabled ? 'default' : 'pointer',
          background: 'transparent', color: face.ink,
        }}
      >
        {mode === 'sending' ? <Spinner size={Math.round(glyph * 0.85)} color="currentColor" />
          : mode === 'stop' ? <Icon path={P.stop} size={glyph - 2} color="currentColor" fill />
          : <Icon path={P.send} size={glyph} color="currentColor" width={2.4} />}
      </button>
    </span>
  );
}
