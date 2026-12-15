/** What a board is drawn with, out of the design system's parts and nothing else:
 *  first the chip and the dot the Overview and a ticket wear, then (from 3) the
 *  parts of the company board and its item screen.
 *
 *  What each mark *says* is decided in `src/board.ts`, where a check can reach it
 *  without a phone; this is the drawing of it. Every shape here was measured off
 *  `design/divan/frames/08-mobile8-*.html` (S7, the board with several machines
 *  on it) and `02-mobile2-*.html` (V5, the same column on a product that lives
 *  on one), and the frame each came from is named above it. The card is S7's: it
 *  is the later of the two and the only one that has to make room for a machine.
 *
 *  Colour never comes from here: a tone is asked of the token table through
 *  `toneColours`, and the parts these are built out of (`components/divan`) bring
 *  their own.
 *
 *  The rule the whole file is written under is the one the frames keep: **the
 *  card stays quiet.** Every card is the same surface with the same hairline
 *  round it, whatever is happening on it, and the state is an 11 pt mono chip in
 *  its corner. A column of five cards each washed in its own colour is a column
 *  nobody reads twice — and the one card that is drawn differently is the one
 *  nothing runs on, which is a fact about the card rather than an alarm. */
import React, { memo, useEffect, useRef } from 'react';
import { KeyboardAvoidingView, Modal, Platform, Pressable, ScrollView, View, type StyleProp, type ViewStyle } from 'react-native';
import Svg, { Path } from 'react-native-svg';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text } from './text';
import { Card, ExecutorBadge, StatusDot, Tap } from './divan';
import { Icon } from './icon';
import { measure, openMenu, prompt, type MenuItem } from './overlay';
import { Sheet } from './sheet';
import { useT } from '../store';
import { RADIUS, toneColours, useTokens, type Tone } from '../theme';
import { assigneeKey, BOARD_LABEL, chipInView, initial, KIND_LABEL, kindOf, labelled, labelsFor, MAX_LABELS, needsSomebody, PRIORITIES, PRIORITY_BARS,
         PRIORITY_LABEL, stateIcon, stateWord, type ActivityRow, type BoardColumnView, type StateIcon,
         type StatusKind } from '../board';
import type { BoardAssignee, BoardItem, BoardKind, BoardPriority, DivanColumn } from '../protocol';

// ── 1 · the line above the cards ────────────────────────────────────────────

/** What is in this column, and where it is running (Mobile8 S7: `? 1  ■ 1  × 1
 *  ● 1` with `studio 3 · cloud 2 · mini 1` at the far end; Mobile2 V5 draws the
 *  same line with the states spelled out, on a product that has room for it).
 *
 *  All of it is mono at 11.5 pt with `padding:0 4px 4px`, which is the line's
 *  whole layout: it is a reading of the column rather than a legend, so it is
 *  drawn once above the cards and not repeated on them. */
export function ColumnLine({ marks, machines, style }: {
  /** The states in this column, worst first, with how many of each. */
  marks: { mark: string; n: number; tone: Tone }[];
  /** `studio 3 · cloud 2`. Empty on a product that lives on one computer. */
  machines?: string;
  style?: StyleProp<ViewStyle>;
}) {
  const t = useTokens();
  if (!marks.length && !machines) return null;
  return (
    <View style={[{ flexDirection: 'row', alignItems: 'center', gap: 10,
                    paddingHorizontal: 4, paddingBottom: 4 }, style]}>
      {marks.map((m) => (
        <Text key={m.mark} mono style={{ fontSize: 11.5, fontWeight: '500', color: toneColours(t, m.tone).fg }}>
          {m.mark} {m.n}
        </Text>
      ))}
      {!!machines && (
        <Text mono numberOfLines={1}
          style={{ marginLeft: 'auto', flexShrink: 1, fontSize: 11.5, color: t.ink3 }}>{machines}</Text>
      )}
    </View>
  );
}

// ── 2 · the status word ─────────────────────────────────────────────────────

