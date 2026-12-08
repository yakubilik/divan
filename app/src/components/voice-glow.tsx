/** The colored glow that rises from the box's bottom edge while a dictation
 *  hears a voice, after libraries.dev's Voice (`voice-glow`, MIT, Jakub
 *  Antalik), which has no React Native port. Its look, drawn with Skia:
 *  seven soft lobes fanned out from the bottom centre, one colour each from
 *  its `colorful` palette, the centre one following the voice most and the
 *  outer ones less, drifting slowly sideways; each is painted twice, as an
 *  inner light kept inside the box and as a wider blurred bloom around its
 *  edge. At rest it breathes at the library's idle level; it fades in and out
 *  with the dictation.
 *
 *  The lobe sizes, the palettes and the per-theme opacities are the
 *  library's (`styles.ts`), authored for a ~350-point chat box and scaled
 *  to this one's width. */
import React, { useEffect, useState } from 'react';
import { useReducedMotion } from '../reduced-motion';
import { StyleSheet } from 'react-native';
import { useDerivedValue, useFrameCallback, useSharedValue, withTiming, type SharedValue } from 'react-native-reanimated';
import { Blur, Canvas, Group, Oval, rrect, rect } from '@shopify/react-native-skia';

const LOBES = [
  { x: 0, w: 74, h: 46, band: 0 },
  { x: -36, w: 54, h: 40, band: 1 },
  { x: 36, w: 54, h: 40, band: 1 },
  { x: -72, w: 48, h: 32, band: 2 },
  { x: 72, w: 48, h: 32, band: 2 },
  { x: -108, w: 42, h: 26, band: 1 },
  { x: 108, w: 42, h: 26, band: 1 },
];
const SPAN = 36 * LOBES.length;
const PALETTE = {
  dark: ['rgb(255, 70, 120)', 'rgb(60, 190, 255)', 'rgb(175, 70, 255)', 'rgb(60, 220, 130)',
    'rgb(255, 150, 40)', 'rgb(90, 100, 255)', 'rgb(40, 200, 190)'],
  light: ['rgb(255, 201, 21)', 'rgb(126, 196, 255)', 'rgb(180, 40, 230)', 'rgb(235, 100, 160)',
    'rgb(255, 176, 122)', 'rgb(154, 160, 255)', 'rgb(127, 217, 238)'],
};
const THEME = {
  dark: { inner: 0.47, bloom: 0.89 },
  light: { inner: 0.85, bloom: 0.5 },
};
const IDLE = 0.18;
/** Room around the box for the bloom, points. */
const PAD = 72;

type GlowProps = {
  level: SharedValue<number>;
  active: boolean;
  /** The box's size and corner radius. */
  width: number;
  height: number;
  radius: number;
  dark: boolean;
};

/** Mounted only while the box dictates, and for its fade out after: at rest
 *  there is no canvas and nothing runs per frame. */
export function VoiceGlow(props: GlowProps) {
  const [on, setOn] = useState(props.active);
  useEffect(() => {
    if (props.active) { setOn(true); return; }
    const t = setTimeout(() => setOn(false), FADE_OUT + 30);
    return () => clearTimeout(t);
  }, [props.active]);
  return on ? <Glow {...props} /> : null;
}

const FADE_OUT = 420;

