import React, { useEffect, useState } from 'react';
import { AccessibilityInfo, Pressable, View } from 'react-native';
import Svg, { Circle } from 'react-native-svg';
import * as Haptics from 'expo-haptics';
import { useColors } from '../theme';
import { useT } from '../store';
import { Icon, Text } from './ui';
import { ImageGroup } from './media';
import { clockOf, scaled } from '../widgets';
import { asImages, CardButton, Frame, Muted, Title } from './widget-kit';

type Step = { text: string; timer_seconds?: number };

/** Figures that do not jump as they change: a countdown, an amount. */
const NUM = { fontVariant: ['tabular-nums' as const] };
/** One line of step text; the timer is centred on it. */
const LINE = 21;

/** A recipe: its pictures, servings that scale every amount, the ingredients,
 *  and the steps, each with its timer at the end of its first line; "Start
 *  cooking" walks them one by one. The panel draws the same card
 *  (`web/src/components/Widget.tsx`). */
export function RecipeCard({ input }: { input: any }) {
  const T = useT();
  const c = useColors();
  const base: number | undefined = Number.isInteger(input.servings) && input.servings > 0 ? input.servings : undefined;
  const [servings, setServings] = useState(base ?? 1);
  const [cooking, setCooking] = useState<number | null>(null);
  const images = asImages((input.images ?? []).filter((s: any) => typeof s === 'string').map((src: string) => ({ src })));
  const steps: Step[] = input.steps;
  const label = (text: string) => (
    <Text style={{ fontSize: 11, lineHeight: 16, fontWeight: '600', letterSpacing: 0.66, color: c.muted }}>{text.toUpperCase()}</Text>
  );
  if (cooking != null) {
    const s = steps[cooking];
    const last = cooking === steps.length - 1;
    return (
      <Frame gap={16} pad={18}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
          <View style={{ flex: 1, gap: 2 }}>
            <Muted size={12.5} lines={1}>{input.title}</Muted>
            <Title size={16}>{T('wgStepOf', { n: cooking + 1, total: steps.length })}</Title>
          </View>
          <RoundButton icon="close" label={T('wgExitCooking')} onPress={() => setCooking(null)} />
        </View>
        <View style={{ height: 3, borderRadius: 2, backgroundColor: c.lineStrong, overflow: 'hidden' }}
          accessibilityRole="progressbar" accessibilityValue={{ min: 0, max: steps.length, now: cooking + 1 }}>
          <View style={{ height: 3, borderRadius: 2, width: `${(100 * (cooking + 1)) / steps.length}%`, backgroundColor: c.ink }} />
        </View>
        <Text style={{ fontSize: 19, lineHeight: 28, minHeight: 84 }}>{s.text}</Text>
        {!!s.timer_seconds && <View style={{ flexDirection: 'row' }}><StepTimer key={cooking} seconds={s.timer_seconds} big /></View>}
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <CardButton title={T('wgBack')} disabled={cooking === 0} onPress={() => setCooking(cooking - 1)} />
          <CardButton primary title={last ? T('wgDone') : T('wgNext')} onPress={() => setCooking(last ? null : cooking + 1)} />
        </View>
      </Frame>
    );
  }
  return (
    <Frame gap={16} pad={18}>
      {images.length > 0 && <ImageGroup items={images} align="left" />}
      <View style={{ gap: 4 }}>
        <Title size={19}>{input.title}</Title>
        {!!input.description && <Muted size={13.5}>{input.description}</Muted>}
        {!!input.time && <Text style={{ fontSize: 12.5, lineHeight: 18, color: c.muted, ...NUM }}>{input.time}</Text>}
      </View>
      {base != null && (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 4, paddingVertical: 10,
                       borderTopWidth: 1, borderBottomWidth: 1, borderColor: c.lineStrong }}>
          <Text style={{ fontSize: 14, fontWeight: '500', flex: 1 }}>{T('wgServings')}</Text>
          <RoundButton glyph="−" label={T('wgFewer')} onPress={() => setServings(Math.max(1, servings - 1))} disabled={servings <= 1} />
          <Text accessibilityLiveRegion="polite" style={{ fontSize: 15, fontWeight: '600', minWidth: 30, textAlign: 'center', ...NUM }}>{servings}</Text>
          <RoundButton glyph="+" label={T('wgMore')} onPress={() => setServings(servings + 1)} />
        </View>
      )}
      <View style={{ gap: 2 }}>
        {label(T('wgIngredients'))}
        {input.ingredients.map((x: any, i: number) => {
          const amount = [scaled(x.amount, base, servings), x.unit].filter(Boolean).join(' ');
          return (
            <View key={i} style={{ flexDirection: 'row', gap: 16, paddingVertical: 9,
                                   borderBottomWidth: i < input.ingredients.length - 1 ? 1 : 0, borderBottomColor: c.lineStrong }}>
              <Text style={{ fontSize: 14, lineHeight: LINE, fontWeight: '600', minWidth: 64, ...NUM }}>{amount}</Text>
              <Text style={{ fontSize: 14, lineHeight: LINE, flex: 1 }}>{x.name}</Text>
            </View>
          );
        })}
      </View>
      <View style={{ gap: 12 }}>
        {label(T('wgSteps'))}
        {steps.map((s, i) => (
          <View key={i} style={{ flexDirection: 'row', alignItems: 'flex-start', gap: 12 }}>
            <Text style={{ width: 20, fontSize: 13, lineHeight: LINE, fontWeight: '600', color: c.muted, ...NUM }}>{i + 1}</Text>
            <Text style={{ flex: 1, fontSize: 14, lineHeight: LINE }}>{s.text}</Text>
            {/* The timer's middle on the middle of the first line, however tall it is. */}
            {!!s.timer_seconds && (
              <View style={{ height: LINE, justifyContent: 'center', overflow: 'visible' }}>
                <StepTimer seconds={s.timer_seconds} />
              </View>
            )}
          </View>
        ))}
      </View>
      <Pressable accessibilityRole="button" onPress={() => setCooking(0)}
        style={({ pressed }) => ({ height: 42, borderRadius: 999, backgroundColor: c.ink, alignItems: 'center', justifyContent: 'center',
                                   ...(pressed ? { backgroundColor: c.text2 } : null) })}>
        <Text style={{ fontSize: 14.5, fontWeight: '600', color: c.onInk }}>{T('wgStartCooking')}</Text>
      </Pressable>
    </Frame>
  );
}

