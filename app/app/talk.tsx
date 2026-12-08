import { useIsFocused } from '@react-navigation/native';
import React from 'react';
import { AppState, Pressable, ScrollView, StyleSheet, useWindowDimensions, View } from 'react-native';
import { Canvas, LinearGradient, RadialGradient, Rect, vec } from '@shopify/react-native-skia';
import { GlassView, isLiquidGlassAvailable } from 'expo-glass-effect';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useStore, useT } from '../src/store';
import { reach } from '../src/reach';
import { wsUrl } from '../src/ws';
import { hasLang } from '../src/lang';
import { ForceScheme, useScheme, useTokens } from '../src/theme';
import { Button } from '../src/components/divan';
import { Icon } from '../src/components/icon';
import { AgentOrb } from '../src/components/orb';
import { orbOfTalk } from '../src/orb';
import { Text } from '../src/components/text';
import type { Key } from '../src/i18n';
import { talkClock, talkMs, talkUrl, withCaption, type TalkLineOfText } from '../src/talk';
import {
  confirmTalk, onTalk, setTalkStartAllowed, setTalkMuted, setTalkSpeaker, setTalkUrl, startTalk, stopTalk, talkAvailable, TalkRing,
  type TalkNumbers, type TalkPhase,
} from '../modules/talk';

const PHASE_KEY: Record<TalkPhase, Key> = {
  connecting: 'talkConnecting', preparing: 'talkPreparing', listening: 'talkListening', hearing: 'talkHearing',
  thinking: 'talkThinking', speaking: 'talkSpeaking', reconnecting: 'talkReconnecting', ended: 'talkEnded',
};
const PENDING_KEY: Record<string, Key> = {
  send: 'talkPendingSend', start: 'talkPendingStart', approve: 'talkPendingApprove', deny: 'talkPendingDeny',
  stop: 'talkPendingStop',
};

interface Pending { verb: string; title: string; text: string; id: string }

/** The call (docs/TALK.md): talk to the computer about every chat on it, or,
 *  opened from a chat, about that one.
 *
 *  The screen is deliberately small. The audio is in the native module and
 *  does not wait for anything drawn here; this is the phase, the last lines
 *  said, what the computer proposes to do (with the same yes and no as
 *  buttons), and three controls. When the call ends it says what the phone
 *  measured: the time from the caller's last word to the first sound back. */
/** A phone's call screen is dark whatever the phone's theme: the glass
 *  buttons and the ring's light are drawn for it. */
export default function Talk() {
  return <ForceScheme scheme="dark"><Call /></ForceScheme>;
}

