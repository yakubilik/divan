/** The company board: one product, one column at a time (`PhoneBoard`).
 *
 *  One board for everybody who shares a computer, read with `board.*` from the
 *  first paired computer that has one. What goes in which column, what order it
 *  is in and what may be pressed is `src/board.ts`; this is the drawing of it.
 *
 *  Nothing on it moves by itself. The header and the chips are fixed, and a
 *  poll changes what a card says but not where it is until the person picks
 *  another column, product or filter, or comes back to the screen. */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text, TextInput } from '../src/components/text';
import { Button, EmptyState, ExecutorBadge, Monogram, Segments } from '../src/components/divan';
import { Icon } from '../src/components/icon';
import { Spinner } from '../src/components/ui';
import { assigneeMenu, Avatar, BoardCard, BoardSheet, CancelledFold, Choice, ColumnChips, columnMenu, FilterGlyph,
         HeaderButton, labelMenu, PriorityGlyph, priorityMenu, PropertyChip, SheetLabel, StateGlyph } from '../src/components/board';
import { useBoard } from '../src/queue';
import { useNavGuard } from '../src/nav';
import { useStore, useT } from '../src/store';
import { errText, locale } from '../src/i18n';
import { HOME } from '../src/shell';
import { em, RADIUS, useTokens } from '../src/theme';
import { AGENT, asksEnglish, backlogSections, BOARD_COLUMNS, sprintsOf, BOARD_LABEL, boardHost, COLUMN_ICON, columnView, createOf, filtering,
         heldItems, holding, labelsOn, landing, landings, newItem, NO_FILTER, NOBODY, OPENS_ON, PRIORITIES, PRIORITY_LABEL,
         productOn, products, toggled, withBoard, type BoardFilter, type Held, type NewItem } from '../src/board';
import type { BoardItem, BoardProject, BoardSnapshot, DivanColumn } from '../src/protocol';

const one = (v: string | string[] | undefined): string | null => (Array.isArray(v) ? v[0] : v) || null;

