/** A ticket in a chat, as a capsule row that opens downwards (`src/task-row.ts`).
 *
 *  Closed: a 44 pt capsule — the status slot, the title on one line, `#n`, a
 *  pill for an ended ticket and a chevron. A tap turns the chevron, squares the
 *  corners a little and drops the details out under a thin rail, one line after
 *  another. Under Reduce Motion nothing moves: the ring holds still, the rows
 *  arrive together and the dropdown is simply open or shut. */
import React, { useEffect, useRef, useState } from 'react';
import { Animated, Easing, Pressable, View } from 'react-native';
import Svg, { Circle, Path } from 'react-native-svg';
import { useColors, type Palette } from '../theme';
import { ON_COLOUR } from '../tokens';
import { useT } from '../store';
import { Text } from './ui';
import { tone } from './ticket';
import { useReducedMotion } from '../reduced-motion';
import { EASE, MOTION, motion, PILL, RADIUS, ROW_HEIGHT, SLOT, type RowState } from '../task-row';
import type { Key } from '../i18n';

const ease = Easing.bezier(...EASE);

/** The colours a state is drawn in: tone() for the ticket's own statuses, and
 *  the notice's warn tone for one that is waiting on an answer. */
function colours(c: Palette, state: RowState): { color: string; tint: string } {
  if (state === 'blocked') return { color: c.warn, tint: c.warnBg };
  return tone(c, state);
}

const GLYPH = {
  check: 'M20 6L9 17l-5-5',
  cross: 'M18 6L6 18M6 6l12 12',
  ask: 'M12 6v7M12 17.5v.5',
  retry: 'M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6',
  chevron: 'M6 9l6 6 6-6',
};

function Glyph({ d, size, color, width = 3.5 }: { d: string; size: number; color: string; width?: number }) {
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24">
      <Path d={d} fill="none" stroke={color} strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" />
    </Svg>
  );
}

/** The ring of a ticket that has not ended: still while it waits, turning while
 *  it runs, with the round it is in written inside. */
function Ring({ running, round, spins }: { running: boolean; round: number | null; spins: boolean }) {
  const c = useColors();
  const turn = useRef(new Animated.Value(0)).current;
  const spinning = running && spins;
  useEffect(() => {
    if (!spinning) { turn.setValue(0); return; }
    const a = Animated.loop(Animated.timing(turn, { toValue: 1, duration: MOTION.spin, easing: Easing.linear, useNativeDriver: true }));
    a.start();
    return () => a.stop?.();
  }, [spinning, turn]);
  const stroke = 2;
  const r = (SLOT - stroke) / 2;
  const round2 = 2 * Math.PI * r;
  const rotate = turn.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '360deg'] });
  return (
    <View testID={running ? 'task-ring-running' : 'task-ring'} style={{ width: SLOT, height: SLOT, alignItems: 'center', justifyContent: 'center' }}>
      <Animated.View style={{ position: 'absolute', top: 0, left: 0, width: SLOT, height: SLOT,
                              transform: spinning ? [{ rotate }] : undefined }}>
        <Svg width={SLOT} height={SLOT}>
          <Circle cx={SLOT / 2} cy={SLOT / 2} r={r} fill="none" stroke={c.lineStrong} strokeWidth={stroke} />
          {running && (
            <Circle cx={SLOT / 2} cy={SLOT / 2} r={r} fill="none" stroke={c.muted} strokeWidth={stroke}
              strokeLinecap="round" strokeDasharray={[round2 * 0.28, round2 * 0.72]} />
          )}
        </Svg>
      </Animated.View>
      {round != null && <Text style={{ fontSize: 10.5, fontWeight: '600', color: c.ink }}>{round}</Text>}
    </View>
  );
}

/** A ticket that ended, as a filled badge that pops in when it gets there. */
function Badge({ state, pops }: { state: 'done' | 'failed' | 'blocked'; pops: boolean }) {
  const c = useColors();
  const pop = useRef(new Animated.Value(pops ? 0 : 1)).current;
  useEffect(() => {
    if (!pops) { pop.setValue(1); return; }
    pop.setValue(0);
    const a = Animated.timing(pop, { toValue: 1, duration: MOTION.pop, easing: ease, useNativeDriver: true });
    a.start();
    return () => a.stop?.();
  }, [state, pops, pop]);
  const { color, tint } = colours(c, state);
  const filled = state !== 'blocked';
  const face = { width: 22, height: 22, borderRadius: 11, alignItems: 'center' as const, justifyContent: 'center' as const,
                 backgroundColor: filled ? color : tint };
  const glyph = state === 'done' ? <Glyph d={GLYPH.check} size={13} color={ON_COLOUR} />
    : state === 'failed' ? <Glyph d={GLYPH.cross} size={12} color={ON_COLOUR} />
    : <Glyph d={GLYPH.ask} size={13} color={color} width={3} />;
  if (!pops) return <View testID={`task-badge-${state}`} style={face}>{glyph}</View>;
  return (
    <Animated.View testID={`task-badge-${state}`}
      style={[face, { opacity: pop, transform: [{ scale: pop.interpolate({ inputRange: [0, 1], outputRange: [0.5, 1] }) }] }]}>
      {glyph}
    </Animated.View>
  );
}

