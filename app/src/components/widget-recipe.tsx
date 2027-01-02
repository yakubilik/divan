import React, { useEffect, useRef, useSyncExternalStore } from 'react';
import { AccessibilityInfo, AppState, Pressable, View } from 'react-native';
import Svg, { Circle } from 'react-native-svg';
import * as Haptics from 'expo-haptics';
import { onClearRenderCaches } from '../render-cache';
import { useColors } from '../theme';
import { useT } from '../store';
import { locale, t as translate } from '../i18n';
import { Icon, Text } from './ui';
import { ImageGroup } from './media';
import { clockOf, isRemoteImage, scaled, timerIdle, timerLeft, timerPress, timerSettle, timerStatus, type StepTimer as StepTimerState } from '../widgets';
import { asImages, CardButton, Frame, HeldPicture, Muted, ShowPictures, Title, usePictures } from './widget-kit';

type Step = { text: string; timer_seconds?: number };

/** Figures that do not jump as they change: a countdown, an amount. */
const NUM = { fontVariant: ['tabular-nums' as const] };
/** One line of step text; the timer is centred on it. */
const LINE = 21;
/** A step timer's pill. */
const PILL = 28;

/** A recipe: its pictures, servings that scale every amount, the ingredients,
 *  and the steps, each with its timer at the end of its first line; "Start
 *  cooking" walks them one by one. The panel draws the same card
 *  (`web/src/components/Widget.tsx`). */