/** The dot a status word is drawn with (HANDOVER §2): running green, asking
 *  amber, stuck red, testing grey, done the quiet grey; queued and idle are an
 *  empty ring. Never the dot alone. */
export function statusDot(t: ReturnType<typeof useTokens>, kind: StatusKind): { colour: string; hollow: boolean } {
  switch (kind) {
    case 'run': return { colour: t.run, hollow: false };
    case 'ask': return { colour: t.amber, hollow: false };
    case 'stuck': return { colour: t.red, hollow: false };
    case 'review': return { colour: t.ink2, hollow: false };
    case 'done': return { colour: t.ink3, hollow: false };
    default: return { colour: t.ink3, hollow: true };
  }
}

/** `dv-status`: the dot and the word. Asking is the one word in amber. */
export function StatusWord({ kind, word, style }: { kind: StatusKind; word: string; style?: StyleProp<ViewStyle> }) {
  const t = useTokens();
  const d = statusDot(t, kind);
  return (
    <View style={[{ flexDirection: 'row', alignItems: 'center', gap: 6 }, style]}>
      <StatusDot state={d.colour} hollow={d.hollow} size={7} />
      <Text style={{ fontSize: 12.5, fontWeight: '500', color: kind === 'ask' ? t.amber : t.ink2 }}>{word}</Text>
    </View>
  );
}

// ── 3 · the company board: its small marks ──────────────────────────────────
//
// Measured off `PhoneBoard` and `PhoneItem`. Every icon is drawn on the design's
// own 16 box (12 for the bars) with a path, the ring included.

const RING = 'M8 2.5a5.5 5.5 0 1 1 0 11a5.5 5.5 0 1 1 0-11';
const PIE = 'M8 4.5A3.5 3.5 0 0 1 8 11.5z';
const CHECK = 'M5.6 8.2l1.6 1.6 3.2-3.4';
const CROSS = 'M6 6l4 4M10 6l-4 4';

/** Where an item stands, as a ring: dashed in the backlog, empty in the queue,
 *  half filled once somebody is on it, and full when it is finished. */
