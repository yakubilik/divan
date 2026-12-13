/** One item of the company board (`PhoneItem`).
 *
 *  The title with the state under it and nothing else, what it is about, the
 *  agent's question while it is asking, and what happened. Who has it and how
 *  urgent it is are behind the three dots (`PhoneItemSheet`). Which of it a
 *  caller may press is `src/board.ts controls`; the daemon decides.
 *
 *  Three things are kept still. The comment box is pinned to the foot and rides
 *  on the keyboard. The activity takes the height the screen has left and
 *  scrolls inside itself, however many lines it has. And a line that arrives
 *  from somebody else goes under the last one without scrolling to it. */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Keyboard, KeyboardAvoidingView, Platform, Pressable, ScrollView, View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text, TextInput } from '../../src/components/text';
import { Button, Card, EmptyState, Monogram, Pill, Tap } from '../../src/components/divan';
import { SayBox } from '../../src/components/card';
import { Icon } from '../../src/components/icon';
import { alert, prompt } from '../../src/components/overlay';
import { Spinner } from '../../src/components/ui';
import { ActivityLine, AssigneeMark, assigneeMenu, BoardSheet, columnMenu, DetailRow, HeaderButton, KindGlyph, LabelChip, labelMenu,
         PriorityGlyph, priorityMenu, StatePill, WaitingFor } from '../../src/components/board';
import { useBoardItem, useNow } from '../../src/queue';
import { useNavGuard } from '../../src/nav';
import { useStore, useT } from '../../src/store';
import { errText, locale } from '../../src/i18n';
import { answers } from '../../src/waiting';
import { em, RADIUS, useTokens } from '../../src/theme';
import { activity, ACTIVITY_MIN, KIND_LABEL, KINDS, kindOf, sprintsOf, assigneeKey, assignees, BOARD_COLUMNS, boardHost, controls, DECIDE_TIMEOUT_MS, labelsOn,
         owesEnglish, PRIORITY_LABEL, questionShown, shownIn, toNewest, when } from '../../src/board';
import type { BoardItem, BoardItemDetail, BoardSnapshot, DivanColumn } from '../../src/protocol';

const one = (v: string | string[] | undefined): string => (Array.isArray(v) ? v[0] : v) || '';

export default function BoardItemScreen() {
  const t = useTokens();
  const T = useT();
  const router = useRouter();
  const go = useNavGuard();
  const insets = useSafeAreaInsets();
  const params = useLocalSearchParams<{ id?: string; host?: string }>();
  const id = one(params.id);
  const hosts = useStore((s) => s.hosts);
  const doors = useStore((s) => s.boardDoors);
  const host = boardHost(hosts, doors, one(params.host));
  const { board, open } = useBoardItem(host, id);
  const snap = board.snap;
  const detail = open?.detail ?? null;
  // The board already knows its title and its state; what was opened knows the rest.
  const item = detail?.item ?? snap?.items.find((i) => i.id === id) ?? null;
  const [details, setDetails] = useState(false);

  const back = () => go(() => (router.canGoBack() ? router.back() : router.replace('/board')));
  return (
    <View style={{ flex: 1, backgroundColor: t.bg, paddingTop: insets.top }}>
      <View style={{ height: 44, paddingLeft: 6, paddingRight: 8, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}>
        <Pressable accessibilityRole="button" accessibilityLabel={T('cmBackTo', { place: T('bdBoard') })} onPress={back}
          style={({ pressed }) => ({ height: 44, paddingRight: 12, flexDirection: 'row', alignItems: 'center', gap: 2, opacity: pressed ? 0.5 : 1 })}>
          <Icon name="chevron_left" size={26} color={t.ink} />
          <Text style={{ fontSize: 16 }}>{T('bdBoard')}</Text>
        </Pressable>
        {snap && item && !open?.gone && (
          <HeaderButton label={T('ticketDetails')} onPress={() => setDetails(true)}>
            <Icon name="more_horiz" size={22} color={t.ink2} />
          </HeaderButton>
        )}
      </View>
      {open?.gone ? <EmptyState title={T('errNoSuchItem')} />
        : snap && item && host ? <Item key={`${host}:${id}`} host={host} snap={snap} item={item} detail={detail} />
          : !host ? <EmptyState title={T('plNone')} />
            : open?.error || board.error ? <EmptyState title={(open?.error || board.error)!} />
              : <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}><Spinner size={22} width={2} /></View>}
      {details && snap && item && host && (
        <Details host={host} snap={snap} item={item} detail={detail} onClose={() => setDetails(false)} />
      )}
    </View>
  );
}

