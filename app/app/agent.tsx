/** One agent, on the phone: who it is, what it is doing, its home chat, the
 *  routines it runs and how often it speaks up — the panel's agent sheet
 *  (`web/src/components/Roster.tsx`), making the same requests.
 *
 *  What the phone does not do is make or change an agent: there is no Edit
 *  here and no New agent anywhere (the owner's call, 5 Dec 2026). Routines
 *  are added by asking the agent in its chat, which the page says. */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useStore, useT } from '../src/store';
import { useNavGuard } from '../src/nav';
import { em, useTokens } from '../src/theme';
import { Card, ListRow, RowButton, Switch } from '../src/components/divan';
import { BackBar, Icon, Text } from '../src/components/ui';
import { AgentOrb } from '../src/components/orb';
import { alert, measure, openMenu, prompt } from '../src/components/overlay';
import { AgentLine, AgentPicture, useOpenAgent } from '../src/components/agents';
import type { Routine, RoutineRun } from '../src/protocol';
import { aboutOf, nameOf, parseQuiet, PROACTIVITY, routineLine, runningRoutines, SPEAKS, stateOf, when } from '../src/roster';

const RUN_WORD = { quiet: 'agRunQuiet', reported: 'agRunReported', failed: 'agRunFailed', running: 'agRunRunning', skipped: 'agRunSkipped' } as const;

