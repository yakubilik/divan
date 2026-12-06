/** A computer's resident agents on the phone (docs/RESIDENTS.md): the strip
 *  under the computer card on the chat list, and the picture of one agent
 *  wherever it is drawn. The panel's `web/src/components/Roster.tsx` is the
 *  same roster at a desk.
 *
 *  The pictures are the daemon's (`agent.looks`, docs/AGENT-ART.md), fetched
 *  with the token in a header (`agentArt`). No agent is made or changed here:
 *  the phone opens them, answers them and runs, pauses or removes what they do.
 */
import React, { useMemo } from 'react';
import { Image, Pressable, ScrollView, View, type StyleProp, type ViewStyle } from 'react-native';
import Svg, { Path } from 'react-native-svg';
import { useRouter } from 'expo-router';
import { agentArt, useStore, useT } from '../store';
import { useNavGuard } from '../nav';
import { em, useTokens } from '../theme';
import type { PresenceState, Resident } from '../protocol';
import { busy, lineOf, lookOf, nameOf, opensAt, originLabel, rosterOrder, spriteFile, stateOf } from '../roster';
import { alert } from './overlay';
import { Text } from './ui';
import { AgentOrb } from './orb';

const NOBODY: Resident[] = [];

/** One picture of an agent: its head for a list, or the whole figure in the
 *  pose its state is drawn in. A blank well until the computer has sent it. */
export function AgentPicture({ r, state, head, size, style }: {
  r: Pick<Resident, 'character'>; state: PresenceState; head?: boolean;
  /** The height; a figure is three quarters of it wide, a head is square. */
  size: number; style?: StyleProp<ViewStyle>;
}) {
  const t = useTokens();
  const looks = useStore((s) => s.looks);
  const host = useStore((s) => s.host);
  const look = lookOf(looks?.looks, r.character);
  const name = head ? look?.head : spriteFile(look, state);
  // Read again when the pack's version or the computer changes, not on every render.
  const source = useMemo(() => agentArt(name), [name, looks?.version, host?.token]); // eslint-disable-line react-hooks/exhaustive-deps
  const width = head ? size : (size * 3) / 4;
  return (
    <View style={[{ width, height: size, borderRadius: head ? size * 0.28 : 0, overflow: 'hidden',
                    backgroundColor: head ? t.s2 : 'transparent', opacity: state === 'paused' ? 0.5 : 1 }, style]}>
      {!!source && <Image source={source} accessibilityIgnoresInvertColors resizeMode="contain" style={{ width, height: size }} />}
    </View>
  );
}

/** The mark on a head: `?` when it waits on you, a light for news or a failure. */
export function AgentMark({ state }: { state: PresenceState }) {
  const t = useTokens();
  const ring = { position: 'absolute' as const, top: -3, right: -3, borderWidth: 2, borderColor: t.s1 };
  if (state === 'news' || state === 'failed') {
    return <View style={[ring, { width: 12, height: 12, borderRadius: 6, backgroundColor: state === 'news' ? t.run : t.red }]} />;
  }
  if (state !== 'needs_you') return null;
  return (
    <View style={[ring, { minWidth: 18, height: 18, borderRadius: 9, backgroundColor: t.amber, alignItems: 'center', justifyContent: 'center' }]}>
      <Text style={{ fontSize: 11, fontWeight: '700', color: t.onAmber }}>?</Text>
    </View>
  );
}

/** The label over a message an agent sent on its own, as the panel's
 *  timeline draws it: a clock, then `<routine> · on its own` (or `did not run`,
 *  in red). Nothing for an ordinary answer. */
export function OriginLabel({ origin }: { origin: { kind?: string; title?: string; status?: string } | null | undefined }) {
  const t = useTokens();
  const T = useT();
  const said = originLabel(origin, T);
  if (!said) return null;
  const color = origin?.status === 'failed' ? t.red : t.ink3;
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
      {/* A clock face and its hands, drawn rather than taken from the icon set
          (which has none). */}
      <Svg width={13} height={13} viewBox="0 0 24 24">
        <Path d="M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18zm0 2a7 7 0 1 1 0 14a7 7 0 1 1 0-14zm-1 2v6l5 3l1-1.6l-4-2.4V7z" fill={color} />
      </Svg>
      <Text style={{ fontSize: 12.5, color }}>{said}</Text>
    </View>
  );
}