export function StateGlyph({ icon, size = 15 }: { icon: StateIcon; size?: number }) {
  const t = useTokens();
  const colour = { backlog: t.ink3, queued: t.ink2, progress: t.run, review: t.ink2, asking: t.amber,
                   stuck: t.red, done: t.ink3, cancelled: t.ink3 }[icon];
  const half = icon === 'progress' || icon === 'review' || icon === 'asking' || icon === 'stuck';
  // A new state is a new drawing: the native ring keeps its dashes when the prop goes.
  return (
    <Svg key={icon} width={size} height={size} viewBox="0 0 16 16">
      <Path d={RING} fill={icon === 'done' ? colour : 'none'} stroke={colour} strokeWidth={1.4}
        strokeDasharray={icon === 'backlog' ? '2 1.8' : undefined} />
      {half && <Path d={PIE} fill={colour} />}
      {icon === 'done' && <Path d={CHECK} fill="none" stroke={t.s1} strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" />}
      {icon === 'cancelled' && <Path d={CROSS} fill="none" stroke={colour} strokeWidth={1.4} strokeLinecap="round" />}
    </Svg>
  );
}

/** A 2.4 wide bar with round corners, standing on the same floor as the others. */
const bar = (x: number, top: number) => (
  `M${x} ${top + 1}a1 1 0 0 1 1-1h.4a1 1 0 0 1 1 1V10a1 1 0 0 1-1 1H${x + 1}a1 1 0 0 1-1-1z`);
const BARS = [bar(1, 7), bar(4.8, 4), bar(8.6, 1)];

/** How urgent, in three bars. Urgent and high light the same three; urgent is
 *  drawn in ink, the one step louder there is without a colour. */
export function PriorityGlyph({ priority, size = 13 }: { priority: BoardPriority; size?: number }) {
  const t = useTokens();
  const lit = PRIORITY_BARS[priority];
  return (
    <Svg width={size} height={size} viewBox="0 0 12 12">
      {BARS.map((d, i) => <Path key={i} d={d} fill={i < lit ? (priority === 'urgent' ? t.ink : t.ink2) : t.line2} />)}
    </Svg>
  );
}

/** The filter: three lines, each shorter. The one icon here the app's own set
 *  does not have. */
export function FilterGlyph({ size = 18, color }: { size?: number; color: string }) {
  return (
    <Svg width={size} height={size} viewBox="0 0 16 16">
      <Path d="M2.5 4h11M4.5 8h7M6.5 12h3" fill="none" stroke={color} strokeWidth={1.5} strokeLinecap="round" />
    </Svg>
  );
}

/** A person, as the letter they start with. The reader's own is filled. */
export function Avatar({ name, mine, size = 26 }: { name: string; mine?: boolean; size?: number }) {
  const t = useTokens();
  return (
    <View accessibilityLabel={name}
      style={{ width: size, height: size, borderRadius: size / 2, alignItems: 'center', justifyContent: 'center',
               backgroundColor: mine ? t.ink : t.s2, borderWidth: 1, borderColor: t.line2 }}>
      <Text style={{ fontSize: size * 0.45, fontWeight: '600', color: mine ? t.onInk : t.ink }}>{initial(name)}</Text>
    </View>
  );
}

/** Whose an item is: the agent's badge, a person's letter, or nothing. */
export function AssigneeMark({ assignee, size = 26 }: { assignee: BoardAssignee; size?: number }) {
  const T = useT();
  if (!assignee) return null;
  if (assignee.kind === 'person') return <Avatar name={assignee.name} size={size} />;
  return (
    <View accessibilityLabel={T('exCoder')}>
      <ExecutorBadge executor="coder" size={size} style={{ borderRadius: Math.round(size * 0.27) }} />
    </View>
  );
}

/** A property as its icon alone: a true circle, 28 across. */
function RoundChip({ label, children }: { label: string; children: React.ReactNode }) {
  const t = useTokens();
  return (
    <View accessibilityLabel={label}
      style={{ width: 28, height: 28, borderRadius: 14, borderWidth: 1, borderColor: t.line2,
               alignItems: 'center', justifyContent: 'center' }}>{children}</View>
  );
}

export function LabelChip({ label }: { label: string }) {
  const t = useTokens();
  return (
    <View style={{ height: 28, borderRadius: RADIUS.pill, borderWidth: 1, borderColor: t.line2, paddingHorizontal: 11,
                   justifyContent: 'center', flexShrink: 1 }}>
      <Text numberOfLines={1} style={{ fontSize: 13, color: t.ink2 }}>{label}</Text>
    </View>
  );
}

// ── 4 · the column chips and a card ─────────────────────────────────────────

/** A 36 pt chip somebody picks from a row of them: a column with its count, or
 *  one value of a filter. The chosen one is filled. */
export function Choice({ label, count, on, mark, role = 'button', onPress }: {
  label: string; count?: number; on: boolean; mark?: React.ReactNode; role?: 'button' | 'tab'; onPress: () => void;
}) {
  const t = useTokens();
  return (
    <Pressable onPress={onPress} accessibilityRole={role} accessibilityState={{ selected: on }}
      accessibilityLabel={count == null ? label : `${label} ${count}`} hitSlop={{ top: 4, bottom: 4 }}
      style={{ height: 36, maxWidth: '100%', borderRadius: RADIUS.pill, paddingHorizontal: 13, flexDirection: 'row', alignItems: 'center', gap: 7,
               backgroundColor: on ? t.ink : t.s1, borderWidth: 1, borderColor: on ? t.ink : t.line }}>
      {mark}
      <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 14, fontWeight: '500', color: on ? t.onInk : t.ink2 }}>{label}</Text>
      {count != null && (
        <Text mono style={{ fontSize: 12, color: on ? t.onInk : t.ink2, opacity: 0.7 }}>{count}</Text>
      )}
    </Pressable>
  );
}

/** The columns, one of them open. The open one is brought in whole once, when it
 *  is chosen; a row the person has scrolled since then stays where they left it. */