export default function AgentPage() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const go = useNavGuard();
  const insets = useSafeAreaInsets();
  const t = useTokens();
  const T = useT();
  const r = useStore((s) => (s.residents ?? []).find((x) => x.agent_id === id));
  const conn = useStore((s) => s.conn);
  const agentCall = useStore((s) => s.agentCall);
  const open = useOpenAgent();
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [runs, setRuns] = useState<RoutineRun[]>([]);
  const [runsOpen, setRunsOpen] = useState(false);
  const speaksRef = useRef<View>(null);

  const load = useCallback(() => {
    if (!id || conn !== 'online') return;
    agentCall<{ routines: Routine[]; runs: RoutineRun[] }>('routine.list', { agent_id: id, limit: 12 })
      .then((out) => { setRoutines(out.routines ?? []); setRuns(out.runs ?? []); })
      .catch(() => { /* the roster says what it can without them */ });
  }, [id, conn, agentCall]);
  // Again whenever the roster says something moved: a routine added in its
  // chat, a run that started or ended.
  useEffect(load, [load, r?.routines, r?.presence?.state]); // eslint-disable-line react-hooks/exhaustive-deps

  const back = () => go(() => { if (router.canGoBack()) router.back(); else router.replace('/chat'); });
  const fail = (e: any) => alert(T('error'), e?.message ?? String(e));
  const act = (type: string, data: Record<string, unknown>) => agentCall(type, data).then(load, fail);

  if (!r) {
    return (
      <View style={{ flex: 1, backgroundColor: t.bg, paddingTop: insets.top }}>
        <BackBar onPress={back} />
        <Text style={{ fontSize: 14, color: t.ink3, textAlign: 'center', marginTop: 48, paddingHorizontal: 32 }}>{T('agGone')}</Text>
      </View>
    );
  }

  const name = nameOf(r);
  const st = stateOf(r);
  const lastReport = runs.find((x) => x.status === 'reported');
  const going = runningRoutines(runs);
  const quiet = parseQuiet(r.quiet_hours);
  const set = (data: Record<string, unknown>) => act('resident.set', { agent_id: r.agent_id, ...data });

  async function pickSpeaks() {
    const anchor = await measure(speaksRef);
    openMenu({
      anchor, align: 'right', width: 230,
      items: PROACTIVITY.map((p) => ({ label: T(SPEAKS[p].label), checked: r!.proactivity === p, onPress: () => void set({ proactivity: p }) })),
    });
  }

  function askQuiet() {
    prompt({
      title: T('agQuietHours'), message: T('agQuietAsk'), value: r!.quiet_hours ?? '22:00-08:00', placeholder: '22:00-08:00',
      confirm: T('save'), cancel: T('cancel'),
      submit: async (v) => {
        const q = parseQuiet(v);
        if (!q) return T('agQuietBad');
        await agentCall('resident.set', { agent_id: r!.agent_id, quiet_hours: `${q[0]}-${q[1]}` });
        load();
      },
    });
  }

  function routineMenu(x: Routine, ref: React.RefObject<View | null>) {
    void measure(ref).then((anchor) => openMenu({
      anchor, align: 'right', width: 220,
      items: [
        { label: T('agRunNow'), icon: 'play_arrow', onPress: () => void act('routine.run', { id: x.id }) },
        { label: T(x.enabled ? 'agPauseRoutine' : 'agResumeRoutine'), icon: x.enabled ? 'pause' : 'play_arrow',
          onPress: () => void act('routine.update', { id: x.id, enabled: !x.enabled }) },
        { kind: 'divider' },
        { label: T('agRemoveRoutine'), icon: 'delete', danger: true, onPress: () => alert(T('agRemoveRoutine'), T('agRemoveRoutineBody'), [
            { text: T('cancel'), style: 'cancel' },
            { text: T('remove'), style: 'destructive', onPress: () => void act('routine.remove', { id: x.id }) }]) },
      ],
    }));
  }

  function removeAgent() {
    alert(T('agRemoveTitle', { name }), T('agRemoveBody'), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('remove'), style: 'destructive', onPress: () => {
          agentCall('agent.remove_resident', { agent_id: r!.agent_id }).then(back, fail);
        } },
    ]);
  }

  return (
    <View style={{ flex: 1, backgroundColor: t.bg, paddingTop: insets.top }}>
      <BackBar onPress={back} />
      <ScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 6, paddingBottom: insets.bottom + 28, gap: 12 }}>
        {/* Who it is and what it is doing, the character in the pose that says so. */}
        <View style={{ flexDirection: 'row', gap: 16, alignItems: 'center' }}>
          <View style={{ width: 120, height: 136, borderRadius: 22, backgroundColor: t.s1, borderWidth: 1, borderColor: t.line,
                         alignItems: 'center', justifyContent: 'flex-end', overflow: 'hidden' }}>
            <AgentPicture r={r} state={st} size={128} />
          </View>
          <View style={{ flex: 1, minWidth: 0, gap: 6 }}>
            <Text numberOfLines={2} style={{ fontSize: 28, fontWeight: '600', letterSpacing: em(28, -0.02) }}>{name}</Text>
            {!!aboutOf(r, T) && <Text style={{ fontSize: 15, lineHeight: 15 * 1.4, color: t.ink2 }}>{aboutOf(r, T)}</Text>}
            <AgentLine r={r} size={14} lines={2} />
            {!!lastReport && (
              <Text mono style={{ fontSize: 12, color: t.ink3 }}>{T('agLastReport', { when: when(lastReport.ended_at, T) })}</Text>
            )}
          </View>
        </View>

        <Card inset={false}>
          <ListRow boxed first title={T('agOpenHome')} onPress={() => void open(r)}
            note={r.last ? T('agLastSaid', { what: r.last }) : T('agHomeEmpty')}
            lead={(
              <View style={{ width: 40, height: 40, borderRadius: 12, backgroundColor: t.ink, alignItems: 'center', justifyContent: 'center' }}>
                <Icon name="chat_bubble" size={20} color={t.onInk} />
              </View>
            )} />
        </Card>

        <View style={{ flexDirection: 'row', alignItems: 'baseline', gap: 8, paddingHorizontal: 4, marginTop: 6 }}>
          <Text style={{ fontSize: 12, fontWeight: '600', letterSpacing: em(12, 0.06), textTransform: 'uppercase', color: t.ink3 }}>{T('agRoutines')}</Text>
          <Text mono style={{ fontSize: 12, color: t.ink3 }}>{routines.length}</Text>
          <View style={{ flex: 1 }} />
          <Text numberOfLines={1} style={{ fontSize: 12.5, color: t.ink3, flexShrink: 1 }}>{T('agAskToAdd', { name })}</Text>
        </View>
        <Card inset={false}>
          {routines.length === 0 && (
            <Text style={{ fontSize: 13, lineHeight: 13 * 1.45, color: t.ink3, paddingVertical: 14, paddingHorizontal: 20 }}>
              {r.settling ? T('agSettling', { name }) : T('agNoRoutines', { name })}
            </Text>
          )}
          {routines.map((x, i) => (
            <RoutineRow key={x.id} x={x} first={i === 0} running={going.has(x.id)} name={name} onMenu={routineMenu} />
          ))}
          {runs.length > 0 && (
            <ListRow boxed first={routines.length === 0} title={T('agRecentRuns')} meta={String(runs.length)}
              chevron={false} right={<Icon name={runsOpen ? 'expand_more' : 'chevron_right'} size={16} color={t.ink3} />}
              onPress={() => setRunsOpen((o) => !o)} />
          )}
          {runsOpen && runs.map((x) => (
            <ListRow key={x.id} boxed title={x.title ?? '–'} note={when(x.started_at, T)} monoMeta={false}
              meta={T(RUN_WORD[x.status])} tone={x.status === 'failed' ? 'red' : x.status === 'reported' ? 'run' : undefined}
              chevron={!!x.chat_id}
              onPress={x.chat_id ? () => go(() => router.push(`/chat/${x.chat_id}`)) : undefined} />
          ))}
        </Card>

        <Card inset={false}>
          <View ref={speaksRef} collapsable={false}>
            <ListRow boxed first title={T('agSpeaksUp')} note={T(SPEAKS[r.proactivity]?.note ?? 'agSpeaksNormalNote')} noteLines={2}
              meta={T(SPEAKS[r.proactivity]?.label ?? 'agSpeaksNormal')} monoMeta={false} onPress={() => void pickSpeaks()} />
          </View>
          <ListRow boxed title={T('agQuietHours')} note={T('agQuietNote')} noteLines={2} chevron={false}
            right={(
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                {!!quiet && (
                  <RowButton label={`${quiet[0]}-${quiet[1]}`} onPress={askQuiet} />
                )}
                <Switch label={T('agQuietHours')} value={!!quiet}
                  onChange={(on) => { if (on) askQuiet(); else void set({ quiet_hours: null }); }} />
              </View>
            )} />
        </Card>

        {r.paused && <Text style={{ fontSize: 13, color: t.ink3, paddingHorizontal: 4 }}>{T('agPausedNote', { name })}</Text>}
        <View style={{ flexDirection: 'row', gap: 10 }}>
          <RowButton style={{ flex: 1, height: 48, borderRadius: 24 }} icon={r.paused ? 'play_arrow' : 'pause'}
            label={T(r.paused ? 'agResume' : 'agPause', { name })} onPress={() => void set({ paused: !r.paused })} />
          <RowButton style={{ flex: 1, height: 48, borderRadius: 24 }} face="danger" icon="delete"
            label={T('remove')} onPress={removeAgent} />
        </View>
      </ScrollView>
    </View>
  );
}