export function RecipeCard({ input, cardKey }: { input: any; cardKey?: string }) {
  const T = useT();
  const c = useColors();
  const base: number | undefined = Number.isInteger(input.servings) && input.servings > 0 ? input.servings : undefined;
  const sources: string[] = (input.images ?? []).filter((s: any) => typeof s === 'string');
  const pictures = usePictures(sources);
  const images = asImages(sources.map((src) => ({ src })), pictures.allowed);
  const held = sources.filter((src) => isRemoteImage(src) && !pictures.isAllowed(src));
  const steps: Step[] = input.steps;
  const state = useRecipeState(cardKey, base ?? 1, steps);
  const { servings, setServings, cooking, setCooking } = state;
  const timers = state;
  const timer = (i: number, big?: boolean) => (
    <StepTimer total={steps[i].timer_seconds ?? 0} state={timers.of(i)} now={timers.now} big={big}
      onPress={() => timers.press(i)} onReset={() => timers.reset(i)} />
  );
  const label = (text: string) => (
    <Text style={{ fontSize: 11, lineHeight: 16, fontWeight: '600', letterSpacing: 0.66, color: c.muted }}>{text.toLocaleUpperCase(locale())}</Text>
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
        {!!s.timer_seconds && <View style={{ flexDirection: 'row' }}>{timer(cooking, true)}</View>}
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
      {held.length > 0 && (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
          {held.map((src, i) => (
            <HeldPicture key={`${src}-${i}`} src={src} width={200} height={140} radius={12}
              onPress={() => pictures.allow(src)} />
          ))}
        </View>
      )}
      {!pictures.shown && <ShowPictures hosts={pictures.hosts} onShow={pictures.show} />}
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
          const amount = [scaled(x.amount, base, servings, locale()), x.unit].filter(Boolean).join(' ');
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
          // A step with a timer is at least as tall as its pill, and its words are
          // set down by half the difference so the first line meets the pill's middle.
          <View key={i} style={{ flexDirection: 'row', alignItems: 'flex-start', gap: 12, minHeight: s.timer_seconds ? PILL : undefined }}>
            <Text style={{ width: 20, fontSize: 13, lineHeight: LINE, fontWeight: '600', color: c.muted, paddingTop: s.timer_seconds ? (PILL - LINE) / 2 : 0, ...NUM }}>{i + 1}</Text>
            <Text style={{ flex: 1, fontSize: 14, lineHeight: LINE, paddingTop: s.timer_seconds ? (PILL - LINE) / 2 : 0 }}>{s.text}</Text>
            {!!s.timer_seconds && (
              // As tall as the pill, and the row with it, so the whole pill
              // takes the tap: Android answers no touch outside a parent.
              <View style={{ height: PILL, justifyContent: 'center' }}>
                {timer(i)}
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

interface KeptRecipe {
  servings: number;
  cooking: number | null;
  timers: Record<number, StepTimerState>;
}

const kept = new Map<string, KeptRecipe>();
const subscribers = new Set<() => void>();
let recipeVersion = 0;
let clockNow = Date.now();
let ticker: ReturnType<typeof setInterval> | null = null;
let appSub: { remove?: () => void } | null = null;
let anonSeq = 0;

function notifyRecipes() {
  recipeVersion++;
  for (const fn of subscribers) fn();
}

function subscribeRecipes(fn: () => void) {
  subscribers.add(fn);
  return () => { subscribers.delete(fn); };
}

function stopTicker() {
  if (ticker) { clearInterval(ticker); ticker = null; }
  if (appSub) { appSub.remove?.(); appSub = null; }
}

function settleRunning(now: number) {
  clockNow = now;
  let stillRunning = false;
  for (const [key, entry] of kept) {
    const ended = Object.entries(entry.timers).filter(([, s]) => s.endsAt != null && timerLeft(s, now) === 0);
    if (ended.length) {
      const nextTimers = Object.fromEntries(Object.entries(entry.timers).map(([k, s]) => [k, timerSettle(s, now)]));
      kept.set(key, { ...entry, timers: nextTimers });
      void Haptics.notificationAsync?.(Haptics.NotificationFeedbackType?.Warning)?.catch?.(() => {});
      AccessibilityInfo?.announceForAccessibility?.(
        translate('wgTimerFinishedStep', { n: ended.map(([k]) => Number(k) + 1).join(', ') }),
      );
    }
    const cur = kept.get(key);
    if (cur && Object.values(cur.timers).some((s) => s.endsAt != null)) stillRunning = true;
  }
  if (!stillRunning) stopTicker();
  notifyRecipes();
}

function ensureTicker() {
  const anyRunning = [...kept.values()].some((e) => Object.values(e.timers).some((s) => s.endsAt != null));
  if (!anyRunning) { stopTicker(); return; }
  if (!ticker) {
    ticker = setInterval(() => settleRunning(Date.now()), 250);
    (ticker as any)?.unref?.();
  }
  if (!appSub && AppState?.addEventListener) {
    appSub = AppState.addEventListener('change', (st) => { if (st === 'active') settleRunning(Date.now()); });
  }
}

/** Drop kept recipe timers and state (all of them, or one paired host's). */
export function clearRecipeState(scope?: string) {
  if (!scope) kept.clear();
  else for (const k of [...kept.keys()]) { if (k.startsWith(`${scope}:`)) kept.delete(k); }
  ensureTicker();
  notifyRecipes();
}
onClearRenderCaches(() => clearRecipeState());

/** Every step's timer, chosen servings and cooking step of one recipe, kept in
 *  module state when `cardKey` names the chat call so scrolling the list or
 *  leaving the chat neither drops a running countdown nor loses the step. */
function useRecipeState(cardKey: string | undefined, defaultServings: number, steps: Step[]) {
  const fallback = useRef('');
  if (!fallback.current) fallback.current = `anon:${++anonSeq}`;
  const key = cardKey || fallback.current;
  useSyncExternalStore(subscribeRecipes, () => recipeVersion, () => recipeVersion);
  useEffect(() => {
    if (cardKey) return;
    return () => { kept.delete(fallback.current); ensureTicker(); };
  }, [cardKey]);
  const cur = kept.get(key) ?? { servings: defaultServings, cooking: null, timers: {} };
  const now = Date.now();
  const update = (patch: Partial<KeptRecipe>) => {
    const prev = kept.get(key) ?? { servings: defaultServings, cooking: null, timers: {} };
    kept.set(key, { ...prev, ...patch });
    ensureTicker();
    notifyRecipes();
  };
  const total = (i: number) => steps[i]?.timer_seconds ?? 0;
  const of = (i: number) => cur.timers[i] ?? timerIdle(total(i));
  const press = (i: number) => {
    const at = Date.now();
    clockNow = at;
    const prev = kept.get(key) ?? { servings: defaultServings, cooking: null, timers: {} };
    update({ timers: { ...prev.timers, [i]: timerPress(prev.timers[i] ?? timerIdle(total(i)), total(i), at) } });
  };
  const reset = (i: number) => {
    const prev = kept.get(key) ?? { servings: defaultServings, cooking: null, timers: {} };
    update({ timers: { ...prev.timers, [i]: timerIdle(total(i)) } });
  };
  const setServings = (servings: number) => update({ servings });
  const setCooking = (cooking: number | null) => {
    const safe = cooking != null && (cooking < 0 || cooking >= steps.length) ? null : cooking;
    update({ cooking: safe });
  };
  return {
    servings: cur.servings,
    setServings,
    cooking: cur.cooking != null && cur.cooking < steps.length ? cur.cooking : null,
    setCooking,
    of,
    now,
    press,
    reset,
  };
}

/** A step's timer, a control of the card's own type. Idle it says how long;
 *  running it counts down with a ring of what is left; paused it can go on or
 *  be reset; done it says so in the one accent and starts again on a tap. Its
 *  label says what a tap will do. Its state is the recipe's (`useStepTimers`). */
function StepTimer({ total, state, now, onPress, onReset, big }: {
  total: number; state: StepTimerState; now: number; onPress: () => void; onReset: () => void; big?: boolean;
}) {
  const T = useT();
  const c = useColors();
  const status = timerStatus(state, total, now);
  const left = timerLeft(state, now);
  const time = clockOf(left);
  const name = status === 'idle' ? T('wgTimerStart', { t: clockOf(total) })
    : status === 'running' ? T('wgTimerPause', { t: time })
      : status === 'paused' ? T('wgTimerResume', { t: time }) : T('wgTimerAgain');
  const ink = status === 'done' ? c.warn : status === 'idle' ? c.text2 : c.ink;
  const glyph = big ? 16 : 14;
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 2 }}>
      {/* Reset to the left: the pill keeps its place at the end of the line. */}
      {(status === 'paused' || status === 'done') && (
        <Pressable accessibilityRole="button" accessibilityLabel={T('wgTimerReset')} hitSlop={8} onPress={onReset}
          style={({ pressed }) => ({ width: 28, height: 28, borderRadius: 14, alignItems: 'center', justifyContent: 'center',
                                     backgroundColor: pressed ? c.fill : undefined })}>
          <Icon name="refresh" size={16} color={c.muted} />
        </Pressable>
      )}
      <Pressable accessibilityRole="button" accessibilityLabel={name} testID="step-timer" hitSlop={8} onPress={onPress}
        style={({ pressed }) => ({
          flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: big ? 9 : 7,
          minWidth: big ? 96 : 76, height: big ? 36 : PILL, paddingLeft: big ? 12 : 9, paddingRight: big ? 15 : 11, borderRadius: 999,
          // running: an ink edge, which reads on a light card where a fill alone does not
          borderWidth: status === 'running' ? 1.5 : status === 'done' ? 0 : 1, borderColor: status === 'running' ? c.ink : c.lineStrong,
          backgroundColor: status === 'done' ? c.warnBg : status === 'running' || pressed ? c.fill : undefined,
        })}>
        {status === 'running' ? <Ring part={left / total} size={glyph} color={c.ink} track={c.lineStrong} />
          : <Icon name={status === 'done' ? 'check' : 'play_arrow'} size={glyph} color={ink} />}
        <Text style={{ fontSize: big ? 15 : 13, fontWeight: '500', color: ink, ...NUM }}>{status === 'done' ? T('wgTimerDone') : time}</Text>
      </Pressable>
    </View>
  );
}