export function ColumnChips({ chips, on, onPick }: {
  chips: BoardColumnView['chips']; on: DivanColumn; onPick: (c: DivanColumn) => void;
}) {
  const T = useT();
  const row = useRef<ScrollView>(null);
  const at = useRef({ offset: 0, width: 0, chips: {} as Partial<Record<DivanColumn, { x: number; width: number }>> });
  const whole = useRef<DivanColumn | null>(null);
  const bring = () => {
    const { offset, width, chips: laid } = at.current;
    const chip = laid[on];
    if (whole.current === on || !chip || !width) return;
    const animated = whole.current != null;
    whole.current = on;
    const x = chipInView(offset, width, chip);
    if (x !== offset) row.current?.scrollTo({ x, animated });
  };
  useEffect(bring, [on]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <View>
      <ScrollView ref={row} horizontal showsHorizontalScrollIndicator={false} scrollEventThrottle={32}
        onScroll={(e) => { at.current.offset = e.nativeEvent.contentOffset.x; }}
        onLayout={(e) => { at.current.width = e.nativeEvent.layout.width; bring(); }}
        contentContainerStyle={{ gap: 8, paddingHorizontal: 16, paddingBottom: 4 }}>
        {chips.map((c) => (
          <View key={c.key} onLayout={(e) => { at.current.chips[c.key] = e.nativeEvent.layout; bring(); }}>
            <Choice role="tab" label={T(c.label)} count={c.count} on={c.key === on} onPress={() => onPick(c.key)} />
          </View>
        ))}
      </ScrollView>
    </View>
  );
}

/** One item on the board: its number, its title, and one row of what it is. The
 *  only colour on it is the state's, and the amber edge of one that waits for
 *  somebody. Drawn again only when its own item changed. */