export default function BoardScreen() {
  const t = useTokens();
  const T = useT();
  const router = useRouter();
  const go = useNavGuard();
  const insets = useSafeAreaInsets();
  const params = useLocalSearchParams<{ project?: string; host?: string; col?: string }>();
  const hosts = useStore((s) => s.hosts);
  const doors = useStore((s) => s.boardDoors);
  const setBoardAt = useStore((s) => s.setBoardAt);
  const left = useStore((s) => s.boardAt);

  // An address names its product; the button on the top line opens where the
  // board was left.
  const [at, setAt] = useState(() => {
    const named = { host: one(params.host), project: one(params.project) };
    return named.host || named.project ? named : left;
  });
  useEffect(() => { setBoardAt(at); }, [at, setBoardAt]);

  const host = boardHost(hosts, doors, at.host);
  const { snap, error, visit } = useBoard(host);
  const project = snap ? productOn(snap, at.project) : null;

  const [column, setColumn] = useState<DivanColumn>(() => BOARD_COLUMNS.find((c) => c === one(params.col)) ?? OPENS_ON);
  const [filter, setFilter] = useState<BoardFilter>(NO_FILTER);
  const [unfolded, setUnfolded] = useState(false);
  /** The columns of the board, or the backlog's sprints. */
  const [face, setFace] = useState<'board' | 'backlog'>('board');
  const [sheet, setSheet] = useState<'projects' | 'filter' | 'create' | null>(null);
  /** What quick create holds, kept while the board is open: a sheet pulled down
   *  by accident is not a lost item. */
  const [draft, setDraft] = useState<NewItem | null>(null);
  /** Counts what this person put on the board: their own item is dealt in. */
  const [mine, setMine] = useState(0);

  const held = useRef<Held | null>(null);
  const view = snap && project ? columnView(snap, project.id, filter, column) : null;
  if (view && snap && project) {
    const key = [host, project.id, view.on, JSON.stringify(filter), visit, mine].join('|');
    held.current = holding(held.current, key, view, snap.items);
  }
  const shown = view && held.current ? heldItems(held.current.ids, snap!.items) : [];
  const folded = view && held.current ? heldItems(held.current.folded, snap!.items) : [];

  const open = useCallback((id: string) => {
    go(() => router.push(`/board-item/${encodeURIComponent(id)}${host ? `?host=${encodeURIComponent(host)}` : ''}`));
  }, [go, router, host]);

  const leave = () => go(() => (router.canGoBack() ? router.back() : router.replace(HOME)));
  const create = () => {
    if (!snap || !project) return;
    // The holding place takes nothing new: a first real product does.
    const into = project.hidden ? products(snap).find((p) => !p.hidden) : project;
    setDraft((had) => had ?? newItem(snap, into?.id ?? ''));
    setSheet('create');
  };

  return (
    <View style={{ flex: 1, backgroundColor: t.bg, paddingTop: insets.top }}>
      <View style={{ height: 44, paddingHorizontal: 8, flexDirection: 'row', alignItems: 'center' }}>
        <HeaderButton label={T('back')} onPress={leave}><Icon name="chevron_left" size={26} color={t.ink} /></HeaderButton>
        {!!view && (
          <View style={{ marginLeft: 'auto', flexDirection: 'row' }}>
            <HeaderButton label={T('boFilters')} on={filtering(filter)} onPress={() => setSheet('filter')}>
              <FilterGlyph color={filtering(filter) ? t.ink : t.ink2} />
            </HeaderButton>
            <HeaderButton label={T('boNewItem')} onPress={create}><Icon name="add" size={30} color={t.ink} /></HeaderButton>
          </View>
        )}
      </View>

      {snap && project && view ? (
        <>
          <Pressable accessibilityRole="button" accessibilityLabel={`${T('cmProject')}: ${project.name}`}
            onPress={() => setSheet('projects')}
            style={({ pressed }) => ({ flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 22, paddingTop: 6,
                                       paddingBottom: 16, opacity: pressed ? 0.6 : 1 })}>
            <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 34, fontWeight: '600', letterSpacing: em(34, -0.025) }}>
              {project.name}
            </Text>
            <View style={{ width: 32, height: 32, borderRadius: 16, backgroundColor: t.s2, alignItems: 'center', justifyContent: 'center' }}>
              <Icon name="unfold_more" size={22} color={t.ink2} />
            </View>
          </Pressable>
          {/* A product that plans in sprints has a backlog worth its own face. */}
          {sprintsOf(snap, project.id).length > 0 && <Segments style={{ marginHorizontal: 15, marginBottom: 12 }} value={face} onChange={(k) => setFace(k as 'board' | 'backlog')}
            segments={[{ key: 'board', label: T('plBoard') }, { key: 'backlog', label: T('boBacklog') }]} />}
          {face === 'backlog' && sprintsOf(snap, project.id).length > 0 ? <Backlog snap={snap} project={project.id} onOpen={open} bottom={insets.bottom} /> : <>
          <ColumnChips chips={view.chips} on={view.on} onPick={(c) => { setColumn(c); setUnfolded(false); }} />
          <ScrollView key={`${project.id}|${view.on}`} style={{ flex: 1 }}
            // What is folded open under Done stays put when a card lands above it.
            maintainVisibleContentPosition={{ minIndexForVisible: 0 }}
            contentContainerStyle={{ paddingHorizontal: 15, paddingTop: 16, paddingBottom: insets.bottom + 24, gap: 12 }}>
            {shown.map((i) => <BoardCard key={i.id} item={i} admin={snap.admin.name} onOpen={open} />)}
            {folded.length > 0 && (
              <CancelledFold key="cancelled" count={folded.length} open={unfolded} onPress={() => setUnfolded((v) => !v)} />
            )}
            {unfolded && folded.map((i) => <BoardCard key={i.id} item={i} admin={snap.admin.name} onOpen={open} />)}
          </ScrollView>
          </>}
        </>
      ) : !host || (snap && !project) ? (
        <EmptyState title={T('plNone')} />
      ) : error ? (
        <EmptyState title={error} />
      ) : (
        <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}><Spinner size={22} width={2} /></View>
      )}

      {sheet === 'projects' && (
        <ProjectSheet snap={snap} on={project} onClose={() => setSheet(null)}
          computers={withBoard(hosts, doors).map((h) => ({ id: h.id, name: h.name }))} computer={host}
          onComputer={(id) => { setAt({ host: id, project: null }); setFilter(NO_FILTER); setDraft(null); }}
          onPick={(id) => { setAt({ host, project: id }); setSheet(null); }} />
      )}
      {sheet === 'filter' && snap && project && (
        <FilterSheet snap={snap} items={snap.items.filter((i) => i.project_id === project.id)} filter={filter}
          onChange={setFilter} onClose={() => setSheet(null)} />
      )}
      {sheet === 'create' && snap && host && draft && (
        <CreateSheet snap={snap} host={host} draft={draft} onDraft={setDraft} onClose={() => setSheet(null)}
          onMade={(item) => {
            setSheet(null);
            setDraft(null);
            // Where it landed, so the person sees what they wrote down.
            setAt({ host, project: item.project_id });
            setFilter(NO_FILTER);
            setColumn(item.column === 'review' ? 'in_progress' : item.column);
            setMine((n) => n + 1);
          }} />
      )}
    </View>
  );
}