function RoutineRow({ x, first, running, name, onMenu }: {
  x: Routine; first: boolean; running: boolean; name: string;
  onMenu: (x: Routine, ref: React.RefObject<View | null>) => void;
}) {
  const t = useTokens();
  const T = useT();
  const ref = useRef<View>(null);
  return (
    <View ref={ref} collapsable={false}
      style={[{ flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 14, paddingLeft: 20, paddingRight: 12 },
              !first && { borderTopWidth: 1, borderTopColor: t.line }]}>
      <View style={{ flex: 1, minWidth: 0, gap: 3 }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          {running && <AgentOrb state="working" />}
          <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 16, fontWeight: '500', color: x.enabled ? t.ink : t.ink3 }}>{x.title}</Text>
          {x.created_by === 'self' && (
            <View style={{ backgroundColor: t.line2, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 2 }}>
              <Text style={{ fontSize: 11.5, color: t.ink2 }}>{T('agOwnIdea')}</Text>
            </View>
          )}
        </View>
        <Text numberOfLines={2} style={{ fontSize: 13, lineHeight: 13 * 1.4, color: x.fail_streak > 0 ? t.red : t.ink3 }}>
          {routineLine(x, running, name, T)}
        </Text>
      </View>
      <Pressable accessibilityRole="button" accessibilityLabel={T('agRoutineMenu', { title: x.title })} hitSlop={6}
        onPress={() => onMenu(x, ref)}
        style={({ pressed }) => [{ width: 36, height: 32, alignItems: 'center', justifyContent: 'center' }, pressed && { opacity: 0.5 }]}>
        <Icon name="more_horiz" size={20} color={t.ink3} />
      </Pressable>
    </View>
  );
}