export const BoardCard = memo(function BoardCard({ item, admin, onOpen }: {
  item: BoardItem;
  /** The admin's name: who the amber dot is waiting for. */
  admin: string;
  onOpen: (id: string) => void;
}) {
  const t = useTokens();
  const T = useT();
  const asks = needsSomebody(item);
  const icon = stateIcon(item);
  const over = icon === 'done' || icon === 'cancelled';
  const labels = labelsFor(item.labels);
  return (
    <Card ring={asks ? 'amber' : 'line'} inset={false} onPress={() => onOpen(item.id)} style={{ padding: 15 }}>
      <View style={{ height: 18, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
          <KindGlyph kind={kindOf(item)} size={14} />
          <Text mono style={{ fontSize: 12, fontWeight: '500', color: t.ink3 }}>{item.ref}</Text>
        </View>
        {asks && <View accessibilityLabel={T('boWaitingFor', { name: admin })}><StatusDot state={t.amber} size={8} /></View>}
      </View>
      <Text style={{ marginTop: 6, fontSize: 15.5, lineHeight: 15.5 * 1.4, fontWeight: '500', color: over ? t.ink2 : t.ink }}>
        {item.title}
      </Text>
      <View style={{ marginTop: 16, height: 28, flexDirection: 'row', alignItems: 'center', gap: 8 }}>
        <RoundChip label={T(stateWord(item))}><StateGlyph icon={icon} /></RoundChip>
        {item.priority !== 'none' && (
          <RoundChip label={T(PRIORITY_LABEL[item.priority])}><PriorityGlyph priority={item.priority} /></RoundChip>
        )}
        {labels.shown.map((l) => <LabelChip key={l} label={l} />)}
        {labels.more > 0 && <LabelChip label={`+${labels.more}`} />}
        <View style={{ marginLeft: 'auto' }}><AssigneeMark assignee={item.assignee} /></View>
      </View>
    </Card>
  );
});

/** What kind of card an item is, in the panel's strokes (`BoardMarks.tsx`):
 *  a bolt, a bookmark, a ticked box, a bug and a corner arrow. A bug is the one
 *  in colour. */
const KIND_PATH: Record<BoardKind, string> = {
  epic: 'M9 1.8 3.2 9h4.3l-.6 5.2L12.8 7H8.5z',
  story: 'M4.5 2.5h7v11L8 11l-3.5 2.5z',
  task: 'M4 2.5h8A1.5 1.5 0 0 1 13.5 4v8a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 12V4A1.5 1.5 0 0 1 4 2.5zM5.6 8.1l1.7 1.7 3.2-3.4',
  bug: 'M5.5 6h5v4a2.5 2.5 0 0 1-5 0zM6.2 6a1.8 1.8 0 0 1 3.6 0M8 7.5V12M2.8 8.5h2.7M10.5 8.5h2.7M3.5 12.2l2-1M12.5 12.2l-2-1M4 4.2l1.6 1.4M12 4.2l-1.6 1.4',
  subtask: 'M3.5 3v5a2 2 0 0 0 2 2h7M10 7.5l2.5 2.5-2.5 2.5',
};

export function KindGlyph({ kind, size = 15 }: { kind: BoardKind; size?: number }) {
  const t = useTokens();
  const T = useT();
  return (
    <View accessibilityLabel={T(KIND_LABEL[kind])}>
      <Svg width={size} height={size} viewBox="0 0 16 16">
        <Path d={KIND_PATH[kind]} fill="none" stroke={kind === 'bug' ? t.red : t.ink2} strokeWidth={1.4}
          strokeLinecap="round" strokeLinejoin="round" />
      </Svg>
    </View>
  );
}

/** What Done keeps folded away under its cards. */
export function CancelledFold({ count, open, onPress }: { count: number; open: boolean; onPress: () => void }) {
  const t = useTokens();
  const T = useT();
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityState={{ expanded: open }}
      style={{ height: 44, borderRadius: RADIUS.pill, borderWidth: 1, borderStyle: 'dashed', borderColor: t.line2,
               flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 7 }}>
      <Text style={{ fontSize: 14, color: t.ink3 }}>{T('bdCancelled')}</Text>
      <Text mono style={{ fontSize: 12, color: t.ink3 }}>{count}</Text>
      <Icon name={open ? 'expand_less' : 'expand_more'} size={16} color={t.ink3} />
    </Pressable>
  );
}

// ── 5 · the item ────────────────────────────────────────────────────────────

/** The state, in words, under an item's title. A control only where this caller
 *  may move the item: `choices` is then the columns it may go to. */
export function StatePill({ item, admin, choices }: {
  item: BoardItem; admin: string; choices: (() => MenuItem[]) | null;
}) {
  const t = useTokens();
  const T = useT();
  const pill = (
    <View style={{ height: 28, borderRadius: RADIUS.pill, borderWidth: 1, borderColor: t.line2, paddingHorizontal: 10,
                   flexDirection: 'row', alignItems: 'center', gap: 7 }}>
      <StateGlyph icon={stateIcon(item)} size={13} />
      <Text style={{ fontSize: 13 }}>{T(stateWord(item))}</Text>
      {needsSomebody(item) && (
        <View accessibilityLabel={T('boWaitingFor', { name: admin })}><StatusDot state={t.amber} size={7} /></View>
      )}
    </View>
  );
  return (
    <View style={{ alignSelf: 'flex-start' }}>
      {choices ? <MenuButton label={`${T('boState')}: ${T(stateWord(item))}`} items={choices}>{pill}</MenuButton> : pill}
    </View>
  );
}

/** Anything that opens a menu under itself. */
export function MenuButton({ label, items, style, children }: {
  label: string; items: () => MenuItem[]; style?: StyleProp<ViewStyle>; children: React.ReactNode;
}) {
  const ref = useRef<View>(null);
  return (
    <View ref={ref} collapsable={false} style={style}>
      <Pressable accessibilityRole="button" accessibilityLabel={label} hitSlop={8}
        onPress={() => { void measure(ref).then((anchor) => openMenu({ anchor, items: items() })); }}
        style={({ pressed }) => (pressed ? { opacity: 0.5 } : null)}>{children}</Pressable>
    </View>
  );
}

/** The columns, as the state pill and quick create offer them. */
export function columnMenu(T: ReturnType<typeof useT>, columns: readonly DivanColumn[], on: DivanColumn,
                           pick: (c: DivanColumn) => void): MenuItem[] {
  return columns.map((c) => ({ label: T(BOARD_LABEL[c]), checked: c === on, onPress: () => { if (c !== on) pick(c); } }));
}

export function assigneeMenu(T: ReturnType<typeof useT>, choices: readonly BoardAssignee[], on: string,
                             pick: (a: BoardAssignee) => void): MenuItem[] {
  return choices.map((a) => ({
    label: !a ? T('exNobody') : a.kind === 'agent' ? T('exCoder') : a.name, checked: assigneeKey(a) === on,
    onPress: () => { if (assigneeKey(a) !== on) pick(a); },
  }));
}

export function priorityMenu(T: ReturnType<typeof useT>, on: BoardPriority, pick: (p: BoardPriority) => void): MenuItem[] {
  return PRIORITIES.map((p) => ({ label: T(PRIORITY_LABEL[p]), checked: p === on, onPress: () => { if (p !== on) pick(p); } }));
}

/** The labels in use, put on or taken off one at a time, and a new one. An item
 *  that has all it may have offers only taking one off. */
export function labelMenu(T: ReturnType<typeof useT>, all: readonly string[], had: readonly string[],
                          pick: (labels: string[]) => void): MenuItem[] {
  const full = had.length >= MAX_LABELS;
  const some: MenuItem[] = (full ? had : all).map((l) => ({ label: l, checked: had.includes(l), onPress: () => pick(labelled(had, l)) }));
  if (full) return some;
  const add: MenuItem = { label: T('boNewLabel'), icon: 'add', onPress: () => prompt({
    title: T('boNewLabel'), confirm: T('save'), cancel: T('cancel'),
    submit: (v) => { if (v.trim() && !had.includes(v.trim())) pick(labelled(had, v)); },
  }) };
  return some.length ? [...some, { kind: 'divider' }, add] : [add];
}

/** Whose turn it is, for everybody whose turn it is not. */
export function WaitingFor({ name }: { name: string }) {
  const t = useTokens();
  const T = useT();
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
      <StatusDot state={t.amber} size={8} hollow />
      <Text style={{ flexShrink: 1, fontSize: 14, fontWeight: '500', color: t.amber }}>{T('boWaitingFor', { name })}</Text>
    </View>
  );
}