function Slot({ state, round, still }: { state: RowState; round: number | null; still: boolean }) {
  return (
    <View style={{ width: SLOT, height: SLOT, alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
      {state === 'done' || state === 'failed' || state === 'blocked'
        ? <Badge state={state} pops={!still} />
        : <Ring running={state === 'running'} round={state === 'running' ? round : null} spins={!still} />}
    </View>
  );
}

function Pill({ state, word }: { state: RowState; word?: Key }) {
  const c = useColors();
  const T = useT();
  const key = word ?? PILL[state];
  if (!key) return null;
  const { color, tint } = state === 'cancelled' ? { color: c.muted, tint: c.fill } : colours(c, state);
  return (
    <View testID={`task-pill-${state}`} style={{ flexDirection: 'row', alignItems: 'center', gap: 5, height: 22, borderRadius: 11,
                                                 paddingHorizontal: 8, backgroundColor: tint, flexShrink: 0 }}>
      <Text numberOfLines={1} style={{ fontSize: 11.5, fontWeight: '500', color }}>{T(key)}</Text>
      {state === 'failed' && !word && <Glyph d={GLYPH.retry} size={12} color={color} width={3} />}
    </View>
  );
}

/** One line of the dropdown, fading up after the ones above it. */
function Line({ index, reduced, children }: { index: number; reduced: boolean; children: React.ReactNode }) {
  const m = motion(reduced);
  const v = useRef(new Animated.Value(reduced ? 1 : 0)).current;
  useEffect(() => {
    if (reduced) { v.setValue(1); return; }
    const a = Animated.timing(v, { toValue: 1, duration: MOTION.line, delay: m.lineDelay(index), easing: ease, useNativeDriver: true });
    a.start();
    return () => a.stop?.();
  }, [reduced]); // eslint-disable-line react-hooks/exhaustive-deps
  if (reduced) return <View>{children}</View>;
  return (
    <Animated.View style={{ opacity: v, transform: [{ translateY: v.interpolate({ inputRange: [0, 1], outputRange: [6, 0] }) }] }}>
      {children}
    </Animated.View>
  );
}

/** A label on the left and a short mono fact on the right. */
export function DetailLine({ label, meta }: { label: string; meta?: string }) {
  const c = useColors();
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10, minHeight: 20 }}>
      <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 13, color: c.text2 }}>{label}</Text>
      {!!meta && <Text mono numberOfLines={1} style={{ flexShrink: 0, fontSize: 12, color: c.muted }}>{meta}</Text>}
    </View>
  );
}

/** Text in the row that takes no room and shows nothing: the row's own label
 *  is what a screen reader says. */
const HIDDEN = { position: 'absolute', width: 1, height: 1, opacity: 0, overflow: 'hidden' } as const;

/** The dropdown's content while its box animates. In the flow, the layout holds
 *  a child to the height its clipping box has at that moment, which starts at 0:
 *  it was measured as its padding alone, and the opened row stayed a sliver. */
const OUT_OF_FLOW = { position: 'absolute', top: 0, left: 0, right: 0 } as const;

