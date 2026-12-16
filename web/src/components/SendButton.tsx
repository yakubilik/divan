/** The send disc at the end of a composer: a dark disc with a ring of liquid
 *  metal round it and a soft glow, once there is something to send.
 *
 *  The metal is metal-fx's (https://libraries.dev/metal), the way its "AI chat
 *  composer send button" demo draws it: the `circle` variant, the chromatic
 *  preset, the light rim along the top inside edge, at nine tenths of full
 *  strength. It wraps the button and paints over it; the button underneath is
 *  the one that is pressed, read out and tested, as before.
 *
 *  The ChatGPT rule for the fill: with nothing to send the disc is the quiet
 *  one every other box has (`.dv-send:disabled`), no metal on it, and it lights
 *  up the moment there is text, a file, a dictation to end or a turn to stop.
 *  The metal is mounted only while it is lit: one mounted paused, as a quiet
 *  disc, did not always start drawing when it was woken, and then hid the
 *  button with it (metal-fx keeps its wrapper invisible until its first frame).
 *
 *  The disc is dark in both themes: the page's own charcoal at night and the
 *  ink by day, both tokens, written on the elements themselves so the palette
 *  checks can read every ink against what it sits on; the ring takes
 *  metal-fx's tuning for the theme around it. Without WebGL2,
 *  and in the tests' jsdom, the bare disc is drawn, without the ring.
 */
import { lazy, Suspense, useState } from 'react';
import { T, useTheme } from '../lib/theme';
import { Icon, P, Spinner } from '../ui/kit';
import { pours } from './PlusMenu';
import { stillness } from './Voice';

/** Fetched the first time a disc lights up, not with the panel: it is a
 *  WebGL engine the page does not need until then, and it writes its
 *  stylesheet into whatever document it is imported in. A fetch that fails
 *  (the panel updated under an open tab, the network gone) leaves the bare
 *  disc rather than taking the panel down. */
const MetalFx = lazy(() => import('metal-fx').then(
  (m) => ({ default: m.MetalFx }),
  () => ({ default: Bare as unknown as typeof import('metal-fx').MetalFx }),
));

/** What a press does now: nothing (`idle`), send, wait for the send that is
 *  going, or stop the agent's turn. */
export type SendMode = 'idle' | 'send' | 'sending' | 'stop';

function Bare({ className, style, children }: { className?: string; style: React.CSSProperties; children: React.ReactNode }) {
  return <span className={className} style={{ display: 'inline-flex', ...style }}>{children}</span>;
}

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
  const face = !lit ? { fill: T.line2, ink: T.ink3 }
    : scheme === 'dark' ? { fill: T.bg, ink: T.ink } : { fill: T.ink, ink: T.onInk };
  const surface: React.CSSProperties = { flexShrink: 0, borderRadius: '50%', background: face.fill };
  const button = (
    <button
      type="button" className="dv-send dv-send-disc" data-send={mode} aria-label={label} title={label}
      disabled={disabled} onClick={onClick}
      style={{ width: size, height: size, cursor: disabled ? 'default' : 'pointer', background: 'transparent', color: face.ink }}
    >
      {mode === 'sending' ? <Spinner size={Math.round(glyph * 0.85)} color="currentColor" />
        : mode === 'stop' ? <Icon path={P.stop} size={glyph - 2} color="currentColor" fill />
        : <Icon path={P.send} size={glyph} color="currentColor" width={2.4} />}
    </button>
  );
  // The wrapper takes the button's size, so the phone layout's 44 pixel press
  // (divan-app.css, §2) grows the disc and its ring together.
  const className = `dv-send-metal${lit ? ' is-lit' : ''}`;
  const bare = <Bare className={className} style={surface}>{button}</Bare>;
  if (!metal || !lit) return bare;
  return (
    <Suspense fallback={bare}>
      <MetalFx
        className={className} variant="circle" preset="chromatic" theme={scheme} innerShadow
        strength={0.9} style={surface} paused={still} normalizeHostStyles={false}
      >
        {button}
      </MetalFx>
    </Suspense>
  );
}