/** The backlog: the active sprint, the planned ones and what is in none, each
 *  under its name, its days and how many. An item goes into a sprint from its
 *  own screen; dragging is the panel's. */
function Backlog({ snap, project, onOpen, bottom }: {
  snap: BoardSnapshot; project: string; onOpen: (id: string) => void; bottom: number;
}) {
  const t = useTokens();
  const T = useT();
  const day = (at: number | null) => (at == null ? '' : new Date(at * 1000).toLocaleDateString(locale(), { day: 'numeric', month: 'short' }));
  return (
    <ScrollView style={{ flex: 1 }} contentContainerStyle={{ paddingHorizontal: 15, paddingTop: 4, paddingBottom: bottom + 24, gap: 12 }}>
      {backlogSections(snap, project).map(({ sprint, items }) => (
        <View key={sprint?.id ?? 'backlog'} style={{ gap: 10 }}>
          <View style={{ minHeight: 36, flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 4, paddingTop: 8 }}>
            <Text accessibilityRole="header" style={{ fontSize: 17, fontWeight: '600' }}>{sprint ? sprint.name : T('boBacklog')}</Text>
            {!!sprint && <Text mono style={{ fontSize: 12, color: t.ink3 }}>{`${day(sprint.start_at)} – ${day(sprint.end_at)}`}</Text>}
            <Text mono style={{ marginLeft: 'auto', fontSize: 12, color: t.ink3 }}>{items.length}</Text>
          </View>
          {!!sprint?.goal && <Text style={{ paddingHorizontal: 4, marginTop: -6, fontSize: 14, color: t.ink2 }}>{sprint.goal}</Text>}
          {items.map((i) => <BoardCard key={i.id} item={i} admin={snap.admin.name} onOpen={onOpen} />)}
        </View>
      ))}
    </ScrollView>
  );
}

/** The products, and above them the computers where more than one has a board. */
function ProjectSheet({ snap, on, computers, computer, onComputer, onPick, onClose }: {
  snap: BoardSnapshot | null; on: BoardProject | null;
  computers: { id: string; name: string }[]; computer: string | null;
  onComputer: (id: string) => void; onPick: (id: string) => void; onClose: () => void;
}) {
  const t = useTokens();
  const T = useT();
  return (
    <BoardSheet label={T('cmProject')} onClose={onClose}>
      {computers.length > 1 && (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, paddingBottom: 12 }}>
          {computers.map((h) => (
            <Choice key={h.id} role="tab" label={h.name} on={h.id === computer} onPress={() => { if (h.id !== computer) onComputer(h.id); }} />
          ))}
        </View>
      )}
      {(snap ? products(snap) : []).map((p, i) => (
        <Pressable key={p.id} accessibilityRole="button" accessibilityState={{ selected: p.id === on?.id }} onPress={() => onPick(p.id)}
          style={({ pressed }) => ({ height: 52, flexDirection: 'row', alignItems: 'center', gap: 12, opacity: pressed ? 0.5 : 1,
                                     borderTopWidth: i ? 1 : 0, borderTopColor: t.line })}>
          <Monogram name={p.name} size={26} />
          <Text numberOfLines={1} style={{ flex: 1, fontSize: 16 }}>{p.name}</Text>
          {p.id === on?.id && <Icon name="check" size={20} color={t.ink} />}
        </Pressable>
      ))}
    </BoardSheet>
  );
}

