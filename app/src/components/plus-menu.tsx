/** The + at the left of a chat's box, opened: the droplets it splits into.
 *
 *  The web panel's + does the same (web/src/components/PlusMenu.tsx, with
 *  liquid-gooey): a press splits a round droplet off the + for each way to
 *  attach, joined to it by a liquid bridge while they part, and the + turns
 *  into an x; the x, a press anywhere else or a pick merges them back in.
 *
 *  The liquid is liquid-gooey's goo, drawn with Skia: the discs are drawn
 *  into one layer that is blurred and then cut at half its opacity again
 *  (liquid-gooey's own blur, contrast and intercept), so discs near each
 *  other run together; the discs are drawn again over it, sharp, as
 *  liquid-gooey lays the source over its goo. A second goo, one point larger in the line colour,
 *  sits under it as the 1 pt edge every surface wears. The glyphs and the
 *  presses are plain views over it, crisp. The timing is the web one: out
 *  with an overshoot, so the droplets bounce off the +, back quicker.
 *
 *  This is laid over the whole chat screen rather than inside the box: a
 *  view only hears the presses inside its parent, and the droplets travel
 *  well past the box. `at` is the +'s place on that layer; while the menu is
 *  open the layer draws its own + over the real one, and a press anywhere
 *  off the droplets closes it.
 */
import React, { useEffect } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import Animated, { Easing, runOnJS, useAnimatedStyle, useDerivedValue, useSharedValue, withDelay, withTiming,
  type SharedValue } from 'react-native-reanimated';
import { Blur, Canvas, Circle, ColorMatrix, Group, Paint } from '@shopify/react-native-skia';
import { useReducedMotion } from '../reduced-motion';
import { useColors } from '../theme';
import { Icon } from './ui';

/** The +'s disc, the size it is in the box. */
export const PLUS_DISC = 34;

/** Where each droplet lands, in discs from the +: up and to the right, as
 *  on the web, but in a low arch just above the box rather than over it: on
 *  the phone the + sits under the text, about two discs below the box's top.
 *  Far enough apart that four droplets at rest do not run together. */
const FAN = [
  { x: 0, y: -2.75 }, { x: 1.35, y: -3.05 }, { x: 2.7, y: -3.1 }, { x: 4.05, y: -3.05 }, { x: 5.4, y: -2.75 },
];

const OPEN = { duration: 560, easing: Easing.bezier(0.34, 1.56, 0.64, 1) };
const CLOSE = { duration: 300, easing: Easing.bezier(0.22, 1, 0.36, 1) };
const TURN = { duration: 260, easing: Easing.bezier(0.22, 1, 0.36, 1) };

/** liquid-gooey's goo at its defaults as the web uses them (blur 7,
 *  contrast 20): alpha × 20 + (0.5 − 20 × 5/12). */
const GOO = (
  <Paint>
    <Blur blur={7} />
    <ColorMatrix matrix={[1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 20, -7.83]} />
  </Paint>
);

/** The room around the fan the blur needs, in points. */
const PAD = 24;
const MIN_X = Math.min(0, ...FAN.map((f) => f.x)) * PLUS_DISC - PLUS_DISC / 2 - PAD;
const MAX_X = Math.max(0, ...FAN.map((f) => f.x)) * PLUS_DISC + PLUS_DISC / 2 + PAD;
const MIN_Y = Math.min(0, ...FAN.map((f) => f.y)) * PLUS_DISC - PLUS_DISC / 2 - PAD;
const MAX_Y = Math.max(0, ...FAN.map((f) => f.y)) * PLUS_DISC + PLUS_DISC / 2 + PAD;

export type PlusAction = { key: string; label: string; icon: string; run: () => void | Promise<void> };

