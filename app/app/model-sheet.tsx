import { modelEffort, modelEfforts, modelRows } from '../src/model-settings';
import { newChatsNow, withDefault } from '../src/compose';
import { launchHostId } from '../src/launch';
import React, { useEffect, useState } from 'react';
import { permissionFor } from '../src/permissions';
import { ScrollView, View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { DEFAULT_PERM, useStore, useT } from '../src/store';
import { useTokens } from '../src/theme';
import { Group, ListRow, RowButton, SectionHeader, Segments, Sheet, useSheet } from '../src/components/divan';
import { Icon } from '../src/components/icon';
import { Text } from '../src/components/text';
import { alert, measure, openMenu } from '../src/components/overlay';
import { ModelGroups, modelMenuItems, tilde } from '../src/components/pickers';
import { planName } from '../src/components/limits';
import type { CliAccount, Provider, ProviderDefaults } from '../src/protocol';
import { PROVIDERS, TOOL_NAMES } from '../src/protocol';

/** Which tool runs a turn, under which model, at what effort and with what it
 *  is allowed to do. With `id` it edits that chat and applies immediately;
 *  without it (`defaults=1`) it is Settings' `new chats` sheet: what every new
 *  chat starts with (approved mockup m2, 8 Dec 2026).
 *
 *  Drawn out of the design system's parts: the drawer's head from Web15 W12 over
 *  a page of W18's cards, and the two settings that are a choice between three
 *  words — effort, permission mode — as the segmented control W18 draws for
 *  exactly that. The tool is chosen with its model: every tool's models are
 *  listed, a card each, as the panel lists them (`ModelGroups`). */
export default function ModelSheet() {
  const router = useRouter();
  const T = useT();
  const { id, defaults } = useLocalSearchParams<{ id?: string; defaults?: string }>();
  // For a chat it stands tall, with room for the account list; for the
  // defaults it stops lower down, over the settings it came from.
  const forDefaults = defaults === '1' || !id;
  const chat = useStore((s) => (id ? s.chats[id] : undefined));
  if (forDefaults) {
    return <Sheet title={T('ncSheetTitle')} top={128} onClose={() => router.back()}><NewChats /></Sheet>;
  }
  // With no chat to set anything on, the tall panel came up empty: nothing to
  // read, nothing to tap, and a scrim reduced to one hairline at the top, so
  // the only way out was to know to drag it. Say what happened, at the size of
  // saying it.
  if (!chat) {
    return <Sheet title={T('modelTitle')} note={T('modelNoChat')} onClose={() => router.back()}><Gone /></Sheet>;
  }
  return (
    <Sheet title={T('modelTitle')} note={T('appliesNowShort')} top={8} onClose={() => router.back()}>
      <Body />
    </Sheet>
  );
}

function Gone() {
  const insets = useSafeAreaInsets();
  const T = useT();
  const { close } = useSheet();
  return (
    <View style={{ paddingTop: 16, paddingHorizontal: 20, paddingBottom: insets.bottom + 18,
                   alignItems: 'flex-start' }}>
      <RowButton label={T('close')} onPress={() => close()} />
    </View>
  );
}

function Body() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const T = useT();
  const t = useTokens();
  const { close } = useSheet();
  const { id } = useLocalSearchParams<{ id: string }>();
  const chat = useStore((s) => (id ? s.chats[id] : undefined));
  const catalog = useStore((s) => s.catalog);
  const defaults = useStore((s) => s.defaults);
  const hostInfo = useStore((s) => s.hostInfo);
  const updateChat = useStore((s) => s.updateChat);
  const setDefaults = useStore((s) => s.setDefaults);
  const prefs = useStore((s) => s.prefs);
  const authenticate = useStore((s) => s.authenticate);
  const accounts = useStore((s) => s.accounts);
  const loadAccounts = useStore((s) => s.loadAccounts);
  const host = useStore((s) => s.host);
  const agentMarks = useStore((s) => s.agentMarks);
  const accountsLoaded = useStore((s) => s.accountsLoaded);
  // Offline the sheet is for reading: a choice made now could not be saved.
  const conn = useStore((s) => s.conn);
  useEffect(() => { void loadAccounts({ recent: true }).catch(() => {}); }, [loadAccounts]);

  const initial = { provider: chat?.provider ?? 'claude', model: chat?.model ?? '', effort: chat?.effort ?? null, perm: chat?.perm_mode ?? DEFAULT_PERM };
  const [provider, setProvider] = useState<Provider>(initial.provider);
  const [model, setModel] = useState(initial.model);
  const [effort, setEffort] = useState<string | null>(initial.effort);
  const [perm, setPerm] = useState(initial.perm);
  const cat = catalog?.[provider] ?? null;
  // A model can name its own efforts (Codex does); one that names none has no
  // effort setting at all, and the control is not offered. A daemon older than
  // this app sends no per-model list, so fall back to the provider's rather
  // than letting the control vanish against an older computer.
  const efforts = modelEfforts(cat, model);
  // Only a sign-in that is actually signed in can run a turn, so only those are
  // listed — the computer's own login included, when it is signed in.
  const accountsFor = accounts.filter((a) => a.provider === provider && a.logged_in);

  function onAccount(accountId: string | null) {
    if (!online) return;
    updateChat(id!, { account_id: accountId } as any).catch((e) => alert(T('couldNotSave'), e.message));
  }

  function remember(p: Provider, d: ProviderDefaults) {
    const current = useStore.getState().defaults;
    void setDefaults({ provider: p, model: d.model, effort: d.effort ?? 'high', perm_mode: d.perm_mode, byProvider: { ...(current.byProvider ?? {}), [p]: { ...current.byProvider?.[p], ...d } } });
  }
  /** A choice is shown at once and kept only once the chat has taken it: the
   *  defaults for new chats learn it then, and a refusal puts the sheet back
   *  to what the chat is on. */
  function apply(next: Partial<{ provider: Provider; model: string; effort: string | null; perm_mode: string }>) {
    const p = { provider, model, effort, perm_mode: perm, ...next };
    updateChat(id!, p).then(() => {
      remember(p.provider, { model: p.model, effort: p.effort, perm_mode: p.perm_mode });
    }, (e) => {
      const now = useStore.getState().chats[id!];
      if (now) {
        setProvider(now.provider); setModel(now.model); setEffort(now.effort ?? null); setPerm(now.perm_mode ?? DEFAULT_PERM);
      }
      alert(T('couldNotSave'), e.message);
    });
  }

  /** A model of another tool switches the tool, with the effort and mode last
   *  used with it (or the catalog's own). */
  function onProvider(pv: Provider, m: string) {
    if (!online) return;
    const cc = catalog?.[pv];
    if (!cc) return;
    const last = defaults.byProvider?.[pv];
    const e = modelEffort(cc, m, last?.effort);
    const pm = permissionFor(pv, cc, defaults);
    setProvider(pv); setModel(m); setEffort(e); setPerm(pm);
    apply({ provider: pv, model: m, effort: e, perm_mode: pm });
  }
  const onModel = (m: string) => {
    if (!online) return;
    const e = modelEffort(cat, m, effort);
    setModel(m); setEffort(e); apply({ model: m, effort: e });
  };
  const onEffort = (e: string) => { if (online) { setEffort(e); apply({ effort: e }); } };
  const authAvailable = useStore((s) => s.authAvailable);
  async function onPerm(p: string) {
    if (!online) return;
    if (p === 'bypass' && prefs.faceIdBypass) { const ok = await authenticate(T('bypassAuth')); if (!ok) return; }
    setPerm(p); apply({ perm_mode: p });
  }
  // Deleted from another device while this was open: get out of the way rather
  // than sit there editing a chat that is gone.
  useEffect(() => { if (!chat) close(); }, [chat]); // eslint-disable-line react-hooks/exhaustive-deps

  const online = conn === 'online';
  // The chat names the sign-in it runs on by its real id, the computer's own
  // included, once one has been chosen; a chat that never chose one is on the
  // computer's own.
  const onAccountRow = (a: CliAccount) => (chat?.account_id ? a.id === chat.account_id : a.is_default);
  const mark = (on: boolean) => (on ? <Icon name="check" size={18} color={t.ink} /> : undefined);
  return (
    <ScrollView bounces={false} contentContainerStyle={{ paddingTop: 14, paddingHorizontal: 16,
                                                         paddingBottom: insets.bottom + 10, gap: 14 }}>
      {/* What the chat header used to carry: who answers, on which computer,
          in which folder, on which plan. The header now holds only the title. */}
      {chat && (
        <Group>
          {!!chat.agent_id && agentMarks?.[chat.agent_id] && (
            <ListRow first boxed chevron={false} title={T('ncAgent')} monoMeta={false}
              meta={`${agentMarks[chat.agent_id].glyph} ${agentMarks[chat.agent_id].label}`} />
          )}
          <ListRow first={!chat.agent_id || !agentMarks?.[chat.agent_id]} boxed chevron={false} title={T('computer')}
            meta={hostInfo?.name?.replace('.local', '') || host?.name || null} />
          <ListRow boxed chevron={false} title={T('folder')} note={tilde(chat.cwd)} noteMono />
          {accountsLoaded && (
            <ListRow boxed chevron={false} title={T('accountFor')} monoMeta={false}
              meta={planName(accounts.find((a) => a.id === (chat.account_id || `default-${chat.provider}`)), chat.provider)} />
          )}
        </Group>
      )}
      <View pointerEvents={online ? 'auto' : 'none'} style={{ gap: 14, opacity: online ? 1 : 0.45 }}>
      {/* Every tool's models, each tool a card: a model of another one moves
          the chat to that tool. */}
      <View style={{ gap: 6 }}>
        <SectionHeader kind="mark" title={T('model')} style={{ paddingHorizontal: 4 }} />
        {/* A tool none of the groups is for (the demo's) is drawn on its own. */}
        <ModelGroups catalog={catalog} chosen={{ provider, model }}
          only={PROVIDERS.includes(provider) ? undefined : provider}
          onPick={(pv, m) => (pv === provider ? onModel(m) : onProvider(pv, m))} />
      </View>
      {cat && (
        <>
          {efforts.length > 0 && (
            <View style={{ gap: 6 }}>
              <SectionHeader kind="mark" title={T('effort')} style={{ paddingHorizontal: 4 }} />
              <Segments value={effort} onChange={onEffort}
                segments={efforts.map((e) => ({ key: e, label: e === 'medium' ? 'med' : e }))} />
            </View>
          )}
          {accountsFor.length > 1 && (
            <Group label={T('accountFor')}>
              {accountsFor.map((a, i) => {
                const key = a.is_default ? '' : a.id;
                return (
                  <ListRow key={a.id} first={i === 0} boxed chevron={false}
                    title={a.is_default ? T('useDefaultAccount') : a.label}
                    note={a.logged_in ? a.detail : T('notSignedIn')}
                    onPress={a.logged_in || a.is_default ? () => onAccount(key || null) : undefined}
                    right={mark(onAccountRow(a))} />
                );
              })}
            </Group>
          )}
          <View style={{ gap: 6 }}>
            <SectionHeader kind="mark" title={T('permMode')} style={{ paddingHorizontal: 4 }} />
            <Segments value={perm} onChange={(p) => void onPerm(p)}
              segments={cat.perm_modes.map((p) => ({ key: p, label: p }))} />
            {prefs.faceIdBypass && cat.perm_modes.includes('bypass') && (
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 4 }}>
                <Icon name="face" size={15} color={t.ink3} />
                <Text style={{ fontSize: 12, color: t.ink3 }}>{T(authAvailable ? 'faceIdForBypass' : 'deviceAuthUnavailable')}</Text>
              </View>
            )}
          </View>
        </>
      )}
      </View>
      <ListRow first title={T('moreSettings')}
        onPress={() => close(() => router.push({ pathname: '/chat-settings', params: { id } }))} />
    </ScrollView>
  );
}

