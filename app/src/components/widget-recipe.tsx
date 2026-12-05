import React, { useEffect, useState } from 'react';
import { Pressable, View } from 'react-native';
import * as Haptics from 'expo-haptics';
import { useColors } from '../theme';
import { useT } from '../store';
import { Icon, Text } from './ui';
import { ImageGroup } from './media';
import { clockOf, scaled } from '../widgets';
import { asImages, CardButton, Frame, Muted, Title } from './widget-kit';

type Step = { text: string; timer_seconds?: number };

/** A recipe: its pictures, servings that scale every amount, the ingredients,
 *  and the steps, each with its timer; "Start cooking" walks them one by one. */
export function RecipeCard({ input }: { input: any }) {
  const T = useT();
  const c = useColors();
  const base: number | undefined = Number.isInteger(input.servings) && input.servings > 0 ? input.servings : undefined;
  const [servings, setServings] = useState(base ?? 1);
  const [cooking, setCooking] = useState<number | null>(null);
  const images = asImages((input.images ?? []).filter((s: any) => typeof s === 'string').map((src: string) => ({ src })));
  const steps: Step[] = input.steps;
  if (cooking != null) {
    const s = steps[cooking];
    return (
      <Frame gap={14}>
        <Muted size={12}>{`${input.title} · ${T('wgStepOf', { n: cooking + 1, total: steps.length })}`}</Muted>
        <Text style={{ fontSize: 18, lineHeight: 26 }}>{s.text}</Text>
        {!!s.timer_seconds && <StepTimer key={cooking} seconds={s.timer_seconds} />}
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <CardButton title={T('wgBack')} disabled={cooking === 0} onPress={() => setCooking(cooking - 1)} />
          {cooking < steps.length - 1
            ? <CardButton primary title={T('wgNext')} onPress={() => setCooking(cooking + 1)} />
            : <CardButton primary title={T('wgDone')} onPress={() => setCooking(null)} />}
        </View>
      </Frame>
    );
  }
  return (
    <Frame gap={12}>
      {images.length > 0 && <ImageGroup items={images} align="left" />}
      <View style={{ gap: 4 }}>
        <Title size={18}>{input.title}</Title>
        {!!input.description && <Muted>{input.description}</Muted>}
        {!!input.time && <Muted size={12}>{input.time}</Muted>}
      </View>
      {base != null && (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
          <Text style={{ fontSize: 14, flex: 1 }}>{T('wgServings')}</Text>
          <Stepper label="−" onPress={() => setServings(Math.max(1, servings - 1))} disabled={servings <= 1} />
          <Text style={{ fontSize: 15, fontWeight: '600', minWidth: 22, textAlign: 'center' }}>{servings}</Text>
          <Stepper label="+" onPress={() => setServings(servings + 1)} />
        </View>
      )}
      <View style={{ gap: 2 }}>
        <Text style={{ fontSize: 12, fontWeight: '700', letterSpacing: 0.6, color: c.muted }}>{T('wgIngredients').toUpperCase()}</Text>
        {input.ingredients.map((x: any, i: number) => {
          const amount = [scaled(x.amount, base, servings), x.unit].filter(Boolean).join(' ');
          return (
            <View key={i} style={{ flexDirection: 'row', gap: 10, paddingVertical: 6, borderBottomWidth: 1, borderBottomColor: c.line }}>
              <Text style={{ fontSize: 14, fontWeight: '600', minWidth: 64 }}>{amount}</Text>
              <Text style={{ fontSize: 14, flex: 1 }}>{x.name}</Text>
            </View>
          );
        })}
      </View>
      <View style={{ gap: 10 }}>
        <Text style={{ fontSize: 12, fontWeight: '700', letterSpacing: 0.6, color: c.muted }}>{T('wgSteps').toUpperCase()}</Text>
        {steps.map((s, i) => (
          <View key={i} style={{ flexDirection: 'row', gap: 10 }}>
            <Text style={{ fontSize: 14, fontWeight: '700', width: 18, color: c.muted }}>{i + 1}</Text>
            <View style={{ flex: 1, gap: 6, alignItems: 'flex-start' }}>
              <Text style={{ fontSize: 14, lineHeight: 20 }}>{s.text}</Text>
              {!!s.timer_seconds && <StepTimer seconds={s.timer_seconds} />}
            </View>
          </View>
        ))}
      </View>
      <CardButton primary title={T('wgStartCooking')} onPress={() => setCooking(0)} />
    </Frame>
  );
}

function Stepper({ label, onPress, disabled }: { label: string; onPress: () => void; disabled?: boolean }) {
  const c = useColors();
  return (
    <Pressable onPress={onPress} disabled={disabled} accessibilityRole="button" hitSlop={6}
      style={{ width: 30, height: 30, borderRadius: 15, borderWidth: 1, borderColor: c.lineStrong,
               alignItems: 'center', justifyContent: 'center', opacity: disabled ? 0.4 : 1 }}>
      <Text style={{ fontSize: 17, lineHeight: 20 }}>{label}</Text>
    </Pressable>
  );
}

/** A step's timer: tap to start, tap to pause, a buzz at zero, tap to start over. */
function StepTimer({ seconds }: { seconds: number }) {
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
  }, [left, running]);
  const over = left === 0;
  return (
    <Pressable accessibilityRole="button" testID="step-timer"
      onPress={() => { if (over) setLeft(seconds); setRunning(!running && !over); }}
      style={{ flexDirection: 'row', alignItems: 'center', gap: 5, paddingVertical: 4, paddingHorizontal: 10,
               borderRadius: 999, backgroundColor: running ? c.ink : over ? c.warnBg : c.fill }}>
      <Icon name={over ? 'refresh' : running ? 'pause' : 'play_arrow'} size={14} color={running ? c.onInk : c.ink} />
      <Text mono style={{ fontSize: 12, color: running ? c.onInk : c.ink }}>{clockOf(left)}</Text>
    </Pressable>
  );
}