function Glow({ level, active, width, height, radius, dark }: GlowProps) {
  // Under Reduce Motion the glow stands still at a middling height.
  const still = useReducedMotion();
  const shown = useSharedValue(0);
  useEffect(() => {
    shown.value = withTiming(active ? 1 : 0, { duration: still ? 0 : active ? 260 : FADE_OUT });
  }, [active, shown, still]);
  // The level on an envelope, fast up and slower down, and a clock.
  const env = useSharedValue(still ? 0.35 : 0);
  const t = useSharedValue(0);
  const frames = useFrameCallback((f) => {
    const dt = (f.timeSincePreviousFrame ?? 16) / 1000;
    t.value += dt;
    const target = level.value;
    env.value += (target - env.value) * Math.min(1, dt / (target > env.value ? 0.06 : 0.32));
  }, !still);
  useEffect(() => { frames.setActive(!still); }, [still, frames]);

  const s = width / 350;
  const theme = dark ? THEME.dark : THEME.light;
  const colors = dark ? PALETTE.dark : PALETTE.light;
  const cx = PAD + width / 2;
  const edge = PAD + height;
  return (
    <Canvas pointerEvents="none" style={[StyleSheet.absoluteFill, { left: -PAD, top: -PAD, right: -PAD, bottom: -PAD }]}>
      <Group opacity={shown}>
        {/* the bloom, around the bottom edge */}
        <Group opacity={theme.bloom * 0.5}>
          <Blur blur={18 * Math.max(0.8, s)} />
          {LOBES.map((l, i) => (
            <Lobe key={i} lobe={l} i={i} env={env} t={t} s={s} cx={cx} edge={edge} color={colors[i]} grow={1.15} />
          ))}
        </Group>
        {/* the inner light, kept inside the box */}
        <Group clip={rrect(rect(PAD, PAD, width, height), radius, radius)} opacity={theme.inner}>
          <Blur blur={9 * Math.max(0.8, s)} />
          {LOBES.map((l, i) => (
            <Lobe key={i} lobe={l} i={i} env={env} t={t} s={s} cx={cx} edge={edge} color={colors[i]} grow={1} />
          ))}
        </Group>
        {/* the rim, where the light meets the box's edge */}
        <Group opacity={0.9}>
          <Blur blur={1.2} />
          {LOBES.slice(0, 3).map((l, i) => (
            <Rim key={i} lobe={l} i={i} env={env} t={t} s={s} cx={cx} edge={edge} color={colors[i]} />
          ))}
        </Group>
      </Group>
    </Canvas>
  );
}

type LobeProps = {
  lobe: (typeof LOBES)[number]; i: number; env: SharedValue<number>; t: SharedValue<number>;
  s: number; cx: number; edge: number; color: string;
};

/** Where a lobe is and how high it stands: its band's share of the voice
 *  (the centre most), a flutter of its own, and the slow sideways drift,
 *  wrapping round so the colours pass through the centre. */
function useLobe({ lobe, i, env, t, s }: LobeProps, grow: number) {
  return useDerivedValue(() => {
    const share = lobe.band === 0 ? 1 : lobe.band === 1 ? 0.82 : 0.66;
    const flutter = 0.8 + 0.2 * Math.sin(t.value * (2.3 + i * 0.7) + i * 1.3);
    const breathe = IDLE * (0.85 + 0.15 * Math.sin(t.value * 1.25 + i));
    const lift = Math.max(breathe, Math.min(1.2, env.value * 1.6) * share * flutter);
    let x = lobe.x + ((t.value * 22) % SPAN);
    if (x > SPAN / 2) x -= SPAN;
    const spread = 0.85 + 0.3 * env.value;
    const w = lobe.w * s * spread * grow;
    const h = lobe.h * Math.max(0.8, s) * (0.4 + 1.3 * lift) * grow;
    return { x: x * s * spread, w, h };
  });
}

function Lobe(props: LobeProps & { grow: number }) {
  const v = useLobe(props, props.grow);
  const r = useDerivedValue(() => rect(props.cx + v.value.x - v.value.w / 2, props.edge - v.value.h / 2,
    v.value.w, v.value.h));
  return <Oval rect={r} color={props.color} />;
}

/** A short bright stretch of the box's bottom edge over the centre lobes. */
function Rim(props: LobeProps) {
  const v = useLobe(props, 1);
  const r = useDerivedValue(() => rect(props.cx + v.value.x - v.value.w / 2, props.edge - 1.5,
    v.value.w, 3));
  const o = useDerivedValue(() => Math.min(1, 0.25 + v.value.h / 60));
  return <Oval rect={r} color={props.color} opacity={o} />;
}