export function PlusMenu({ at, open, actions, closeLabel, onClose, onClosed, onPick }: {
  /** The +'s top-left corner on the layer. */
  at: { x: number; y: number };
  open: boolean;
  /** At most five. */
  actions: PlusAction[];
  closeLabel: string;
  onClose: () => void;
  /** The droplets are back in: the layer can go. */
  onClosed: () => void;
  onPick: (a: PlusAction) => void;
}) {
  const c = useColors();
  const p = [useSharedValue(0), useSharedValue(0), useSharedValue(0), useSharedValue(0), useSharedValue(0)];
  const turn = useSharedValue(0);
  const n = Math.min(actions.length, FAN.length);

  // Under Reduce Motion the droplets are simply there, and simply gone.
  const still = useReducedMotion();
  useEffect(() => {
    const go = (t: typeof OPEN) => (still ? { ...t, duration: 0 } : t);
    for (let i = 0; i < n; i++) {
      p[i].value = open
        ? withDelay(still ? 0 : i * 45, withTiming(1, go(OPEN)))
        : withDelay(still ? 0 : (n - 1 - i) * 25, withTiming(0, go(CLOSE), (done) => {
          // The first droplet is the last one home.
          if (done && i === 0) runOnJS(onClosed)();
        }));
    }
    turn.value = withTiming(open ? 1 : 0, go(TURN));
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const ox = -MIN_X;
  const oy = -MIN_Y;
  const r = PLUS_DISC / 2;
  const plusTurn = useAnimatedStyle(() => ({ transform: [{ rotate: `${turn.value * 45}deg` }] }));
  return (
    <View style={StyleSheet.absoluteFill} pointerEvents={open ? 'auto' : 'none'}
      accessibilityViewIsModal={open} onAccessibilityEscape={onClose}>
      <Pressable style={StyleSheet.absoluteFill} onPress={onClose} accessible={false} />
      <Canvas pointerEvents="none" style={{ position: 'absolute', left: at.x + r + MIN_X, top: at.y + r + MIN_Y,
                                            width: MAX_X - MIN_X, height: MAX_Y - MIN_Y }}>
        {[{ color: c.lineStrong, grow: 1 }, { color: c.fill, grow: 0 }].map((coat) => (
          <Group key={coat.grow} layer={GOO}>
            <Circle cx={ox} cy={oy} r={r + coat.grow} color={coat.color} />
            {FAN.slice(0, n).map((f, i) => (
              <Drop key={i} p={p[i]} f={f} ox={ox} oy={oy} r={r + coat.grow} color={coat.color} />
            ))}
          </Group>
        ))}
        <Circle cx={ox} cy={oy} r={r} color={c.fill} />
        {FAN.slice(0, n).map((f, i) => <Drop key={i} p={p[i]} f={f} ox={ox} oy={oy} r={r} color={c.fill} />)}
      </Canvas>
      {actions.slice(0, n).map((a, i) => (
        <Droplet key={a.key} p={p[i]} f={FAN[i]} at={at} label={a.label} icon={a.icon} delay={130 + i * 45}
          open={open} onPress={() => onPick(a)} />
      ))}
      <Pressable accessibilityRole="button" accessibilityLabel={closeLabel} onPress={onClose}
        style={{ position: 'absolute', left: at.x, top: at.y, width: PLUS_DISC, height: PLUS_DISC,
                 alignItems: 'center', justifyContent: 'center' }}>
        <Animated.View style={plusTurn}><Icon name="add" size={20} weight={400} /></Animated.View>
      </Pressable>
    </View>
  );
}

function Drop({ p, f, ox, oy, r, color }: {
  p: SharedValue<number>; f: { x: number; y: number }; ox: number; oy: number; r: number; color: string;
}) {
  const cx = useDerivedValue(() => ox + p.value * f.x * PLUS_DISC);
  const cy = useDerivedValue(() => oy + p.value * f.y * PLUS_DISC);
  return <Circle cx={cx} cy={cy} r={r} color={color} />;
}

/** A droplet's glyph and its press: where its disc is, and seen only once it
 *  has come out from under the + (the web fades it in on the same delay). */
function Droplet({ p, f, at, label, icon, delay, open, onPress }: {
  p: SharedValue<number>; f: { x: number; y: number }; at: { x: number; y: number };
  label: string; icon: string; delay: number; open: boolean; onPress: () => void;
}) {
  const seen = useSharedValue(0);
  useEffect(() => {
    seen.value = open ? withDelay(delay, withTiming(1, { duration: 200 })) : withTiming(0, { duration: 110 });
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const style = useAnimatedStyle(() => ({
    opacity: seen.value,
    transform: [{ translateX: p.value * f.x * PLUS_DISC }, { translateY: p.value * f.y * PLUS_DISC }],
  }));
  return (
    <Animated.View style={[{ position: 'absolute', left: at.x, top: at.y, width: PLUS_DISC, height: PLUS_DISC }, style]}>
      <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityElementsHidden={!open}
        onPress={onPress} disabled={!open}
        style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}>
        <Icon name={icon} size={18} weight={400} />
      </Pressable>
    </Animated.View>
  );
}