/** Settings' `new chats` sheet: the tool, the sign-in, the model and the
 *  permissions every new chat starts with, each saved the moment it is
 *  changed, through the same `setDefaults` the old rows of Settings used. The
 *  computer a chat opens on at launch is here too, where there is a choice. */
function NewChats() {
  const insets = useSafeAreaInsets();
  const T = useT();
  const t = useTokens();
  const catalog = useStore((s) => s.catalog);
  const defaults = useStore((s) => s.defaults);
  const accounts = useStore((s) => s.accounts);
  const loadAccounts = useStore((s) => s.loadAccounts);
  const setDefaults = useStore((s) => s.setDefaults);
  const hosts = useStore((s) => s.hosts) ?? [];
  const activeHostId = useStore((s) => s.activeHostId);
  const prefs = useStore((s) => s.prefs);
  const setPrefs = useStore((s) => s.setPrefs);
  const authenticate = useStore((s) => s.authenticate);
  const authAvailable = useStore((s) => s.authAvailable);
  useEffect(() => { void loadAccounts().catch(() => {}); }, [loadAccounts]);

  const now = newChatsNow(catalog, defaults, accounts ?? []);
  const { tool, model, perm } = now;
  const cat = catalog?.[tool] ?? null;
  const effort = defaults.byProvider?.[tool]?.effort ?? defaults.effort ?? null;
  const efforts = modelEfforts(cat, model ?? '');
  const tools = PROVIDERS.filter((p) => catalog?.[p]);
  const launchHost = launchHostId(hosts, prefs.launchHost, activeHostId);
  const hostRef = React.useRef<View>(null);
  const accountRef = React.useRef<View>(null);
  const modelRef = React.useRef<View>(null);

  const pickFrom = async (ref: React.RefObject<View | null>, items: { value: string; label: string }[],
                          chosen: string | null, onPick: (v: string) => void) => {
    const anchor = await measure(ref);
    openMenu({ anchor, align: 'right', items: items.map((o) => ({ label: o.label, checked: o.value === chosen, onPress: () => onPick(o.value) })) });
  };
  /** The tool, its model, effort and mode, kept as what new chats open with. */
  function remember(p: Provider, d: ProviderDefaults) {
    const current = useStore.getState().defaults;
    void setDefaults({ provider: p, model: d.model, effort: d.effort ?? 'high', perm_mode: d.perm_mode, byProvider: { ...(current.byProvider ?? {}), [p]: { ...current.byProvider?.[p], ...d } } });
  }
  /** Another tool, with the model, effort and mode last used with it (or the catalog's own). */
  function onTool(pv: Provider) {
    const cc = catalog?.[pv];
    if (!cc || pv === tool) return;
    const last = defaults.byProvider?.[pv];
    const rows = modelRows(cc);
    const m = rows.find((x) => x.id === last?.model)?.id ?? rows[0]?.id ?? '';
    remember(pv, { model: m, effort: modelEffort(cc, m, last?.effort), perm_mode: permissionFor(pv, cc, defaults) });
  }
  async function onPerm(p: string) {
    if (p === 'bypass' && prefs.faceIdBypass) { const ok = await authenticate(T('bypassAuth')); if (!ok) return; }
    remember(tool, { model: model ?? '', effort, perm_mode: p });
  }

  return (
    <ScrollView bounces={false} contentContainerStyle={{ paddingTop: 14, paddingHorizontal: 16,
                                                         paddingBottom: insets.bottom + 10, gap: 14 }}>
      {tools.length > 1 && (
        <View style={{ gap: 6 }}>
          <SectionHeader kind="mark" title={T('tool')} style={{ paddingHorizontal: 4 }} />
          <Segments value={tool} onChange={(p) => onTool(p as Provider)}
            segments={tools.map((p) => ({ key: p, label: TOOL_NAMES[p] ?? p }))} />
        </View>
      )}
      <Group>
        {hosts.length > 1 && (
          <View ref={hostRef} collapsable={false}>
            <ListRow first boxed title={T('stLaunchHost')} monoMeta={false}
              meta={hosts.find((h) => h.id === launchHost)?.name ?? '–'}
              onPress={() => void pickFrom(hostRef, hosts.map((h) => ({ value: h.id, label: h.name })), launchHost,
                (v) => void setPrefs({ launchHost: v }))} />
          </View>
        )}
        <View ref={accountRef} collapsable={false}>
          <ListRow first={hosts.length <= 1} boxed title={T('accountFor')} monoMeta={false}
            meta={now.accounts.find((a) => a.value === now.account)?.label ?? (now.account || T('stOwnAccount'))}
            onPress={() => void pickFrom(accountRef, now.accounts.map((a) => ({ value: a.value, label: a.label ?? T('stOwnAccount') })),
              now.account, (v) => void setDefaults(withDefault(defaults, tool, { account_id: v })))} />
        </View>
        <View ref={modelRef} collapsable={false}>
          <ListRow boxed title={T('model')} monoMeta={false}
            meta={now.models.find((m) => m.id === model)?.label ?? model ?? T('stNoModel')}
            onPress={() => void measure(modelRef).then((anchor) => openMenu({ anchor, align: 'right',
              items: modelMenuItems(catalog, { provider: tool, model },
                (_, v) => void setDefaults(withDefault(defaults, tool, { model: v })), T('modelsMore'), tool) }))} />
        </View>
      </Group>
      {efforts.length > 0 && (
        <View style={{ gap: 6 }}>
          <SectionHeader kind="mark" title={T('effort')} style={{ paddingHorizontal: 4 }} />
          <Segments value={effort} onChange={(e) => remember(tool, { model: model ?? '', effort: e, perm_mode: perm })}
            segments={efforts.map((e) => ({ key: e, label: e === 'medium' ? 'med' : e }))} />
        </View>
      )}
      {cat && (
        <View style={{ gap: 6 }}>
          <SectionHeader kind="mark" title={T('permMode')} style={{ paddingHorizontal: 4 }} />
          {cat.default_perm_mode
            // The computer decides the default, and a control that changed a
            // word nothing reads would be a lie: the mode is picked per chat.
            ? <Text style={{ fontSize: 13, color: t.ink3, paddingHorizontal: 4 }}>
                {T('permDefaultFixed', { mode: cat.default_perm_mode })}
              </Text>
            : <Segments value={perm} onChange={(p) => void onPerm(p)}
                segments={cat.perm_modes.map((p) => ({ key: p, label: p }))} />}
          {!cat.default_perm_mode && prefs.faceIdBypass && cat.perm_modes.includes('bypass') && (
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 4 }}>
              <Icon name="face" size={15} color={t.ink3} />
              <Text style={{ fontSize: 12, color: t.ink3 }}>{T(authAvailable ? 'faceIdForBypass' : 'deviceAuthUnavailable')}</Text>
            </View>
          )}
        </View>
      )}
      <Text style={{ fontSize: 13, color: t.ink3, paddingHorizontal: 4 }}>{T('ncChipsNote')}</Text>
    </ScrollView>
  );
}