/** One line of the activity: an event is a mark, a name and a phrase; a comment
 *  is the person's letter and their words. */
export const ActivityLine = memo(function ActivityLine({ row, when }: { row: ActivityRow; when: string }) {
  const t = useTokens();
  const T = useT();
  if (row.kind === 'comment') {
    return (
      <View style={{ flexDirection: 'row', gap: 10, paddingVertical: 8 }}>
        <Avatar name={row.who} mine={row.mine} />
        <View style={{ flex: 1, minWidth: 0, gap: 6 }}>
          <View style={{ flexDirection: 'row', alignItems: 'baseline', gap: 8 }}>
            <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 14, fontWeight: '600' }}>{row.who}</Text>
            <Text mono style={{ fontSize: 11.5, color: t.ink3 }}>{when}</Text>
          </View>
          <View style={{ paddingVertical: 10, paddingHorizontal: 13, borderRadius: RADIUS.card, backgroundColor: t.s1,
                         borderWidth: 1, borderColor: t.line }}>
            <Text selectable style={{ fontSize: 14.5, lineHeight: 14.5 * 1.5 }}>{row.text}</Text>
          </View>
        </View>
      </View>
    );
  }
  const who = typeof row.who === 'string' ? row.who : T(row.who.key, row.who.params);
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 30 }}>
      <Text style={{ width: 16, textAlign: 'center', fontSize: 10, color: toneColours(t, row.tone).fg }}>{row.mark}</Text>
      <View style={{ flex: 1, minWidth: 0, paddingVertical: 5 }}>
        <Text style={{ fontSize: 13.5, color: t.ink2 }}>
          <Text style={{ fontWeight: '500', color: t.ink }}>{who}</Text>{` ${T(row.what.key, row.what.params)}`}
        </Text>
        {!!row.note && <Text selectable style={{ marginTop: 4, fontSize: 13.5, lineHeight: 13.5 * 1.45, color: t.ink }}>{row.note}</Text>}
      </View>
      <Text mono style={{ fontSize: 11.5, color: t.ink3 }}>{when}</Text>
    </View>
  );
});

