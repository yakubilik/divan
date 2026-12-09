/** The box's waveform while a dictation runs, after ElevenLabs UI's Live
 *  Waveform (https://ui.elevenlabs.io/docs/components/live-waveform, MIT):
 *  thin rounded bars standing up from a centre line, tallest in the middle,
 *  following the microphone's level; while the last words come back
 *  (`processing`) a slow wave runs through them instead. Drawn with Skia from
 *  a level the dictation keeps on the UI thread, so it never waits on a
 *  render. Fades out toward both ends, as the original does. */
import React, { useEffect, useState } from 'react';
import { View, type LayoutChangeEvent } from 'react-native';
import { useFrameCallback, useSharedValue, useDerivedValue, type SharedValue } from 'react-native-reanimated';
import { Canvas, LinearGradient, Path, Skia, vec } from '@shopify/react-native-skia';
import { useReducedMotion } from '../reduced-motion';

const BAR = 3;
const GAP = 2;
const MIN = 3;

export function LiveWaveform({ level, processing, color, height = 28 }: {
  level: SharedValue<number>;
  processing: boolean;
  color: string;
  height?: number;
}) {
  const [width, setWidth] = useState(0);
  const n = Math.max(0, Math.floor((width + GAP) / (BAR + GAP)));
  const bars = useSharedValue<number[]>([]);
  const count = useSharedValue(n);
  useEffect(() => { count.value = n; }, [n, count]);
  const busy = useSharedValue(processing ? 1 : 0);
  useEffect(() => { busy.value = processing ? 1 : 0; }, [processing, busy]);
  const t = useSharedValue(0);
  // Under Reduce Motion the bars stand still in their resting shape.
  const still = useReducedMotion();
  useEffect(() => {
    if (!still) return;
    const mid = (n - 1) / 2;
    bars.value = Array.from({ length: n }, (_, i) => {
      const d = mid > 0 ? (i - mid) / mid : 0;
      return 0.35 * (0.22 + 0.78 * Math.exp(-d * d * 2.2));
    });
  }, [still, n, bars]);

  const frames = useFrameCallback((f) => {
    const dt = (f.timeSincePreviousFrame ?? 16) / 1000;
    t.value += dt;
    const now = t.value;
    const prev = bars.value;
    const k = count.value;
    const next = new Array<number>(k);
    const mid = (k - 1) / 2;
    for (let i = 0; i < k; i++) {
      // centre-weighted: the middle bars carry the voice, the ends a trace of it
      const d = mid > 0 ? (i - mid) / mid : 0;
      const weight = 0.22 + 0.78 * Math.exp(-d * d * 2.2);
      // each bar its own flutter, so the shape lives between level reports
      const jitter = 0.72 + 0.28 * Math.sin(now * (7 + (i % 5)) + i * 1.7);
      // loudness as heard, not as measured: a quiet voice still moves the bars
      const voice = Math.min(1, Math.sqrt(level.value) * 1.15) * weight * jitter;
      const wave = 0.18 + 0.16 * (0.5 + 0.5 * Math.sin(now * 5 - i * 0.45)) * weight;
      const target = busy.value ? wave : voice;
      const was = prev[i] ?? 0;
      // up fast, down slower, as a meter falls
      next[i] = was + (target - was) * (target > was ? 0.45 : 0.14);
    }
    bars.value = next;
  }, !still);
  useEffect(() => { frames.setActive(!still); }, [still, frames]);

  const path = useDerivedValue(() => {
    const p = Skia.Path.Make();
    const h = height;
    const list = bars.value;
    for (let i = 0; i < list.length; i++) {
      const bh = Math.max(MIN, Math.min(h, MIN + list[i] * (h - MIN)));
      const x = i * (BAR + GAP);
      p.addRRect(Skia.RRectXY(Skia.XYWHRect(x, (h - bh) / 2, BAR, bh), BAR / 2, BAR / 2));
    }
    return p;
  });

  const onLayout = (e: LayoutChangeEvent) => setWidth(Math.floor(e.nativeEvent.layout.width));
  const clear = transparent(color);
  return (
    <View style={{ flex: 1, height }} onLayout={onLayout} pointerEvents="none">
      {width > 0 && (
        <Canvas style={{ width, height }}>
          <Path path={path}>
            <LinearGradient start={vec(0, 0)} end={vec(width, 0)} colors={[clear, color, color, clear]}
              positions={[0, 0.18, 0.82, 1]} />
          </Path>
        </Canvas>
      )}
    </View>
  );
}

/** `color` at no opacity, for the fade at the ends: any colour Skia reads. */
function transparent(color: string): string {
  const c = Skia.Color(color);
  return `rgba(${Math.round(c[0] * 255)}, ${Math.round(c[1] * 255)}, ${Math.round(c[2] * 255)}, 0)`;
}