const refused = (e: any) => alert(errText(e?.code, e?.message));

function Item({ host, snap, item, detail }: {
  host: string; snap: BoardSnapshot; item: BoardItem; detail: BoardItemDetail | null;
}) {
  const t = useTokens();
  const T = useT();
  const insets = useSafeAreaInsets();
  const now = useNow(30_000);
  const writeBoard = useStore((s) => s.writeBoard);
  const drafts = useStore((s) => s.drafts);
  const setDraft = useStore((s) => s.setDraft);
  const may = controls(snap, item);

  // ── what is being written, kept by item ──
  const replyKey = `board-answer:${host}:${item.id}`;
  const commentKey = `board-comment:${host}:${item.id}`;
  const reply = drafts[replyKey]?.text ?? '';
  const comment = drafts[commentKey]?.text ?? '';
  const [busy, setBusy] = useState<'answer' | 'decide' | 'comment' | null>(null);

  // ── the keyboard: the foot rides on it, and what is typed into is in view ──
  const [typing, setTyping] = useState(false);
  const page = useRef<ScrollView>(null);
  const seen = useRef({ offset: 0, height: 0, up: false });
  const asked = useRef({ y: 0, height: 0 });
  const focus = useRef<'comment' | 'reply' | null>(null);
  const toReply = (animated: boolean) => {
    page.current?.scrollTo({ y: Math.max(0, asked.current.y + asked.current.height + 12 - seen.current.height), animated });
  };
  useEffect(() => {
    const subs = [
      Keyboard.addListener('keyboardWillShow', () => setTyping(true)),
      Keyboard.addListener('keyboardWillHide', () => { setTyping(false); seen.current.up = false; }),
      Keyboard.addListener('keyboardDidShow', () => {
        seen.current.up = true;
        if (focus.current === 'comment') page.current?.scrollToEnd({ animated: true });
        if (focus.current === 'reply') toReply(true);
      }),
    ];
    return () => subs.forEach((s) => s.remove());
  }, []);

  /** Said from here just now: the activity goes to it when it arrives. */
  const sent = useRef(false);

  // ── the question ──
  const heldQuestion = useRef<string | null>(null);
  const question = questionShown(item.asking ? detail?.question?.text ?? null : null, heldQuestion.current, reply);
  heldQuestion.current = question;
  const said = may.answer && question != null ? answers(question) : [];

  const answer = async (text: string) => {
    if (busy || !text.trim()) return;
    setBusy('answer');
    sent.current = true;
    try {
      await writeBoard(host, 'board.answer', { item_id: item.id, text: text.trim() });
      setDraft(replyKey, { text: '' });
      Keyboard.dismiss();
    } catch (e) { sent.current = false; refused(e); } finally { setBusy(null); }
  };

  const decide = async (decision: 'approve' | 'reject', note?: string) => {
    if (busy) return;
    setBusy('decide');
    try {
      await writeBoard(host, 'board.request.decide', { item_id: item.id, decision, ...(note ? { note } : {}) }, DECIDE_TIMEOUT_MS);
    } finally { setBusy(null); }
  };
  // The person reads the reason, so it is asked for before anything is sent.
  const reject = () => prompt({
    title: T('boReject'), placeholder: T('boReason'), confirm: T('boReject'), cancel: T('cancel'),
    submit: async (v) => {
      if (!v.trim()) return T('boReason');
      try { await decide('reject', v.trim()); } catch (e: any) { return errText(e?.code, e?.message); }
    },
  });

  // ── moving it ──
  const move = async (column: DivanColumn) => {
    const got = await writeBoard<{ item: BoardItem; error: string | null }>(host, 'board.item.move', { item_id: item.id, column });
    // Moved, and the queue would not take it: where it is now is true.
    if (got.error) alert(got.error);
  };
  const moveTo = async (column: DivanColumn) => {
    try { await move(column); } catch (e: any) {
      if (e?.code !== 'needs_english_title') { refused(e); return; }
      prompt({
        title: T('boEnglishTitle'), value: detail?.ticket_title ?? '', confirm: T('save'), cancel: T('cancel'),
        submit: async (v) => {
          try {
            await writeBoard(host, 'board.item.update', { item_id: item.id, ticket_title: v.trim() });
            await move(column);
          } catch (again: any) { return errText(again?.code, again?.message); }
        },
      });
    }
  };

  // ── the activity ──
  const rows = useMemo(() => (detail ? activity(snap, detail, (k) => T(k)) : []), [snap.you, snap.admin, snap.people, detail, T]); // eslint-disable-line react-hooks/exhaustive-deps
  const list = useRef<ScrollView>(null);
  const at = useRef({ offset: 0, height: 0, content: 0 });
  const last = useRef<string | null>(null);
  const toEnd = (animated: boolean) => {
    at.current.offset = Math.max(0, at.current.content - at.current.height);
    list.current?.scrollToEnd({ animated });
  };

  const say = async () => {
    const text = comment.trim();
    if (busy || !text) return;
    setBusy('comment');
    sent.current = true;
    try {
      await writeBoard(host, 'board.comment', { item_id: item.id, text });
      setDraft(commentKey, { text: '' });
    } catch (e) { sent.current = false; refused(e); } finally { setBusy(null); }
  };
  const sendable = !!comment.trim() && busy !== 'comment';

  const request = detail?.request ?? null;
  const words = (request?.what_and_why || detail?.summary || '').trim();
  return (
    <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
      <ScrollView ref={page} style={{ flex: 1 }} contentContainerStyle={{ flexGrow: 1 }}
        keyboardShouldPersistTaps="handled" bounces={false}
        maintainVisibleContentPosition={{ minIndexForVisible: 0 }}
        scrollEventThrottle={16} onScroll={(e) => { seen.current.offset = e.nativeEvent.contentOffset.y; }}
        onLayout={(e) => {
          // A comment that grows a line takes it from the page: what was just
          // above the box stays there.
          const took = seen.current.height - e.nativeEvent.layout.height;
          seen.current.height = e.nativeEvent.layout.height;
          if (seen.current.up && took) page.current?.scrollTo({ y: Math.max(0, seen.current.offset + took), animated: false });
        }}>
        <View key="head" style={{ paddingHorizontal: 20, paddingTop: 8, gap: 12 }}>
          <Text mono style={{ fontSize: 12.5, color: t.ink3 }}>{item.ref}</Text>
          <Text accessibilityRole="header" selectable
            style={{ fontSize: 22, lineHeight: 22 * 1.3, fontWeight: '600', letterSpacing: em(22, -0.015) }}>{item.title}</Text>
          <StatePill item={item} admin={snap.admin.name}
            choices={may.move ? () => columnMenu(T, BOARD_COLUMNS, shownIn(item), (c) => void moveTo(c)) : null} />
          {!!words && <Text selectable style={{ fontSize: 15, lineHeight: 15 * 1.55, color: t.ink2 }}>{words}</Text>}
          {!!request?.preview_note?.trim() && (
            <Text selectable style={{ fontSize: 15, lineHeight: 15 * 1.55, color: t.ink2 }}>{request.preview_note.trim()}</Text>
          )}
        </View>

        {question != null && (
          <View key="question"
            onLayout={(e) => {
              const grew = e.nativeEvent.layout.height > asked.current.height;
              asked.current = e.nativeEvent.layout;
              if (grew && seen.current.up && focus.current === 'reply') toReply(false);
            }}
            style={{ marginTop: 18, marginHorizontal: 15 }}>
            <Card ring="amber" inset={false} style={{ padding: 15, gap: 12 }}>
              {!!question && <Text selectable style={{ fontSize: 15.5, lineHeight: 15.5 * 1.45, fontWeight: '500' }}>{question}</Text>}
              {said.length > 0 && (
                <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, opacity: busy ? 0.5 : 1 }}>
                  {said.map((a, i) => (
                    <Pill key={a} label={a} face={i ? 'outline' : 'amber'} onPress={busy ? undefined : () => void answer(a)} />
                  ))}
                </View>
              )}
              {snap.you.admin ? (
                <View onTouchStart={() => { focus.current = 'reply'; }}>
                  <SayBox value={reply} onChangeText={(text) => setDraft(replyKey, { text })} onSend={() => void answer(reply)}
                    placeholder={T('waitReply')} foot="" busy={busy === 'answer'} />
                </View>
              ) : !!may.waitingFor && <WaitingFor name={may.waitingFor} />}
            </Card>
          </View>
        )}

        {may.decide && (
          <View key="decide" style={{ flexDirection: 'row', gap: 10, marginTop: 18, marginHorizontal: 20, opacity: busy === 'decide' ? 0.5 : 1 }}>
            <Button label={T('boApprove')} face="amber" style={{ flex: 1 }}
              onPress={busy ? undefined : () => { decide('approve').catch(refused); }} />
            <Button label={T('boReject')} face="outline" style={{ flex: 1 }} onPress={busy ? undefined : reject} />
          </View>
        )}
        {item.waiting_approval && question == null && !!may.waitingFor && (
          <View key="waiting" style={{ marginTop: 18, marginHorizontal: 20 }}><WaitingFor name={may.waitingFor} /></View>
        )}

        {/* As tall as what is left and never as tall as what is in it: the list
            lies over the section instead of giving it its height. */}
        <View key="activity" style={{ flexGrow: 1, flexShrink: 0, paddingTop: 18 }}>
          <Text accessibilityRole="header" style={{ paddingHorizontal: 20, fontSize: 15, fontWeight: '600' }}>{T('caActivity')}</Text>
          <View style={{ flexGrow: 1, minHeight: ACTIVITY_MIN, marginTop: 8, borderTopWidth: 1, borderTopColor: t.line }}>
            <ScrollView ref={list} accessibilityLabel={T('caActivity')} nestedScrollEnabled
              keyboardShouldPersistTaps="handled" scrollEventThrottle={16}
              style={{ position: 'absolute', top: 0, right: 0, bottom: 0, left: 0 }}
              contentContainerStyle={{ paddingHorizontal: 20, paddingTop: 8, paddingBottom: 12, gap: 2 }}
              maintainVisibleContentPosition={{ minIndexForVisible: 0 }}
              onScroll={(e) => { at.current.offset = e.nativeEvent.contentOffset.y; }}
              onContentSizeChange={(_w, h) => {
                at.current.content = h;
                if (toNewest(last.current, rows, sent.current)) { toEnd(last.current != null); sent.current = false; }
                last.current = rows[rows.length - 1]?.id ?? last.current;
              }}
              onLayout={(e) => {
                // The keyboard took some of the height, or the question went:
                // the lines at the foot stay at the foot.
                const height = e.nativeEvent.layout.height;
                const was = at.current.height;
                at.current.height = height;
                if (!was) { toEnd(false); return; }
                if (height === was) return;
                const y = Math.max(0, Math.min(at.current.offset + was - height, at.current.content - height));
                at.current.offset = y;
                list.current?.scrollTo({ y, animated: false });
              }}>
              {rows.map((r) => <ActivityLine key={r.id} row={r} when={when(r.at, now, locale())} />)}
            </ScrollView>
          </View>
        </View>
      </ScrollView>

      <View style={{ flexDirection: 'row', alignItems: 'flex-end', gap: 8, paddingHorizontal: 16, paddingTop: 10,
                     paddingBottom: typing ? 10 : Math.max(insets.bottom, 10), borderTopWidth: 1, borderTopColor: t.line,
                     backgroundColor: t.bg }}>
        <TextInput value={comment} onChangeText={(text) => setDraft(commentKey, { text })} multiline maxLength={600}
          onFocus={() => { focus.current = 'comment'; }}
          accessibilityLabel={T('boComment')} placeholder={T('boComment')} placeholderTextColor={t.ink3}
          style={{ flex: 1, minHeight: 44, maxHeight: 120, borderRadius: 22, backgroundColor: t.s1, borderWidth: 1, borderColor: t.line2,
                   paddingHorizontal: 17, paddingTop: 12, paddingBottom: 12, fontSize: 15 }} />
        <Tap label={T('send')} onPress={sendable ? () => void say() : undefined}
          style={{ width: 44, height: 44, borderRadius: RADIUS.pill, backgroundColor: t.ink, alignItems: 'center', justifyContent: 'center',
                   opacity: busy === 'comment' ? 0.5 : 1 }}>
          <Icon name="arrow_upward" size={20} weight={500} color={t.onInk} />
        </Tap>
      </View>
    </KeyboardAvoidingView>
  );
}

