/** What a composer draws while it is being dictated to: a live waveform in
 *  its text area and a coloured glow rising from its bottom edge.
 *
 *  Both follow how loud the microphone is (`micLevel` in lib/dictate.ts),
 *  read every frame rather than rendered: the whisper and `/talk` engines
 *  hand the panel every block of samples, and that is where the level is
 *  taken; the browser's own engine gives none, so there each answer it hears
 *  stands in for a voice.
 *
 *  `Waveform` is drawn the way ElevenLabs UI's Live Waveform draws its static
 *  mode (https://ui.elevenlabs.io/docs/components/live-waveform, MIT): thin
 *  rounded bars, mirrored about the centre and taller there, a faded edge
 *  each side, and, while the last words are on their way, its "processing"
 *  wave easing in from the bars that were last heard. Its bars come from the
 *  level's recent past rather than from a spectrum — the newest at the centre,
 *  older ones further out — so the voice ripples outward from the middle.
 *
 *  `VoiceGlow` is voice-glow's beam (https://libraries.dev/voice), laid in
 *  the box rather than wrapped round it: the box keeps its place in the tree
 *  (the settings under a chat's box are found from it), takes no presses, and
 *  is only mounted once a dictation has started. It sits on the box's surface
 *  and under what is in the box (the box isolates, the glow is at -1), so in
 *  the light theme the words on the chips are not washed out.
 */
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { micLevel } from '../lib/dictate';
import { C, useTheme } from '../lib/theme';
import { pours } from './PlusMenu';

/** Fetched with the first dictation, not with the panel; a fetch that fails
 *  leaves the box without its glow rather than taking the panel down. */
const VoiceBeam = lazy(() => import('voice-glow').then(
  (m) => ({ default: m.VoiceBeam }),
  () => ({ default: (() => null) as unknown as typeof import('voice-glow').VoiceBeam }),
));

/** Whether the person has asked for less motion: then the composers draw no
 *  waveform or glow, and the send disc's metal holds still. */
export const stillness = () => typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** How tall the waveform's band is: the room it takes under the text. */
export const WAVE_BAND = 28;

const BAR = 3;
const GAP = 2;
const RADIUS = 1.5;
const FADE = 24;
/** How often a new level is taken, ms: the outward ripple's step. */
const STEP = 30;
/** How many of those steps the half-width holds, whatever the width: about
 *  a second and a half of voice from the centre to either edge. */
const SPAN = 48;

export type WaveMode = 'live' | 'processing' | 'off';

/** A dictation's state as the waveform draws it. */
export function waveMode(state: string): WaveMode {
  if (stillness()) return 'off';
  return state === 'listening' || state === 'opening' ? 'live' : state === 'thinking' ? 'processing' : 'off';
}

/** The waveform, laid over the bottom `WAVE_BAND` pixels of `field`'s text,
 *  where the composer has made room for it. The field's offset parent is the
 *  box. Nothing is drawn while `mode` is off. */