/** A round control drawn smaller than a fingertip, answering one. */
function RoundButton({ glyph, icon, label, onPress, disabled }: {
  glyph?: string; icon?: string; label: string; onPress: () => void; disabled?: boolean;
}) {
  const c = useColors();
  return (
    <Pressable onPress={onPress} disabled={disabled} accessibilityRole="button" accessibilityLabel={label}
      accessibilityState={{ disabled: !!disabled }} hitSlop={8}
      style={({ pressed }) => ({ width: 32, height: 32, borderRadius: 16, borderWidth: icon ? 0 : 1, borderColor: c.lineStrong,
                                 alignItems: 'center', justifyContent: 'center', backgroundColor: pressed ? c.fill : undefined })}>
      {icon ? <Icon name={icon} size={18} color={c.muted} />
        : <Text style={{ fontSize: 18, lineHeight: 20, color: disabled ? c.faint : c.ink }}>{glyph}</Text>}
    </Pressable>
  );
}

/** How much of a timer is left, as a ring. */
function Ring({ part, size, color, track }: { part: number; size: number; color: string; track: string }) {
  const r = size / 2 - 1.5;
  const len = 2 * Math.PI * r;
  return (
    <Svg width={size} height={size}>
      <Circle cx={size / 2} cy={size / 2} r={r} stroke={track} strokeWidth={2} fill="none" />
      <Circle cx={size / 2} cy={size / 2} r={r} stroke={color} strokeWidth={2} fill="none" strokeLinecap="round"
        strokeDasharray={`${Math.max(0, part) * len} ${len}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
    </Svg>
  );
}

/** A step's timer, a control of the card's own type. Idle it says how long;
 *  running it counts down with a ring of what is left; paused it can go on or
 *  be reset; done it says so in the one accent, buzzes, is announced, and
 *  starts again on a tap. Its label says what a tap will do. */
function StepTimer({ seconds, big }: { seconds: number; big?: boolean }) {
  const T = useT();
  const c = useColors();
  const [left, setLeft] = useState(seconds);
  const [running, setRunning] = useState(false);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setLeft((l) => Math.max(0, l - 1)), 1000);
    return () => clearInterval(t);
  }, [running]);
  useEffect(() => {
    if (left > 0 || !running) return;
    setRunning(false);
    void Haptics.notificationAsync(Haptics.NotificationFeedbackType.Warning).catch(() => {});
    AccessibilityInfo?.announceForAccessibility?.(T('wgTimerFinished'));
  }, [left, running]); // eslint-disable-line react-hooks/exhaustive-deps
  const state = left === 0 ? 'done' : running ? 'running' : left < seconds ? 'paused' : 'idle';
  const time = clockOf(left);
  const name = state === 'idle' ? T('wgTimerStart', { t: clockOf(seconds) })
    : state === 'running' ? T('wgTimerPause', { t: time })
      : state === 'paused' ? T('wgTimerResume', { t: time }) : T('wgTimerAgain');
  const ink = state === 'done' ? c.warn : state === 'idle' ? c.text2 : c.ink;
  const glyph = big ? 16 : 14;
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 2 }}>
      {/* Reset to the left: the pill keeps its place at the end of the line. */}
      {(state === 'paused' || state === 'done') && (
        <Pressable accessibilityRole="button" accessibilityLabel={T('wgTimerReset')} hitSlop={8}
          onPress={() => { setRunning(false); setLeft(seconds); }}
          style={({ pressed }) => ({ width: 28, height: 28, borderRadius: 14, alignItems: 'center', justifyContent: 'center',
                                     backgroundColor: pressed ? c.fill : undefined })}>
          <Icon name="refresh" size={16} color={c.muted} />
        </Pressable>
      )}
      <Pressable accessibilityRole="button" accessibilityLabel={name} testID="step-timer" hitSlop={8}
        onPress={() => { if (state === 'done') { setLeft(seconds); setRunning(true); } else setRunning(!running); }}
        style={({ pressed }) => ({
          flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: big ? 9 : 7,
          minWidth: big ? 96 : 76, height: big ? 36 : 28, paddingLeft: big ? 12 : 9, paddingRight: big ? 15 : 11, borderRadius: 999,
          // running: an ink edge, which reads on a light card where a fill alone does not
          borderWidth: state === 'running' ? 1.5 : state === 'done' ? 0 : 1, borderColor: state === 'running' ? c.ink : c.lineStrong,
          backgroundColor: state === 'done' ? c.warnBg : state === 'running' || pressed ? c.fill : undefined,
        })}>
        {state === 'running' ? <Ring part={left / seconds} size={glyph} color={c.ink} track={c.lineStrong} />
          : <Icon name={state === 'done' ? 'check' : 'play_arrow'} size={glyph} color={ink} />}
        <Text style={{ fontSize: big ? 15 : 13, fontWeight: '500', color: ink, ...NUM }}>{state === 'done' ? T('wgTimerDone') : time}</Text>
      </Pressable>
    </View>
  );
}