/** Everything about an item that is not where it stands (`PhoneItemSheet`). Each
 *  row is a control only where this caller may change it. */
function Details({ host, snap, item, detail, onClose }: {
  host: string; snap: BoardSnapshot; item: BoardItem; detail: BoardItemDetail | null; onClose: () => void;
}) {
  const t = useTokens();
  const T = useT();
  const writeBoard = useStore((s) => s.writeBoard);
  const may = controls(snap, item);
  const project = snap.projects.find((p) => p.id === item.project_id) ?? null;
  const change = (patch: Record<string, unknown>) => {
    writeBoard(host, 'board.item.update', { item_id: item.id, ...patch }).catch(refused);
  };
  const who = !item.assignee ? T('exNobody') : item.assignee.kind === 'agent' ? T('exCoder') : item.assignee.name;
  const value = (text: string, quiet = false) => (
    <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 15, color: quiet ? t.ink3 : t.ink }}>{text}</Text>
  );
  return (
    <BoardSheet label={T('ticketDetails')} onClose={onClose}>
      <DetailRow first label={T('boAssignee')} value={who}
        items={may.assign ? () => assigneeMenu(T, assignees(snap, item), assigneeKey(item.assignee), (a) => change({
          assignee: a?.kind === 'agent' ? { kind: 'agent' } : { kind: 'person', ...(a ? { key: a.key } : {}) } })) : null}>
        <AssigneeMark assignee={item.assignee} size={24} />
        {value(who, !item.assignee)}
      </DetailRow>
      {may.change && owesEnglish(item) && (
        <DetailRow label={T('boEnglishTitle')}>
          <EnglishTitle value={detail?.ticket_title ?? ''} onDone={(ticket_title) => change({ ticket_title })} />
        </DetailRow>
      )}
      <Planning snap={snap} item={item} may={may.change} onChange={change} />
      <DetailRow label={T('boPriority')} value={T(PRIORITY_LABEL[item.priority])}
        items={may.change ? () => priorityMenu(T, item.priority, (priority) => change({ priority })) : null}>
        <PriorityGlyph priority={item.priority} />
        {value(T(PRIORITY_LABEL[item.priority]), item.priority === 'none')}
      </DetailRow>
      <DetailRow label={T('boLabels')} value={item.labels.join(', ') || T('none')}
        items={may.change ? () => labelMenu(T, labelsOn(snap.items.filter((i) => i.project_id === item.project_id), item.labels),
                                            item.labels, (labels) => change({ labels })) : null}>
        {item.labels.length ? item.labels.map((l) => <LabelChip key={l} label={l} />) : value(T('none'), true)}
      </DetailRow>
      <DetailRow label={T('cmProject')}>
        {!!project && <Monogram name={project.name} size={24} />}
        {value(project?.name ?? '')}
      </DetailRow>
    </BoardSheet>
  );
}