export function Waveform({ field, mode }: { field: React.RefObject<HTMLTextAreaElement>; mode: WaveMode }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const was = useRef<WaveMode>('off');
  const [shown, setShown] = useState(mode !== 'off');
  if (mode !== 'off' && !shown) setShown(true);

  useEffect(() => {
    if (!shown) return;
    const el = canvas.current;
    const ctx = el?.getContext('2d');
    if (!el || !ctx) return;
    const history: number[] = [];
    let bars: number[] = [];
    let last: number[] = [];
    let blend = 1;
    let wave = 0;
    let taken = 0;
    let raf = 0;
    let box = '';

    const place = () => {
      const f = field.current;
      if (!f) return null;
      const cs = getComputedStyle(f);
      const left = f.offsetLeft + parseFloat(cs.paddingLeft) + parseFloat(cs.borderLeftWidth);
      const width = f.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
      const bottom = Math.max(0, parseFloat(cs.paddingBottom) - WAVE_BAND);
      const top = f.offsetTop + f.offsetHeight - parseFloat(cs.borderBottomWidth) - bottom - WAVE_BAND;
      const dpr = window.devicePixelRatio || 1;
      const key = `${left},${top},${width},${dpr}`;
      if (key !== box) {
        box = key;
        Object.assign(el.style, { left: `${left}px`, top: `${top}px`, width: `${width}px`, height: `${WAVE_BAND}px` });
        el.width = Math.max(1, Math.round(width * dpr));
        el.height = Math.round(WAVE_BAND * dpr);
      }
      return { width, dpr };
    };

    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const at = place();
      if (!at) return;
      const count = Math.max(2, Math.floor(at.width / (BAR + GAP)));
      const half = Math.floor(count / 2);
      const m = was.current;

      if (m === 'live' && now - taken >= STEP) {
        taken = now;
        history.unshift(micLevel());
        history.length = Math.min(history.length, SPAN + 2);
        const at = (n: number) => history[Math.min(history.length - 1, n)] ?? 0;
        bars = [];
        for (let i = 0; i < count; i++) {
          const d = Math.abs(i - half + 0.5) / half;
          const pos = d * SPAN;
          const k = Math.floor(pos);
          const heard = at(k) + (at(k + 1) - at(k)) * (pos - k);
          // Taller at the centre, the way the spectrum's lows are; a quiet
          // voice lifted a little so it is seen.
          const v = Math.pow(heard, 0.75) * (1 - 0.65 * Math.pow(d, 1.3)) * (0.82 + 0.18 * Math.sin(i * 1.7 + now / 240));
          bars.push(Math.max(0.05, Math.min(1, v)));
        }
        last = bars;
        blend = 0;
      } else if (m === 'processing') {
        wave += 0.03;
        blend = Math.min(1, blend + 0.02);
        bars = [];
        for (let i = 0; i < count; i++) {
          const p = (i - half) / half;
          const v = (0.2 + Math.sin(wave * 1.5 + p * 3) * 0.25 + Math.sin(wave * 0.8 - p * 2) * 0.2
            + Math.cos(wave * 2 + p) * 0.15) * (1 - Math.abs(p) * 0.4);
          const from = last[Math.min(i, last.length - 1)] ?? 0;
          bars.push(Math.max(0.05, Math.min(1, last.length ? from * (1 - blend) + v * blend : v)));
        }
      } else if (m === 'off') {
        // The box gives the band back to the text at once, so the bars go
        // with it rather than fading over the words that just came in.
        cancelAnimationFrame(raf); setShown(false); return;
      }

      const h = WAVE_BAND;
      ctx.setTransform(at.dpr, 0, 0, at.dpr, 0, 0);
      ctx.clearRect(0, 0, at.width, h);
      ctx.fillStyle = getComputedStyle(el).color;
      for (let i = 0; i < bars.length && i < count; i++) {
        const v = bars[i];
        const bh = Math.max(3, v * h * 0.8);
        ctx.globalAlpha = 0.4 + v * 0.6;
        ctx.beginPath();
        ctx.roundRect(i * (BAR + GAP), (h - bh) / 2, BAR, bh, RADIUS);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      // The edges fade out: what is drawn there is cut away, more of it nearer
      // the edge. Only the gradient's alpha matters to `destination-out`.
      const edge = Math.min(0.3, FADE / at.width);
      const g = ctx.createLinearGradient(0, 0, at.width, 0);
      g.addColorStop(0, 'black');
      g.addColorStop(edge, 'transparent');
      g.addColorStop(1 - edge, 'transparent');
      g.addColorStop(1, 'black');
      ctx.globalCompositeOperation = 'destination-out';
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, at.width, h);
      ctx.globalCompositeOperation = 'source-over';
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [shown, field]);

  was.current = mode;
  if (!shown || mode === 'off') return null;
  return (
    <canvas
      ref={canvas} data-waveform={mode} aria-hidden="true"
      style={{ position: 'absolute', pointerEvents: 'none', color: C.text, zIndex: 1 }}
    />
  );
}

/** The glow, over a box whose corners are `radius` round, while `on`. Once
 *  mounted it stays, so it can fade out rather than vanish. `scale` sizes the
 *  whole glow (voice-glow is drawn for a box about 350 pixels wide); `small`
 *  is a one-line pill. */
export function VoiceGlow({ on, radius, small = false, scale = 1 }: {
  on: boolean; radius: number; small?: boolean; scale?: number;
}) {
  const [woke, setWoke] = useState(on);
  const [glows] = useState(pours);
  const { scheme } = useTheme();
  if (on && !woke) setWoke(true);
  if (!woke || !glows) return null;
  return (
    <Suspense fallback={null}>
      <VoiceBeam
        data-voice-glow={on ? 'on' : 'off'} aria-hidden="true"
        level={micLevel} active={on} theme={scheme} type={small ? 'pill' : 'default'} borderRadius={radius}
        scale={scale} strength={1}
        style={{ position: 'absolute', inset: 0, pointerEvents: 'none', borderRadius: radius, zIndex: -1 }}
      >
        <div style={{ width: '100%', height: '100%', borderRadius: radius }} />
      </VoiceBeam>
    </Suspense>
  );
}