/** State, assignee, priority and labels. A value is on or off where it stands,
 *  and the board behind the sheet is already filtered. */
function FilterSheet({ snap, items, filter, onChange, onClose }: {
  snap: BoardSnapshot; items: BoardItem[]; filter: BoardFilter; onChange: (f: BoardFilter) => void; onClose: () => void;
}) {
  const t = useTokens();
  const T = useT();
  const labels = labelsOn(items, filter.labels);
  const group = (label: string, children: React.ReactNode, last = false) => (
    <View style={{ paddingBottom: last ? 4 : 18 }}>
      <SheetLabel>{label}</SheetLabel>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>{children}</View>
    </View>
  );
  return (
    <BoardSheet label={T('boFilters')} onClose={onClose}>
      <View style={{ height: 32, marginBottom: 10, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}>
        <Text accessibilityRole="header" style={{ fontSize: 19, fontWeight: '600' }}>{T('boFilters')}</Text>
        {filtering(filter) && (
          <Pressable accessibilityRole="button" hitSlop={10} onPress={() => onChange(NO_FILTER)}>
            <Text style={{ fontSize: 15, color: t.ink2 }}>{T('boClear')}</Text>
          </Pressable>
        )}
      </View>
      {group(T('boState'), BOARD_COLUMNS.map((c) => (
        <Choice key={c} label={T(BOARD_LABEL[c])} on={filter.state.includes(c)} onPress={() => onChange(toggled(filter, 'state', c))} />
      )))}
      {group(T('boAssignee'), [{ key: AGENT, name: T('exCoder') }, ...snap.people, { key: NOBODY, name: T('exNobody') }].map((p) => (
        <Choice key={p.key || 'nobody'} label={p.name} on={filter.assignee.includes(p.key)}
          onPress={() => onChange(toggled(filter, 'assignee', p.key))} />
      )))}
      {group(T('boPriority'), PRIORITIES.map((p) => (
        <Choice key={p} label={T(PRIORITY_LABEL[p])} on={filter.priority.includes(p)}
          onPress={() => onChange(toggled(filter, 'priority', p))} />
      )), !labels.length)}
      {labels.length > 0 && group(T('boLabels'), labels.map((l) => (
        <Choice key={l} label={l} on={filter.labels.includes(l)} onPress={() => onChange(toggled(filter, 'labels', l))} />
      )), true)}
    </BoardSheet>
  );
}

/** Quick create: a title, and what the item is in one row of chips. */
function CreateSheet({ snap, host, draft: d, onDraft, onMade, onClose }: {
  snap: BoardSnapshot; host: string; draft: NewItem;
  onDraft: (d: NewItem) => void; onMade: (item: BoardItem) => void; onClose: () => void;
}) {
  const t = useTokens();
  const T = useT();
  const writeBoard = useStore((s) => s.writeBoard);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const put = (patch: Partial<NewItem>) => { setErr(null); onDraft({ ...d, ...patch }); };
  const ready = createOf(snap, d);
  const may = landings(snap, d.agent);
  const column = landing(snap, d);
  const project = snap.projects.find((p) => p.id === d.project) ?? null;
  const person = snap.people.find((p) => p.key === d.person) ?? null;

  const create = async () => {
    if (!ready || busy) return;
    setBusy(true);
    setErr(null);
    try {
      const { item } = await writeBoard<{ item: BoardItem }>(host, 'board.item.create', ready);
      onMade(item);
    } catch (e: any) {
      setErr(errText(e?.code, e?.message));
      setBusy(false);
    }
  };

  return (
    <BoardSheet label={T('boNewItem')} onClose={onClose}>
      <TextInput value={d.title} onChangeText={(title) => put({ title })} autoFocus multiline maxLength={160}
        accessibilityLabel={T('ntTitle')} placeholder={T('ntTitle')} placeholderTextColor={t.ink3} submitBehavior="blurAndSubmit"
        style={{ fontSize: 19, fontWeight: '600', lineHeight: 25, paddingVertical: 4 }} />
      {asksEnglish(d) && (
        <TextInput value={d.english} onChangeText={(english) => put({ english })} maxLength={160}
          accessibilityLabel={T('boEnglishTitle')} placeholder={T('boEnglishTitle')} placeholderTextColor={t.ink3}
          style={{ fontSize: 15, paddingVertical: 8 }} />
      )}
      <TextInput value={d.summary} onChangeText={(summary) => put({ summary })} multiline maxLength={600}
        accessibilityLabel={T('boDescription')} placeholder={T('boDescription')} placeholderTextColor={t.ink3}
        style={{ fontSize: 15, lineHeight: 22, minHeight: 60, maxHeight: 140, paddingVertical: 8, textAlignVertical: 'top' }} />
      <Segments on="s2" style={{ marginTop: 8 }} value={d.agent ? 'agent' : 'person'}
        segments={[{ key: 'person', label: T('boPerson') }, { key: 'agent', label: T('cmAgent') }]}
        onChange={(k) => put({ agent: k === 'agent', column: null })} />
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 14 }}>
        <PropertyChip label={T('cmProject')} text={project?.name ?? T('cmProject')} mark={project && <Monogram name={project.name} size={18} />}
          items={() => snap.projects.filter((p) => !p.hidden)
            .map((p) => ({ label: p.name, checked: p.id === d.project, onPress: () => put({ project: p.id, labels: [] }) }))} />
        {d.agent ? (
          <PropertyChip label={T('boAssignee')} text={T('exCoder')}
            mark={<ExecutorBadge executor="coder" size={18} style={{ borderRadius: 5 }} />} />
        ) : (
          <PropertyChip label={T('boAssignee')} text={person?.name ?? T('exNobody')} mark={person && <Avatar name={person.name} size={18} />}
            items={() => assigneeMenu(T, [...snap.people.map((p) => ({ kind: 'person' as const, ...p })), null], d.person,
                                      (a) => put({ person: a?.kind === 'person' ? a.key : NOBODY }))} />
        )}
        <PropertyChip label={T('boState')} text={T(BOARD_LABEL[column])} mark={<StateGlyph icon={COLUMN_ICON[column]} size={14} />}
          items={may.length > 1 ? () => columnMenu(T, may, column, (c) => put({ column: c })) : null} />
        <PropertyChip label={T('boPriority')} text={T(PRIORITY_LABEL[d.priority])} mark={<PriorityGlyph priority={d.priority} size={12} />}
          items={() => priorityMenu(T, d.priority, (priority) => put({ priority }))} />
        <PropertyChip label={T('boLabels')} text={d.labels.length ? d.labels.join(', ') : T('boLabels')}
          items={() => labelMenu(T, labelsOn(snap.items.filter((i) => i.project_id === d.project), d.labels), d.labels,
                                 (labels) => put({ labels }))} />
      </View>
      {!!err && <Text style={{ marginTop: 12, fontSize: 13.5, color: t.red }}>{err}</Text>}
      <Button label={T('ntCreate')} tall onPress={ready && !busy ? () => void create() : undefined}
        style={{ marginTop: 18, borderRadius: RADIUS.pill, opacity: ready && !busy ? 1 : 0.4 }} />
    </BoardSheet>
  );
}