/** What it is and where it is planned: its kind, sprint, epic and the card a
 *  subtask belongs to. A parent picked makes it a subtask; none makes it a task. */
function Planning({ snap, item, may, onChange }: {
  snap: BoardSnapshot; item: BoardItem; may: boolean; onChange: (patch: Record<string, unknown>) => void;
}) {
  const t = useTokens();
  const T = useT();
  const kind = kindOf(item);
  const mine = snap.items.filter((i) => i.project_id === item.project_id && i.id !== item.id);
  const sprints = sprintsOf(snap, item.project_id).filter((s) => s.state !== 'closed' || s.id === item.sprint_id);
  const sprint = sprints.find((s) => s.id === item.sprint_id);
  const epics = mine.filter((i) => kindOf(i) === 'epic');
  const epic = epics.find((e) => e.id === item.epic_id);
  const parents = mine.filter((i) => ['story', 'task', 'bug'].includes(kindOf(i)));
  const parent = parents.find((p) => p.id === item.parent_id);
  const said = (text: string, quiet = false) => (
    <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 15, color: quiet ? t.ink3 : t.ink }}>{text}</Text>
  );
  return (<>
    <DetailRow label={T('plType')} value={T(KIND_LABEL[kind])}
      items={may ? () => KINDS.filter((k) => k !== 'subtask' || kind === 'subtask').map((k) => ({
        label: T(KIND_LABEL[k]), checked: k === kind,
        onPress: () => { if (k !== kind) onChange({ kind: k, ...(kind === 'subtask' ? { parent_id: '' } : {}) }); } })) : null}>
      <KindGlyph kind={kind} />{said(T(KIND_LABEL[kind]))}
    </DetailRow>
    {kind !== 'epic' && <>
      <DetailRow label={T('plSprint')} value={sprint?.name ?? T('boBacklog')}
        items={may ? () => [{ id: '', name: T('boBacklog') }, ...sprints].map((s) => ({
          label: s.name, checked: s.id === (item.sprint_id ?? ''), onPress: () => onChange({ sprint_id: s.id }) })) : null}>
        {said(sprint?.name ?? T('boBacklog'), !sprint)}
      </DetailRow>
      <DetailRow label={T('plEpic')} value={epic?.title ?? T('none')}
        items={may ? () => [{ id: '', title: T('none') }, ...epics].map((e) => ({
          label: e.title, checked: e.id === (item.epic_id ?? ''), onPress: () => onChange({ epic_id: e.id }) })) : null}>
        {!!epic && <KindGlyph kind="epic" />}{said(epic?.title ?? T('none'), !epic)}
      </DetailRow>
      <DetailRow label={T('plParent')} value={parent ? `${parent.ref} ${parent.title}` : T('none')}
        items={may ? () => [{ id: '', label: T('none') }, ...parents.map((p) => ({ id: p.id, label: `${p.ref} ${p.title}` }))].map((p) => ({
          label: p.label, checked: p.id === (item.parent_id ?? ''),
          onPress: () => onChange(p.id ? { kind: 'subtask', parent_id: p.id } : { kind: 'task', parent_id: '' }) })) : null}>
        {said(parent ? `${parent.ref} ${parent.title}` : T('none'), !parent)}
      </DetailRow>
    </>}
  </>);
}

/** The English title its ticket will be filed with, written when the field is
 *  left rather than at every letter. */
function EnglishTitle({ value, onDone }: { value: string; onDone: (title: string) => void }) {
  const t = useTokens();
  const T = useT();
  const [text, setText] = useState(value);
  return (
    <TextInput value={text} onChangeText={setText} maxLength={160} returnKeyType="done"
      accessibilityLabel={T('boEnglishTitle')} placeholder={T('ntTitle')} placeholderTextColor={t.ink3}
      onEndEditing={() => { if (text.trim() !== value) onDone(text.trim()); }}
      style={{ flex: 1, fontSize: 15, paddingVertical: 6 }} />
  );
}