/** The line under a name, with an orb in front of it while the agent works:
 *  `solving` while it thinks, `working` while it runs tools. */
export function AgentLine({ r, size = 13, lines = 1 }: { r: Resident; size?: number; lines?: number }) {
  const t = useTokens();
  const T = useT();
  const st = stateOf(r);
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, minWidth: 0 }}>
      {busy(st) && <AgentOrb state={st === 'thinking' ? 'solving' : 'working'} />}
      <Text numberOfLines={lines} style={{ flexShrink: 1, fontSize: size, lineHeight: size * 1.35,
        color: st === 'needs_you' ? t.amber : st === 'failed' ? t.red : t.ink3,
        fontWeight: st === 'needs_you' ? '600' : '400' }}>{lineOf(r, T)}</Text>
    </View>
  );
}

/** Opening an agent: its home chat, at the question it is waiting on or the
 *  news it brought, made on the computer if it has none yet. */
export function useOpenAgent() {
  const router = useRouter();
  const go = useNavGuard();
  const T = useT();
  const residentHome = useStore((s) => s.residentHome);
  return async (r: Resident) => {
    const at = opensAt(r, r.home_chat_id ? useStore.getState().chats?.[r.home_chat_id] : undefined);
    let id = r.home_chat_id;
    if (!id) {
      try { id = await residentHome(r.agent_id); } catch (e: any) { alert(T('couldNotOpen'), e?.message ?? String(e)); return; }
    }
    go(() => router.push({ pathname: '/chat/[id]', params: { id: id!, ...(at ?? {}) } }));
  };
}

/** The roster under the computer card: every agent as a card in a row, worst
 *  news first, the way the panel stands them. Nothing when there are none. */
export function AgentStrip({ style }: { style?: StyleProp<ViewStyle> }) {
  const t = useTokens();
  const T = useT();
  const router = useRouter();
  const go = useNavGuard();
  const residents = useStore((s) => s.residents) ?? NOBODY;
  const open = useOpenAgent();
  const ordered = useMemo(() => rosterOrder(residents), [residents]);
  // Drawn while connecting too, from the phone's copy of the roster: the
  // list hides the agents' home chats, so a strip waiting for the socket
  // showed a home chat as a pinned chat first and then swapped it out.
  if (!ordered.length) return null;
  const waiting = ordered.filter((r) => stateOf(r) === 'needs_you').length;
  return (
    <View style={style}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 20, paddingBottom: 8 }}>
        <Text style={{ fontSize: 12, fontWeight: '600', letterSpacing: em(12, 0.06), textTransform: 'uppercase', color: t.ink3 }}>{T('agAgents')}</Text>
        <Text mono style={{ fontSize: 12, fontWeight: '500', color: t.ink3 }}>{ordered.length}</Text>
        {waiting > 0 && (
          <View accessibilityLabel={T('agWaitingCount', { n: waiting })}
            style={{ backgroundColor: t.amber, borderRadius: 999, paddingHorizontal: 7, paddingVertical: 1 }}>
            <Text style={{ fontSize: 11.5, fontWeight: '700', color: t.onAmber }}>? {waiting}</Text>
          </View>
        )}
      </View>
      <ScrollView horizontal showsHorizontalScrollIndicator={false}
        contentContainerStyle={{ paddingHorizontal: 16, gap: 10 }}>
        {ordered.map((r) => {
          const st = stateOf(r);
          return (
            <Pressable key={r.agent_id} accessibilityRole="button" accessibilityLabel={nameOf(r)}
              onPress={() => void open(r)}
              onLongPress={() => go(() => router.push({ pathname: '/agent', params: { id: r.agent_id } }))}
              style={({ pressed }) => [{ width: 200, gap: 8, paddingVertical: 11, paddingHorizontal: 12, borderRadius: 16,
                backgroundColor: t.s1, borderWidth: st === 'needs_you' ? 1.5 : 1,
                borderColor: st === 'needs_you' ? t.amberRing : t.line }, pressed && { opacity: 0.6 }]}>
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                <View>
                  <AgentPicture r={r} state={st} head size={36} />
                  <AgentMark state={st} />
                </View>
                <Text numberOfLines={1} style={{ flex: 1, fontSize: 16, fontWeight: '600' }}>{nameOf(r)}</Text>
              </View>
              <AgentLine r={r} />
            </Pressable>
          );
        })}
      </ScrollView>
    </View>
  );
}