export function TaskRow({ state, round = null, title, meta, word, pill, label, regionLabel, index = 0, after, details }: {
  state: RowState; round?: number | null; title: string;
  /** `#n`, in mono beside the title. */
  meta: string;
  /** The state in words (a finished notice's `Done`), carried by the badge
   *  without being drawn, as the web's row does; the pill says `Completed`. */
  word?: string;
  /** The pill's word, where it is not the state's own (`NOTICE_PILL`). */
  pill?: Key;
  /** What a screen reader says for the closed row. */
  label: string;
  /** …and for the opened dropdown. */
  regionLabel: string;
  /** Its place among the rows that arrived together: the stagger. */
  index?: number;
  /** A small word after the title (a notice still queued for the agent). */
  after?: React.ReactNode;
  /** What the dropdown holds, top to bottom; each is one staggered line. */
  details: React.ReactNode[];
}) {
  const c = useColors();
  const reduced = useReducedMotion();
  const m = motion(reduced);
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(false);
  const [height, setHeight] = useState(0);
  const enter = useRef(new Animated.Value(0)).current;
  const drop = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (reduced) { enter.setValue(1); return; }
    const a = Animated.timing(enter, { toValue: 1, duration: MOTION.enter, delay: m.enterDelay(index), easing: ease, useNativeDriver: true });
    a.start();
    return () => a.stop?.();
  }, [reduced]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next) setShown(true);
    if (reduced) {
      drop.setValue(next ? 1 : 0);
      if (!next) setShown(false);
      return;
    }
    Animated.timing(drop, { toValue: next ? 1 : 0, duration: MOTION.drop, easing: ease, useNativeDriver: false })
      .start((r?: { finished: boolean }) => { if (!next && (r?.finished ?? true)) setShown(false); });
  };

  const radius = reduced ? (open ? RADIUS.open : RADIUS.closed)
    : drop.interpolate({ inputRange: [0, 1], outputRange: [RADIUS.closed, RADIUS.open] });
  const chevron = reduced ? (open ? '180deg' : '0deg')
    : drop.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '180deg'] });
  const rise = reduced ? null : {
    opacity: enter, transform: [{ translateY: enter.interpolate({ inputRange: [0, 1], outputRange: [8, 0] }) }],
  };
  const body = reduced ? null : {
    height: drop.interpolate({ inputRange: [0, 1], outputRange: [0, Math.max(height, 0)] }), opacity: drop,
  };

  return (
    // The fade up has a box of its own. It runs on the native driver, and every
    // value in a style with one that does is taken over with it: with the
    // corners in the same box, the JS-driven dropdown then threw on the first
    // tap and closed the app.
    <Animated.View style={[{ alignSelf: 'stretch' }, rise]}>
    {/* The shadow is on an outer box: the inner one clips to the corners, and a
        box that clips would clip its own shadow away. */}
    <Animated.View testID="task-row" style={{ borderRadius: radius, boxShadow: c.shadow.card }}>
    <Animated.View style={{ backgroundColor: c.card, borderRadius: radius, overflow: 'hidden' }}>
      <Pressable onPress={toggle} accessibilityRole="button" accessibilityState={{ expanded: open }} accessibilityLabel={label}
        style={({ pressed }) => ({ flexDirection: 'row', alignItems: 'center', gap: 10, height: ROW_HEIGHT, paddingHorizontal: 10,
                                   backgroundColor: pressed ? c.fill : undefined })}>
        <Slot state={state} round={round} still={reduced} />
        {!!word && <Text accessibilityElementsHidden importantForAccessibility="no" style={HIDDEN}>{word}</Text>}
        <Text numberOfLines={1} style={{ flex: 1, minWidth: 0, fontSize: 14, fontWeight: '500', color: c.ink }}>{title}</Text>
        {after}
        <Text mono style={{ fontSize: 12.5, color: c.text2, flexShrink: 0 }}>{meta}</Text>
        <Pill state={state} word={pill} />
        <View style={{ width: 28, height: 28, marginLeft: -6, alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
          <Animated.View testID="task-chevron" style={{ transform: [{ rotate: chevron }] }}>
            <Glyph d={GLYPH.chevron} size={15} color={c.muted} width={2.2} />
          </Animated.View>
        </View>
      </Pressable>
      {shown && (
        <Animated.View style={[{ overflow: 'hidden' }, body]}>
          <View accessibilityLabel={regionLabel} onLayout={(e) => setHeight(e.nativeEvent.layout.height)}
            style={[{ flexDirection: 'row', gap: 10, paddingHorizontal: 10, paddingBottom: 12 }, body && OUT_OF_FLOW]}>
            <View style={{ width: SLOT, alignItems: 'center' }}>
              <View testID="task-rail" style={{ width: 1, flex: 1, backgroundColor: c.line }} />
            </View>
            <View style={{ flex: 1, minWidth: 0, gap: 8 }}>
              {details.filter(Boolean).map((d, j) => <Line key={j} index={j} reduced={reduced}>{d}</Line>)}
            </View>
          </View>
        </Animated.View>
      )}
    </Animated.View>
    </Animated.View>
    </Animated.View>
  );
}