// ── 6 · the sheets ──────────────────────────────────────────────────────────

/** A sheet over the board or an item, on the lifted surface and above the
 *  keyboard. `children` is only what is in it; it closes itself. */
export function BoardSheet({ label, onClose, children }: { label: string; onClose: () => void; children: React.ReactNode }) {
  const t = useTokens();
  const insets = useSafeAreaInsets();
  return (
    <Modal visible transparent animationType="none" onRequestClose={onClose} statusBarTranslucent>
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
        {/* The sheet stands on the bottom of this view, which the keyboard lifts. */}
        <View style={{ flex: 1 }}>
          <Sheet onClose={onClose} style={{ backgroundColor: t.sLift }}>
            <ScrollView accessibilityLabel={label} keyboardShouldPersistTaps="handled" bounces={false} style={{ flexGrow: 0, flexShrink: 1 }}
              contentContainerStyle={{ paddingHorizontal: 20, paddingTop: 14, paddingBottom: Math.max(insets.bottom, 20) + 6 }}>
              {children}
            </ScrollView>
          </Sheet>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

/** One property in the details: its name, and its value in a column of their
 *  own. With `items` the value is a control; without, it is only said. */
export function DetailRow({ label, value, first, wrap = false, items, children }: {
  label: string;
  /** What the value says, for a reader who cannot see the marks in it. */
  value?: string;
  first?: boolean;
  wrap?: boolean;
  items?: (() => MenuItem[]) | null;
  children: React.ReactNode;
}) {
  const t = useTokens();
  const body = <View style={{ minHeight: 52, minWidth: 0, paddingVertical: 8, flexDirection: 'row', flexWrap: wrap ? 'wrap' : 'nowrap',
                             alignItems: 'center', alignContent: 'center', gap: 8 }}>{children}</View>;
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', borderTopWidth: first ? 0 : 1, borderTopColor: t.line }}>
      <Text style={{ width: 96, fontSize: 15, color: t.ink3 }}>{label}</Text>
      {items ? <MenuButton label={value ? `${label}: ${value}` : label} items={items} style={{ flex: 1, minWidth: 0 }}>{body}</MenuButton>
        : <View style={{ flex: 1, minWidth: 0 }}>{body}</View>}
    </View>
  );
}

/** A chip in quick create that opens a menu: what the property is now. */
export function PropertyChip({ label, text, mark, items }: {
  label: string; text: string; mark?: React.ReactNode; items?: (() => MenuItem[]) | null;
}) {
  const t = useTokens();
  const chip = (
    <View style={{ height: 34, maxWidth: '100%', borderRadius: RADIUS.pill, borderWidth: 1, borderColor: t.line2, paddingHorizontal: 12,
                   flexDirection: 'row', alignItems: 'center', gap: 7 }}>
      {mark}
      <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 13.5, color: t.ink }}>{text}</Text>
    </View>
  );
  return items ? <MenuButton label={`${label}: ${text}`} items={items} style={{ maxWidth: '100%' }}>{chip}</MenuButton> : chip;
}

/** A round 44 pt button in a header. */
export function HeaderButton({ label, on, onPress, children }: {
  label: string; on?: boolean; onPress: () => void; children: React.ReactNode;
}) {
  const t = useTokens();
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityState={on == null ? undefined : { selected: on }}
      onPress={onPress}
      style={({ pressed }) => ({ width: 44, height: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center',
                                 backgroundColor: on ? t.s2 : 'transparent', opacity: pressed ? 0.5 : 1 })}>{children}</Pressable>
  );
}

/** The heading of a group in a sheet. */
export function SheetLabel({ children }: { children: string }) {
  const t = useTokens();
  return <Text style={{ fontSize: 13, color: t.ink3, marginBottom: 10 }}>{children}</Text>;
}