function Call() {
  const router = useRouter();
  const T = useT();
  const t = useTokens();
  const insets = useSafeAreaInsets();
  const params = useLocalSearchParams<{ chat?: string; lang?: string; file?: string }>();
  const chatId = typeof params.chat === 'string' && params.chat ? params.chat : null;
  const host = useStore((s) => s.host);
  const focused = useIsFocused();
  const focus = React.useRef(focused);
  focus.current = focused;
  const kick = React.useRef<() => void>(() => {});
  React.useEffect(() => { kick.current(); }, [focused]);
  const title = useStore((s) => (chatId ? s.chats[chatId]?.title : null));

  const [phase, setPhase] = React.useState<TalkPhase>('connecting');
  const [lines, setLines] = React.useState<TalkLineOfText[]>([]);
  const [pending, setPending] = React.useState<Pending | null>(null);
  const [appChat, setAppChat] = React.useState<string | null>(null);
  const [muted, setMuted] = React.useState(false);
  const [speaker, setSpeaker] = React.useState(true);
  const [numbers, setNumbers] = React.useState<TalkNumbers | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [seconds, setSeconds] = React.useState(0);
  const [round, setRound] = React.useState(0);
  const lineRef = React.useRef<number | null>(null);

  React.useEffect(() => {
    if (!host) return;
    if (!talkAvailable) { setPhase('ended'); setProblem('talkUnavailable'); return; }
    let live = true;
    setPhase('connecting'); setLines([]); setPending(null); setProblem(null); setNumbers(null); setSeconds(0);
    const began = Date.now();
    const clock = setInterval(() => live && setSeconds((Date.now() - began) / 1000), 1000);
    const address = async () => {
      const at = await reach(host);
      return talkUrl(wsUrl(at.host, at.port, host.token));
    };
    // Which line this visit's call is; until the native side says, none of
    // the events are ours. A call that is still ending must not end this one.
    let mine: number | null = null;
    const sub = onTalk((e) => {
      if (!live || mine === null || e.line !== mine) return;
      if (e.type === 'phase') {
        setPhase(e.phase);
        // The link door's local port can change while the phone is away from it.
        if (e.phase === 'reconnecting') address().then(setTalkUrl).catch(() => {});
      } else if (e.type === 'caption') {
        // Noise the computer heard and set aside is shown only when it had words in it.
        if (!e.dropped || /\p{L}{2}/u.test(e.text)) setLines((had) => withCaption(had, e));
      }
      else if (e.type === 'pending') {
        setPending(e.verb ? { verb: e.verb, title: e.title || '', text: e.text || '', id: e.id || '' } : null);
      }
      else if (e.type === 'open') setAppChat(e.chatId);
      else if (e.type === 'numbers') setNumbers(e.numbers);
      else if (e.type === 'ended') {
        setPhase('ended'); setPending(null); setNumbers(e.numbers); clearInterval(clock);
        if (e.reason === 'lost') setProblem('talkLost');
        else if (e.reason === 'error' || e.reason === 'engine' || e.reason === 'audio') setProblem(e.message || 'error');
        console.log('[talk] call ended', e.reason, JSON.stringify(e.numbers));
      }
    });
    let starting = false;
    let generation = 0;
    const eligible = () => {
      const st = useStore.getState();
      return live && focus.current && AppState.currentState === 'active' && st.ready && !st.locked && st.host?.id === host.id;
    };
    const start = () => {
      const allowed = eligible();
      setTalkStartAllowed(allowed);
      if (!allowed) { generation++; return; }
      if (starting || mine !== null) return;
      starting = true;
      const turn = generation;
      void address().then(async (url) => {
        if (!eligible() || turn !== generation) return;
        const line = await startTalk({
          url, kind: chatId ? 'chat' : 'general', chatId,
          lang: typeof params.lang === 'string' && params.lang ? params.lang : hasLang('tr') ? 'tr' : 'en',
          audioFile: __DEV__ && typeof params.file === 'string' ? params.file : null,
        });
        mine = line;
        lineRef.current = line;
        if (!live) void stopTalk(line);
      }).catch((err) => {
        if (!live || err?.code === 'cancelled') return;
        setPhase('ended');
        setProblem(err?.code === 'microphone' ? 'talkNoMic' : String(err?.message || err));
      }).finally(() => {
        starting = false;
        if (live && turn !== generation && eligible()) start();
      });
    };
    kick.current = start;
    const off = useStore.subscribe(start);
    const app = AppState.addEventListener('change', start);
    start();
    return () => {
      live = false;
      kick.current = () => {};
      off(); app.remove(); setTalkStartAllowed(false);
      clearInterval(clock);
      sub.remove();
      if (mine !== null) void stopTalk(mine);
    };
    // One call per visit; `round` starts another.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [host?.id, chatId, round]);

  const close = () => {
    if (router.canGoBack()) router.back();
    else router.replace('/chat');
  };
  const ended = phase === 'ended';
  /** A problem is one of this screen's own strings, or the computer's words as they came. */
  const say = (k: string) => (/^talk[A-Z]\w+$/.test(k) ? T(k as Key) : k);
  const scheme = useScheme();
  // Below iOS 17 there is no ring: what the call is doing, as the orb that is
  // the subject. Hearing you is `listening`, thinking `solving`, getting the
  // line back `connecting`.
  const orb = orbOfTalk(phase);

  return (
    <View style={{ flex: 1, backgroundColor: t.bg, paddingTop: insets.top + 18, paddingBottom: insets.bottom + 18,
                   paddingHorizontal: 22 }}>
      <Backdrop />
      <View style={{ flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between' }}>
        <Text style={{ fontSize: 22, fontWeight: '600', color: t.ink, flexShrink: 1 }} numberOfLines={1}>
          {chatId ? title || T('talkTitleChat') : T('talkTitle')}
        </Text>
        <Text mono style={{ fontSize: 13, color: t.ink3 }}>{talkClock(seconds)}</Text>
      </View>
      <Text style={{ fontSize: 14, color: t.ink3, marginTop: 4 }}>{host?.name ?? ''}</Text>

      <View style={{ height: 190, alignItems: 'center', justifyContent: 'center' }}>
        {TalkRing ? (
          <TalkRing phase={phase} dark={scheme === 'dark'} style={{ width: 190, height: 190, opacity: ended ? 0.35 : 1 }} />
        ) : orb ? <AgentOrb state={orb} size={64} label={T(PHASE_KEY[phase])} />
          : <View style={{ width: 64, height: 64, borderRadius: 32, backgroundColor: t.s2 }} />}
      </View>
      <Text style={{ fontSize: 15, fontWeight: '500', color: t.ink2, textAlign: 'center' }}>
        {T(PHASE_KEY[phase])}
      </Text>
      {problem ? (
        <Text style={{ fontSize: 14, color: t.red, textAlign: 'center', marginTop: 8 }}>{say(problem)}</Text>
      ) : null}

      <ScrollView style={{ flex: 1, marginTop: 18 }} contentContainerStyle={{ gap: 10, justifyContent: 'flex-end', flexGrow: 1 }}>
        {lines.map((l, i) => (
          <View key={i} style={{ alignSelf: l.who === 'you' ? 'flex-end' : 'flex-start', maxWidth: '88%' }}>
            <Text style={{ fontSize: 16, lineHeight: 22, color: l.dropped ? t.ink3 : l.who === 'you' ? t.ink2 : t.ink,
                           textAlign: l.who === 'you' ? 'right' : 'left', opacity: i < lines.length - 3 ? 0.55 : 1 }}>
              {l.text}
            </Text>
            {l.dropped ? (
              <Text mono style={{ fontSize: 11, color: t.ink3, textAlign: 'right' }}>{T('talkNotHeard')}</Text>
            ) : null}
          </View>
        ))}
      </ScrollView>

      {pending ? (
        <View style={{ backgroundColor: t.amberBg, borderRadius: 16, padding: 14, gap: 8, marginTop: 12 }}>
          <Text style={{ fontSize: 13, fontWeight: '600', color: t.amber }}>
            {T(PENDING_KEY[pending.verb] ?? 'talkPendingSend', { title: pending.title })}
          </Text>
          {pending.text ? <Text style={{ fontSize: 16, lineHeight: 22, color: t.ink }}>{pending.text}</Text> : null}
          <Text style={{ fontSize: 12, color: t.ink3 }}>{T('talkPendingHint')}</Text>
          <View style={{ flexDirection: 'row', gap: 10 }}>
            <Button label={T('talkYes')} face="amber" onPress={() => confirmTalk(true, pending.id)} style={{ flex: 1 }} />
            <Button label={T('talkNo')} face="outline" onPress={() => confirmTalk(false, pending.id)} style={{ flex: 1 }} />
          </View>
        </View>
      ) : null}
      {appChat && !pending ? (
        <View style={{ backgroundColor: t.s1, borderRadius: 16, padding: 14, gap: 8, marginTop: 12 }}>
          <Text style={{ fontSize: 14, color: t.ink2 }}>{T('talkAppOnly')}</Text>
          <Button label={T('talkOpenApp')} face="ink"
            onPress={() => { const id = appChat; setAppChat(null); router.replace(`/chat/${id}`); }} />
        </View>
      ) : null}

      {numbers && numbers.turns > 0 ? (
        <Text mono style={{ fontSize: 11, color: t.ink3, textAlign: 'center', marginTop: 12 }}>
          {T('talkNumbers', { median: talkMs(numbers.msMedian), turns: numbers.turns })}
        </Text>
      ) : null}

      {ended ? (
        <View style={{ flexDirection: 'row', gap: 10, marginTop: 14 }}>
          <Button label={T('talkAgain')} face="outline" tall onPress={() => setRound((n) => n + 1)} style={{ flex: 1 }} />
          <Button label={T('talkClose')} face="ink" tall onPress={close} style={{ flex: 1 }} />
        </View>
      ) : (
        <View style={{ flexDirection: 'row', justifyContent: 'space-evenly', marginTop: 18, marginBottom: 22 }}>
          <CallButton icon="volume_up" label={T('talkSpeaker')} on={speaker}
            onPress={() => { setTalkSpeaker(!speaker); setSpeaker(!speaker); }} />
          <CallButton icon="call_end" label={T('talkEnd')} end onPress={() => void stopTalk(lineRef.current)} />
          <CallButton icon="mic_off" label={T('talkMute')} on={muted}
            onPress={() => { setTalkMuted(!muted); setMuted(!muted); }} />
        </View>
      )}
    </View>
  );
}

/** The call's ground: deep blue, lighter toward the top corners, as a
 *  phone's call screen is. Glass over flat black shows nothing. */
function Backdrop() {
  const { width: w, height: h } = useWindowDimensions();
  return (
    <Canvas style={StyleSheet.absoluteFill} pointerEvents="none">
      <Rect x={0} y={0} width={w} height={h}>
        <LinearGradient start={vec(0, 0)} end={vec(0, h)} colors={['#3a4a66', '#1c2944', '#121a2e']} positions={[0, 0.45, 1]} />
      </Rect>
      <Rect x={0} y={0} width={w} height={h}>
        <RadialGradient c={vec(0, 0)} r={w * 0.9} colors={['rgba(170,182,200,0.38)', 'rgba(170,182,200,0)']} />
      </Rect>
      <Rect x={0} y={0} width={w} height={h}>
        <RadialGradient c={vec(w, h * 0.2)} r={w * 0.8} colors={['rgba(170,182,200,0.28)', 'rgba(170,182,200,0)']} />
      </Rect>
    </Canvas>
  );
}

/** The hang-up red, glass-tinted, as on a phone's call screen. */
const HANG_UP = '#e8352b';
/** Liquid Glass is iOS 26 and later; below it, a translucent circle. */
const GLASS = isLiquidGlassAvailable();

/** One of the call's three round buttons, as a phone's call screen draws
 *  them: a circle of glass, tinted light while its switch is on, or the red
 *  hang-up glass, with its name underneath. */
function CallButton({ icon, label, on, end, onPress }: {
  icon: string; label: string; on?: boolean; end?: boolean; onPress: () => void;
}) {
  const tint = end ? HANG_UP : on ? 'rgba(255,255,255,0.5)' : undefined;
  const circle = { width: 68, height: 68, borderRadius: 34, alignItems: 'center', justifyContent: 'center' } as const;
  const glyph = <Icon name={icon} size={end ? 32 : 30} weight={400} color="#ffffff" />;
  return (
    <Pressable onPress={onPress} accessibilityRole={end ? 'button' : 'switch'} accessibilityLabel={label}
      accessibilityState={end ? undefined : { checked: !!on }}
      style={({ pressed }) => ({ alignItems: 'center', gap: 8, width: 96, opacity: pressed && !GLASS ? 0.7 : 1 })}>
      {GLASS ? (
        <GlassView isInteractive glassEffectStyle="regular" colorScheme="dark" tintColor={tint} style={circle}>{glyph}</GlassView>
      ) : (
        <View style={[circle, { borderWidth: 1, borderColor: 'rgba(255,255,255,0.25)',
                                backgroundColor: end ? HANG_UP : on ? 'rgba(255,255,255,0.35)' : 'rgba(255,255,255,0.10)' }]}>{glyph}</View>
      )}
      <Text style={{ fontSize: 14, color: '#ffffff' }}>{label}</Text>
    </Pressable>
  );
}
