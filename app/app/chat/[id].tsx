import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Animated, AppState, FlatList, Keyboard, KeyboardAvoidingView, Platform, Pressable, StyleSheet, View } from 'react-native';
import { useLocalSearchParams, useRouter, useFocusEffect } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import * as Haptics from 'expo-haptics';
import { useShallow } from 'zustand/react/shallow';
import { useStore, useT, type Attachment } from '../../src/store';
import { buildTimeline, type TimelineItem } from '../../src/timeline';
import { useNavGuard } from '../../src/nav';
import { useFileDrop, type DroppedFile } from '../../modules/drop-target';
import { getOpenChat, isProtectedChat, onJumpInChat, setChatOnScreen, setOpenChat } from '../../src/push';
import { PLACE_ROUTE } from '../../src/shell';
import { planName } from '../../src/components/limits';
import { em, useColors } from '../../src/theme';
import { Icon, SmallButton, Spinner, Text } from '../../src/components/ui';
import { alert, measure, openMenu } from '../../src/components/overlay';
import { useChatMenu } from '../../src/use-chat-menu';
import { ChatComposer, type ChatComposerHandle } from '../../src/components/chat-composer';
import { GalleryProvider } from '../../src/components/media';
import { isPhoto } from '../../src/media-size';
import { CardBoundary, Widget } from '../../src/components/widget';
import { widgetOf } from '../../src/widgets';
import { chatOptionAnswers } from '../../src/option-answers';
import { orbOfTool, orbOfTurn } from '../../src/orb';
import { ApprovalCard } from '../../src/components/approval-card';
import { structuredInput } from '../../src/approval-input';
import { CardLink, ConnectionBanner, LearnedNote, SwitchNote, ThinkingRow, TaskStack, TranscriptSkeleton, TurnFooter, UserBubble, WorkingRow } from '../../src/components/chat';
import { AssistantText } from '../../src/components/markdown';
import { ToolCard, ToolGroup } from '../../src/components/tool-card';
import { useDivanView, useQueueWhile } from '../../src/queue';
import { client } from '../../src/ws';
import { filedBy, filedLabel, ticketRoute } from '../../src/filed';
import { cardWords, filedStatus } from '../../src/task-row';
import { errText, type Key } from '../../src/i18n';
import { unseen } from '../../src/light';
import { delivered } from '../../src/outbox';
import { anchorKey, nameOf, stateOf } from '../../src/roster';
import { AgentLine, AgentPicture, OriginLabel } from '../../src/components/agents';
import { HandoverCard } from '../../src/components/handover';
import { TOOL_NAMES, type Provider } from '../../src/protocol';
import { modelRows } from '../../src/model-settings';

const HELLOS: Key[] = ['hello1', 'hello2', 'hello3', 'hello4', 'hello5', 'hello6'];

const WINDOW_WORDS: Record<string, Key> = { five_hour: 'win5h', seven_day: 'winWeekly', seven_day_opus: 'winWeeklyOpus', seven_day_sonnet: 'winWeeklySonnet' };

function useTypewriter(target: string, segment: number | null): string {
  const [shown, setShown] = useState(0);
  const targetRef = useRef(target);
  targetRef.current = target;
  useEffect(() => { setShown(0); }, [segment]);
  useEffect(() => {
    if (segment == null) return;
    let timer: ReturnType<typeof setTimeout>;
    const tick = () => {
      setShown((cur) => {
        const len = targetRef.current.length;
        if (cur >= len) return cur;
        // drain whatever is buffered in ~400ms, never slower than a readable crawl
        const step = Math.max(2, Math.ceil((len - cur) / 12));
        return Math.min(len, cur + step);
      });
      // Every frame re-renders the whole message, so the cost of a frame grows
      // with the answer. Past a few screenfuls nobody is reading the reveal
      // anyway — slow it down rather than spend the phone on it.
      timer = setTimeout(tick, targetRef.current.length > 3000 ? 100 : 33);
    };
    timer = setTimeout(tick, 33);
    return () => clearTimeout(timer);
  }, [segment]);
  return target.slice(0, Math.min(shown, target.length));
}

/** One conversation by name.
 *
 *  Reached two ways, and it is the same screen both times: the Chat place
 *  (`app/chat/index.tsx`) draws it as Divan's second place, and a notification
 *  about a chat — or an agent being opened from the Machine list — pushes
 *  `/chat/<id>` over whatever was on screen. Which is why the id is a prop
 *  rather than something this screen reads out of the address itself.
 *
 *  `at` opens it somewhere other than the bottom: an agent tapped on the
 *  roster while it waits on a question (`approval`) or has news (`news`,
 *  everything it said after `since`) opens its home at that message
 *  (`roster.ts` `opensAt`, `anchorKey`). */
export function Conversation({ id, at, since }: { id: string; at?: string; since?: string }) {
  const router = useRouter();
  const go = useNavGuard();
  const insets = useSafeAreaInsets();
  const T = useT();
  const c = useColors();
  const chat = useStore((s) => s.chats[id!]);
  // A resident agent's home: the header is the agent, as the roster draws it.
  const resident = useStore((s) => (s.residents ?? []).find((r) => r.home_chat_id === id));
  const events = useStore((s) => s.events[id!]);
  const live = useStore((s) => s.live[id!]);
  const thinking = useStore((s) => s.thinking[id!]);
  const progress = useStore((s) => s.progress[id!]);
  const busy = useStore((s) => s.busy[id!]);
  const conn = useStore((s) => s.conn);
  const historyDenied = useStore((s) => s.host?.historyDenied);
  // A finger on a handover card's picture (components/handover.tsx): the list
  // holds still until it lifts, or a slider dragged sideways would scroll it.
  const [held, setHeld] = useState(false);
  const linkGen = useStore((s) => s.linkGen);
  const catalog = useStore((s) => s.catalog);
  const accounts = useStore((s) => s.accounts);
  const accountsLoaded = useStore((s) => s.accountsLoaded);
  const hostInfo = useStore((s) => s.hostInfo);
  const host = useStore((s) => s.host);
  const limits = useStore((s) => s.limits);
  // This chat's messages still on their way (#292), oldest first. A chat id
  // is one computer's, so which computer they are for needs no asking here.
  const outboxError = useStore((s) => s.outboxError);
  const outboxRecovered = useStore((s) => s.outboxRecovered);
  const outgoing = useStore(useShallow((s) => (s.outbox ?? []).filter((m) => m.chat_id === id)));
  // Selector-less `useStore()` would subscribe this screen to every store write,
  // so a *different* chat streaming in the background re-rendered this one on
  // every token. Take just the actions; their identities never change.
  const { openChat, peekChat, holdChat, frontChat, loadEarlier, send, retrySend, discardSend, respond, settleLive, loadAccounts } =
    useStore(useShallow((s) => ({
      openChat: s.openChat, peekChat: s.peekChat, holdChat: s.holdChat, frontChat: s.frontChat, loadEarlier: s.loadEarlier, send: s.send, retrySend: s.retrySend, discardSend: s.discardSend, respond: s.respond,
      settleLive: s.settleLive, loadAccounts: s.loadAccounts,
    })));
  // Elapsed is measured from the user message that opened the turn, not from
  // when this screen mounted: reopening a chat mid-turn — or coming back after
  // iOS froze the timers in the background — used to restart the clock at 0s
  // and make a long turn look stuck. The daemon stamps events in seconds.
  const mounted = useRef(Date.now());
  const turnStart = useMemo(() => {
    if (!busy) return null;
    const u = [...(events || [])].reverse().find((e) => e.event === 'message.user');
    return u ? u.ts * 1000 : mounted.current;
  }, [busy, events]);
  const [dropping, setDropping] = useState(false);
  const [onScreen, setOnScreen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [kbVisible, setKbVisible] = useState(false);
  const [dim, setDim] = useState<0 | 1 | 2>(0);   // 1: the chat menu is open, 2: the limits card
  const listRef = useRef<FlatList>(null);
  const composerRef = useRef<ChatComposerHandle>(null);
  const moreRef = useRef<View>(null);

  // A message that has left the composer counts even before its event comes
  // back: the answer is on its way, and the chat is no longer unused.
  const spokenTo = useRef(false);
  const onSpoken = useCallback(() => { spokenTo.current = true; }, []);
  const onLimitsOpenChange = useCallback((o: boolean) => setDim(o ? 2 : 0), []);

  // A transcript that fails to arrive used to leave the screen on its loading
  // skeleton for good: nothing retried, nothing said so, and `chat` stayed
  // undefined — which took the model sheet down with it. The error is kept, and
  // a chat the computer no longer has sends us back to the list rather than to
  // a screen that can never fill.
  const [openError, setOpenError] = useState<string | null>(null);
  // The computer has answered for this chat at least once since the screen
  // opened: what is in hand is no longer only this phone's older copy.
  const [fetched, setFetched] = useState(false);
  const [tryCount, setTryCount] = useState(0);
  // What this phone already has of the chat, at once and whatever the
  // connection is doing: a conversation read a minute ago does not need the
  // computer to be shown again (history.ts). The effect below then asks the
  // computer for what was written since.
  useEffect(() => { void peekChat?.(id!); }, [id, peekChat]);
  // Going back to a screen still on the stack opens nothing, so the store is
  // told which chat is in front, and when its screen is gone.
  useEffect(() => holdChat?.(id!), [id, holdChat]);
  useFocusEffect(useCallback(() => { frontChat?.(id!); }, [id, frontChat]));
  // Whether the computer has history above what is on screen, and whether a
  // page of it is on its way.
  const hasEarlier = useStore((s) => !!s.truncated?.[id!]);
  const loadingEarlier = useStore((s) => !!s.earlier?.[id!]);
  // More than a screen up from the newest message.
  const [away, setAway] = useState(false);
  useEffect(() => {
    if (conn !== 'online') return;
    let alive = true;
    void openChat(id!).then(
      () => { if (alive) { setOpenError(null); setFetched(true); } },
      (e: any) => {
        if (!alive) return;
        console.warn('openChat failed', e?.message);
        // The chat is not there any more. Back where there is something to go
        // back to, and otherwise to the place this one was entered from, which
        // picks up whichever conversation is now the one.
        if (e?.code === 'no_chat') { if (router.canGoBack()) router.back(); else router.replace(PLACE_ROUTE.chat); return; }
        setOpenError(e?.message || T('error'));
      });
    return () => { alive = false; };
  }, [id, conn, linkGen, openChat, tryCount]); // eslint-disable-line react-hooks/exhaustive-deps
  // The chat leaves the table while it is open — deleted from another device,
  // say. The computer is asked for it again: one that has it puts it back, and
  // one that does not answers `no_chat`, which leaves the screen as above.
  // Only while the screen is in front: one being left (its own Delete goes
  // back first) is not to send anybody back a second time.
  const had = useRef(false);
  useEffect(() => {
    if (chat) { had.current = true; return; }
    if (!had.current || conn !== 'online' || !onScreen) return;
    had.current = false;
    setTryCount((n) => n + 1);
  }, [chat, conn, onScreen]);
  // Coming back to the screen is the natural moment to try again — the phone
  // has usually just woken up or reconnected. The error is read through a ref
  // so that regaining focus is the only thing that triggers a retry; keying it
  // on the message itself would retry on every error whose wording changed.
  const errorRef = useRef<string | null>(null);
  errorRef.current = openError;
  useFocusEffect(useCallback(() => {
    if (errorRef.current) setTryCount((n) => n + 1);
  }, []));
  // The header names the plan being spent, which only the account list knows.
  // Asking for it costs a shell-out per tool, so ask once per session.
  useEffect(() => {
    if (conn === 'online' && !accountsLoaded) void loadAccounts().catch(() => {});
  }, [conn, accountsLoaded, loadAccounts]);
  // Silences this chat's own "finished" notification while it is on screen.
  useFocusEffect(useCallback(() => {
    setChatOnScreen(id!);
    setOpenChat(id!);
    setOnScreen(true);
    return () => { setChatOnScreen(null); setOnScreen(false); };
  }, [id]));
  // The chat on screen is seen: its light goes out here and on the computer's
  // panel. Asked again whenever a turn ends in it while it is open, and when
  // the app comes back to the front — a chat behind the lock screen is not
  // anybody looking.
  const markSeen = useStore((s) => s.markSeen);
  const [appActive, setAppActive] = useState(AppState.currentState === 'active');
  useEffect(() => {
    const sub = AppState.addEventListener('change', (st) => setAppActive(st === 'active'));
    return () => sub.remove();
  }, []);
  useEffect(() => {
    if (!onScreen || !appActive || !chat || !unseen(chat) || conn !== 'online') return;
    markSeen(id!).catch(() => { /* an older computer has no lights to put out */ });
  }, [onScreen, appActive, chat?.done_at, chat?.seen_at, conn, id]); // eslint-disable-line react-hooks/exhaustive-deps
  // Blur is not "left the chat" — a sheet blurs it too, and so does backgrounding
  // the app, which is exactly when a notification tap has to know where we are.
  useEffect(() => () => { if (getOpenChat() === id) setOpenChat(null); }, [id]);
  useEffect(() => {
    const a = Keyboard.addListener('keyboardWillShow', () => setKbVisible(true));
    const b = Keyboard.addListener('keyboardWillHide', () => setKbVisible(false));
    return () => { a.remove(); b.remove(); };
  }, []);

  // A chat the user opened and left without saying anything should not linger in
  // the list; only drop it when we know it is genuinely empty.
  const loaded = useStore((s) => !!s.loadedChats[id!]);
  // Read the store at the moment of leaving rather than a value captured while
  // rendering. An unmount the user did not ask for — the stack being popped by
  // a notification tap — arrives after the last render, and a stale "this is
  // empty" from before the first message deleted chats out from under it.
  // A message still in the outbox is a message said, whichever visit to the
  // screen wrote it: it has not reached the computer, so the transcript does
  // not show it yet.
  useEffect(() => () => {
    if (spokenTo.current || isProtectedChat(id!)) return;
    const st = useStore.getState();
    const ch = st.chats[id!];
    const empty = !!st.loadedChats[id!] && !st.busy[id!] && !st.live[id!]
      && (st.events[id!]?.length ?? 0) === 0
      && !(st.outbox ?? []).some((m) => m.chat_id === id)
      && (ch?.total_cost_usd ?? 0) === 0
      && ch?.title === 'New chat';
    if (empty) void st.deleteChat(id!).catch(() => {});
  }, [id]);

  const items = useMemo(() => buildTimeline(events || []), [events]);
  // Later messages have receipts too, but cannot skip the recording to reach the agent.
  const firstVoice = useMemo(() => {
    const note = items.find((i) => i.kind === 'user' && i.data.queued && i.data.attachments?.some((a: Attachment) => a.transcribing));
    return note ? Number(note.key.slice(1)) : Infinity;
  }, [items]);
  // How each options card was answered, from the conversation and the outbox.
  const answers = useMemo(() => chatOptionAnswers(items, outgoing, events), [items, outgoing, events]);
  const typed = useTypewriter(live?.text ?? '', live ? live.segment : null);
  useEffect(() => {
    if (live?.final && typed.length >= live.text.length) settleLive(id!);
  }, [live, typed, id, settleLive]);
  // Inverted list: index 0 is the newest item, so the list is pinned to the bottom by construction.
  const data = useMemo<TimelineItem[]>(() => {
    // While the finished segment is still being typed out, its persisted twin
    // would render the whole thing at once — hide it until the typing catches up.
    const out = live?.final
      ? items.filter((i) => !(i.kind === 'assistant' && i.data.segment === live.segment))
      : [...items];
    // Messages the computer has not got yet go last: they are the newest thing
    // said. One the timeline already has — sent before the answer was lost, say
    // — is drawn once, as the timeline's (outbox.ts `delivered`).
    // A preparation refusal can arrive after message.user. Keep its explicit
    // retry on that existing bubble instead of hiding the failed outbox item.
    for (const m of outgoing) {
      if (m.state !== 'failed' || m.error_code !== 'delivery_failed') continue;
      const index = out.findIndex((i) => i.kind === 'user' && i.data.client_id === m.client_id);
      if (index >= 0) out[index] = { ...out[index], data: { ...out[index].data, out: 'failed', error: m.error } };
    }
    const have = delivered(events);
    const waiting: TimelineItem[] = outgoing.filter((m) => !have.has(m.client_id)).map((m) => ({
      key: `o${m.client_id}`, kind: 'user',
      data: { text: m.text, attachments: m.attachments, client_id: m.client_id, out: m.state === 'sent' ? undefined : m.state, error: m.error },
    } as TimelineItem));
    if (live) out.push({ key: 'live', kind: 'assistant', data: { text: typed, live: !live.final || typed.length < live.text.length } });
    else if (busy) {
      // No text yet: say what the turn is doing instead of showing nothing.
      const lastTool = items.flatMap((i) => (i.kind === 'tools' ? i.data as TimelineItem[] : [i]))
        .reverse().find((i) => i.kind === 'tool' && !i.result);
      const phase = lastTool || progress?.open_tools ? T('wsWorking') : thinking ? T('wsThinking') : T('wsStarting');
      // The orb says the same: the tool that is running, or else thinking.
      const orb = lastTool ? orbOfTool(lastTool.data.tool) : progress?.open_tools ? 'working' : orbOfTurn(null);
      if (thinking?.trim()) out.push({ key: 'thinking', kind: 'thinking', data: { text: thinking.trim().slice(-240) } } as any);
      // A turn waiting on a decision is not working; the card says what it
      // is waiting for.
      // So is one waiting on the person's hands in its browser.
      if (!items.some((i) => (i.kind === 'approval' && !i.decision) || (i.kind === 'handover' && !i.closed))) {
        out.push({ key: 'working', kind: 'working', data: { phase, orb } } as any);
      }
    }
    out.push(...waiting);
    return out.reverse();
  }, [items, live, typed, busy, thinking, progress, turnStart, T, outgoing, events]);

  // Opened at a message rather than at the bottom: once, as soon as the
  // message is in hand — from this phone's copy, or else from the computer's
  // answer. When even that does not hold it (further back than the first
  // page), it is not chased: the chat stays at the bottom.
  const anchored = useRef(false);
  // A push tapped while this chat is open (a handover's card): the place it
  // names, anchored to the same way as one the chat was opened at.
  const [jump, setJump] = useState<{ at: string; n: number } | null>(null);
  useEffect(() => onJumpInChat((chat, where) => {
    if (chat !== id) return;
    anchored.current = false;
    setJump((j) => ({ at: where, n: (j?.n ?? 0) + 1 }));
  }), [id]);
  const target = jump?.at ?? at;
  useEffect(() => {
    if (!target || anchored.current || !loaded) return;
    const key = anchorKey(items, target, jump ? undefined : since);
    const index = key ? data.findIndex((d) => d.key === key) : -1;
    if (index < 0) { if (fetched) anchored.current = true; return; }
    anchored.current = true;
    // The list is inverted: position 1 is the top of the screen, which is
    // where the message starts being read.
    requestAnimationFrame(() => listRef.current?.scrollToIndex({ index, viewPosition: 1, animated: !!jump }));
  }, [target, jump, since, loaded, fetched, items, data]);
  const retries = useRef(0);
  const onScrollToIndexFailed = useCallback((info: { index: number; averageItemLength: number }) => {
    // Not laid out yet: get near it by the average height, then ask again.
    listRef.current?.scrollToOffset({ offset: info.averageItemLength * info.index, animated: false });
    if (retries.current++ < 4) {
      setTimeout(() => listRef.current?.scrollToIndex({ index: info.index, viewPosition: 1, animated: false }), 60);
    }
  }, []);

  // Every photo and video in the chat, oldest first, for the viewer to page
  // through — each message's in the order its bubble draws them: photos, then
  // videos.
  const images = useMemo(() => {
    const out: Attachment[] = [];
    for (const it of items) {
      const atts: Attachment[] | undefined = it.data?.attachments;
      if (!atts) continue;
      out.push(...atts.filter(isPhoto), ...atts.filter((a) => a.kind === 'video'));
    }
    return out;
  }, [items]);

  function showToast(msg: string) { setToast(msg); setTimeout(() => setToast(null), 1200); }

  /** A message given up on: try it again, or take it back into the composer. */
  function onOutboxTap(clientId: string, error?: string | null) {
    alert(T('outFailedTitle'), error || T('notSentBody'), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('outDiscard'), style: 'destructive', onPress: () => {
          void discardSend(clientId).then((m) => {
            if (m) composerRef.current?.restore({ text: m.text, attachments: m.attachments as Attachment[] });
          }).catch(err);
        } },
      { text: T('outRetry'), onPress: () => { void retrySend(clientId).catch(err); } },
    ]);
  }
  /** Dragged in from another app — a screenshot out of Photos, a PDF out of
   *  Files. iOS has already copied it somewhere we can read, so it joins the
   *  queue the picker fills: uploaded now, sent when the message is. Only
   *  while this chat is the one on screen; a drop belongs to what you are
   *  looking at. */
  const onDropped = useCallback((files: DroppedFile[]) => {
    setDropping(false);
    if (!files.length) return;
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    void composerRef.current?.addAssets(files.map((f) => ({ uri: f.uri, fileName: f.name })));
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  const onDragEnter = useCallback(() => setDropping(true), []);
  const onDragExit = useCallback(() => setDropping(false), []);
  useFileDrop(onScreen, { onDrop: onDropped, onEnter: onDragEnter, onExit: onDragExit });

  const openModelSheet = () => go(() => router.push({ pathname: '/model-sheet', params: { id } }));

  // ── chat menu ──────────────────────────────────────────────────────────
  const leaveChat = () => { if (router.canGoBack()) router.back(); else router.replace(PLACE_ROUTE.chat); };
  const { chatItems, err } = useChatMenu({
    onArchived: () => { showToast(T('archived')); setTimeout(leaveChat, 400); },
    onDeleted: leaveChat,
    extra: () => [
      { kind: 'divider' },
      { label: T('chatSettingsItem'), icon: 'tune', onPress: () => go(() => router.push({ pathname: '/chat-settings', params: { id } })) },
    ],
  });
  async function chatMenu() {
    if (!chat) return;
    const anchor = await measure(moreRef);
    setDim(1);
    openMenu({ anchor, align: 'right', width: 236, items: chatItems(chat), onClose: () => setDim(0) });
  }

  const online = conn === 'online';
  const dot = online ? c.ok : conn === 'connecting' ? c.warn : c.lineStrong;
  const modelLabel = chat ? (modelRows(catalog?.[chat.provider]).find((m) => m.id === chat.model)?.label ?? chat.model) : '';
  const effortLabel = chat?.effort === 'medium' ? 'med' : chat?.effort;
  const account = useMemo(
    () => (chat ? accounts.find((a) => a.id === (chat.account_id || `default-${chat.provider}`)) : undefined),
    [accounts, chat?.account_id, chat?.provider]); // eslint-disable-line react-hooks/exhaustive-deps
  const planLabel = planName(account, chat?.provider);
  // Which computer is running this. The folder alone stopped answering that
  // the moment a second one was paired, and it is nowhere in the transcript.
  // The live name when connected; the paired one is all that is left offline.
  const hostName = hostInfo?.name?.replace('.local', '') || host?.name || T('computer');
  // One opener per chat screen, so it does not change under a re-render.
  const helloKey = useMemo(() => HELLOS[Math.floor(Math.random() * HELLOS.length)], [id]);
  const ownerName = hostInfo?.owner_name?.trim();

  const accountLabel = (accId?: string | null) => {
    const a = accounts.find((x) => x.id === accId);
    return a ? (a.is_default ? T('ownShort') : a.label) : accId ?? undefined;
  };
  // A move can be to another tool (all of Claude spent, on to Gemini): the
  // note names it, unless the sign-in's own name already does.
  const toolLabel = (provider: Provider | undefined, label?: string) => {
    const tool = provider ? TOOL_NAMES[provider] : undefined;
    return tool && label && !label.toLowerCase().includes(tool.toLowerCase()) ? `${tool} · ${label}` : label;
  };
  const fullest = (accId?: string | null) => {
    const w = [...(limits[accId || ''] ?? [])].sort((a, b) => (b.utilization ?? 0) - (a.utilization ?? 0))[0];
    return w && WINDOW_WORDS[w.window] ? T(WINDOW_WORDS[w.window]) : undefined;
  };

  // HANDOVER §4.8: the cards this conversation filed.
  const view = useDivanView();
  const hostId = host?.id ?? null;
  const hostCards = useMemo(() => {
    const all = [...view.cards, ...(view.unfiled ?? [])];
    return hostId ? all.filter((c) => c.host === hostId) : all;
  }, [view.cards, view.unfiled, hostId]);
  const cardsNow = useRef(hostCards);
  cardsNow.current = hostCards;
  const openTicket = (n: number) => go(() => router.push(ticketRoute(cardsNow.current, n, hostId)));
  // A ticket filed with no board card says its own status in the queue, so the
  // queue is asked while this chat has filed anything — once for the screen.
  const filesTickets = useMemo(() => (events ?? []).some((e: any) =>
    e.event === 'tool.result' && !e.data?.is_error && filedBy(e.data?.output).length > 0), [events]);
  const queue = useQueueWhile(filesTickets);
  const queueNow = useRef(queue);
  queueNow.current = queue;
  // The rows are drawn by a memoised renderItem; this changes only when some
  // ticket's status does, which is when a chip has a new word to show.
  const queueWords = useMemo(() => (queue?.tickets ?? []).map((t) => `${t.id}:${t.status}:${t.round}`).join(','), [queue]);
  // …and the same for a board card a ticket has: its column and its agent's
  // status (the ring and pill), its title and its latest detail (the dropdown).
  const boardWords = useMemo(() => cardWords(hostCards), [hostCards]);
  const links = (results: any[]) => {
    const rows = results.flatMap((r) => (r && !r.is_error ? filedBy(r.output) : []))
      // A folded run can file the same ticket twice: one card for it.
      .filter((f, i, all) => all.findIndex((x) => x.id === f.id) === i)
      .map((f, i) => {
        const card = cardsNow.current.find((c) => c.ustabasi_id === f.id);
        return (
          <CardLink key={f.id} index={i} ticket={f.id} column={filedLabel(f.id, cardsNow.current, queueNow.current, T)}
            status={filedStatus(f.id, cardsNow.current, queueNow.current)}
            title={card?.title ?? f.title} detail={card?.agent_detail || card?.summary || undefined}
            onPress={() => openTicket(f.id)} />
        );
      });
    return rows.length ? <TaskStack>{rows}</TaskStack> : null;
  };

  const sendQueuedNow = useCallback((seq: number) => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    void client.call('chat.send_now', { chat_id: id!, seq }).catch((e: any) =>
      alert(T('error'), errText(e?.code, e?.message)));
  }, [id, T]);

  const renderItem = useCallback(({ item }: { item: TimelineItem }) => {
    switch (item.kind as string) {
      case 'working':
        return <WorkingRow phase={item.data.phase} orb={item.data.orb} since={turnStart ?? Date.now()}
                 tokens={progress?.output_tokens} tools={progress?.open_tools} />;
      case 'thinking': return <ThinkingRow text={item.data.text} />;
      // No long-press wrapper on either bubble: long-press is the gesture that
      // starts a text selection, and a Pressable takes it first. Copying the
      // whole message is still one tap away — iOS offers Select All beside Copy
      // in the selection menu — and now part of a message can be taken too.
      case 'user': {
        const seq = item.key.startsWith('u') ? Number(item.key.slice(1)) : NaN;
        return <UserBubble text={item.data.text} attachments={item.data.attachments} queued={item.data.queued} held={item.data.held} onTicket={openTicket}
          deliveryState={item.data.delivery_state}
          onSendNow={item.data.queued && !item.data.held && Number.isInteger(seq) && seq > 0 && seq < firstVoice ? () => sendQueuedNow(seq) : undefined}
          from={item.data.from_chat ? String(item.data.from_name ?? '') : undefined}
          out={item.data.out} onOut={item.data.client_id ? () => onOutboxTap(item.data.client_id, item.data.error) : undefined} />;
      }
      case 'assistant':
        if (item.data.thinking) return <ThinkingRow text={item.data.thinking.trim().slice(-240)} />;
        {
          // Said without being asked: which routine it came from, as the panel labels it.
          const text = <AssistantText text={item.data.text} streaming={item.data.live} attachments={item.data.attachments} chatId={id} sentAt={item.ts} />;
          if (item.data.origin?.kind !== 'routine') return text;
          return (
            <View style={{ gap: 4 }}>
              <OriginLabel origin={item.data.origin} />
              {text}
            </View>
          );
        }
      case 'tool': return (
        <View style={{ gap: 8 }}>
          {widgetOf(item.data.tool, item.data.input, !!item.result && !item.result.is_error) ? (
            <CardBoundary fallback={<ToolCard id={item.data.id} tool={item.data.tool} input={item.data.input} result={item.result} />}>
              <Widget id={`${hostId ?? ''}:${id ?? ''}:${item.data.id ?? ''}`}
                tool={item.data.tool} input={item.data.input} shown answer={answers.get(item.data.id)}
                onSend={async (t) => {
                  try { await send(id!, t, []); }
                  catch (e: any) { alert(T('notSent'), e?.message || T('error')); throw e; }
                }} />
            </CardBoundary>
          ) : <ToolCard id={item.data.id} tool={item.data.tool} input={item.data.input} result={item.result} />}
          {links([item.result])}
        </View>
      );
      case 'tools': return (
        <View style={{ gap: 8 }}>
          <ToolGroup items={item.data} />
          {links((item.data as any[]).map((x) => x.result))}
        </View>
      );
      case 'approval': return (
        <ApprovalCard tool={item.data.tool} input={item.data.input} structured={item.data.structured} preview={item.data.preview} danger={item.data.danger} decision={item.decision ?? null} why={item.why ?? null} cwd={chat?.cwd} reason={item.data.reason}
          onDecide={(d, response) => respond(id!, item.data.request_id, d, response).catch((e) => {
            // A form says it in its own line; the plain card has a dialog. Both
            // are told it failed, so their buttons can be pressed again.
            if (!structuredInput(item.data.input, item.data.structured)) alert(T('error'), errText(e?.code, e?.message));
            throw e;
          })} />
      );
      case 'handover': return (
        <HandoverCard id={item.data.handover_id} reason={item.data.reason} url={item.data.url} title={item.data.title}
          closed={item.closed ?? null} onHold={setHeld}
          onExpand={() => router.push({ pathname: '/captcha', params: { id: item.data.handover_id, reason: item.data.reason, rpc: 'handover' } })} />
      );
      case 'done': return <TurnFooter cost={item.data.cost_usd} duration={item.data.duration_ms} usage={item.data.usage} stopReason={item.data.stop_reason} />;
      case 'error': return <TurnFooter error={item.data.message} />;
      case 'learned': return <LearnedNote actions={item.data.actions} />;
      case 'switch': return <SwitchNote to={item.data.to} until={item.data.until} label={toolLabel(item.data.provider, accountLabel(item.data.to))}
                              from={accountLabel(item.data.from)} window={fullest(item.data.from)} reason={item.data.reason} />;
      default: return null;
    }
  }, [id, respond, sendQueuedNow, firstVoice, T, accounts, limits, turnStart, progress, queueWords, boardWords, answers]); // eslint-disable-line react-hooks/exhaustive-deps

  const composerBottom = kbVisible ? 8 : Math.max(insets.bottom - 4, 10);

  if (historyDenied) return (
    <View style={{ flex: 1, backgroundColor: c.bg, paddingTop: insets.top + 24, paddingHorizontal: 20, gap: 16 }}>
      <Text>{T('historyDeniedBody')}</Text>
      <Pressable onPress={() => router.replace('/pair')}><Text>{T('pairConnect')}</Text></Pressable>
      <Pressable onPress={() => router.back()}><Text>{T('back')}</Text></Pressable>
    </View>
  );

  return (
    <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1, backgroundColor: c.bg }}>
      <GalleryProvider items={images}>
      {/* Header: back · the chat's title · call · more. Everything else about
          the chat (agent, mode, computer, folder, plan) is in the model sheet
          the composer's pill opens, and the usage ring sits beside that pill. */}
      <View style={{ paddingTop: insets.top + 2, paddingHorizontal: 10, paddingBottom: 10, flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between',
                     borderBottomWidth: 1, borderBottomColor: dim === 2 ? 'transparent' : c.line }}>
        <Pressable accessibilityLabel={T('back')} onPress={() => go(() => { if (router.canGoBack()) router.back(); else router.replace(PLACE_ROUTE.chat); })} hitSlop={6} style={({ pressed }) => [sq40, pressed && { opacity: 0.5 }]}>
          <Icon name="chevron_left" size={26} />
        </Pressable>
        {resident ? (
          // An agent's home is called what the agent is called, and drawn as
          // it: the character in the pose of what it is doing, its line under
          // its name. Both open the agent's own page.
          <Pressable accessibilityRole="button" accessibilityLabel={T('agAbout', { name: nameOf(resident) })}
            onPress={() => go(() => router.push({ pathname: '/agent', params: { id: resident.agent_id } }))}
            style={({ pressed }) => [{ flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 10 }, pressed && { opacity: 0.6 }]}>
            <AgentPicture r={resident} state={stateOf(resident)} size={56} />
            <View style={{ flex: 1, minWidth: 0, gap: 3 }}>
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 4 }}>
                <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 18, fontWeight: '600' }}>{nameOf(resident)}</Text>
                <Icon name="chevron_right" size={16} color={c.muted} />
              </View>
              <AgentLine r={resident} />
            </View>
          </Pressable>
        ) : (
        <View style={{ flex: 1, minWidth: 0, height: 40, alignItems: 'center', justifyContent: 'center' }}>
          <Text numberOfLines={1} style={{ fontSize: 16, fontWeight: '600' }}>{chat?.title || T('newChat')}</Text>
        </View>
        )}
        <View style={{ flexDirection: 'row', alignItems: 'center' }}>
          {/* A call from here talks to this chat; the chat list's button is the general call. */}
          {hostInfo?.talk === true && (
            <Pressable accessibilityLabel={T('mCall')} onPress={() => go(() => router.push({ pathname: '/talk', params: { chat: id } }))} hitSlop={6} style={({ pressed }) => [sq40, { marginRight: -6 }, pressed && { opacity: 0.5 }]}>
              <Icon name="call" size={21} />
            </Pressable>
          )}
          <Pressable ref={moreRef} accessibilityLabel={T('chatMenu')} onPress={() => void chatMenu()} hitSlop={6} style={({ pressed }) => [sq40, pressed && { opacity: 0.5 }]}>
            <Icon name="more_horiz" size={24} />
          </Pressable>
        </View>
      </View>

      {conn !== 'online' && <ConnectionBanner text={T('wReconnecting')} />}
      {(outboxRecovered || outboxError) && (
        <View accessibilityRole="alert" style={{ padding: 14, gap: 8, backgroundColor: c.card }}>
          <Text style={{ fontSize: 13, color: c.muted }}>{outboxError ? T('outStorageError', { error: outboxError }) : T('outRecovered')}</Text>
          <SmallButton title={T('close')} onPress={() => { void useStore.getState().dismissOutboxWarning().catch(err); }} />
        </View>
      )}

      <Animated.View style={{ flex: 1, opacity: dim === 1 ? 0.35 : dim === 2 ? 0.4 : 1 }}>
        <FlatList
          ref={listRef}
          data={data}
          inverted
          scrollEnabled={!held}
          keyExtractor={(it) => it.key}
          contentContainerStyle={{ paddingHorizontal: 14, paddingTop: 12, paddingBottom: 12, gap: 12, flexGrow: 1 }}
          keyboardDismissMode="interactive"
          keyboardShouldPersistTaps="handled"
          maintainVisibleContentPosition={{ minIndexForVisible: 0, autoscrollToTopThreshold: 80 }}
          onScrollToIndexFailed={onScrollToIndexFailed}
          scrollEventThrottle={100}
          onScroll={({ nativeEvent: n }) => setAway(n.contentOffset.y > n.layoutMeasurement.height)}
          initialNumToRender={20}
          windowSize={9}
          // The list is inverted, so its end is the top of the conversation:
          // getting near it is the moment to fetch the page above, before the
          // finger arrives there.
          onEndReached={() => { if (hasEarlier && conn === 'online') void loadEarlier(id!).catch(() => {}); }}
          onEndReachedThreshold={1.5}
          ListFooterComponent={loadingEarlier ? (
            <View style={{ alignItems: 'center', paddingVertical: 10 }}><Spinner size={16} track={c.spinTrack} /></View>
          ) : null}
          ListEmptyComponent={
            // A transcript that has not arrived is not an empty transcript —
            // and one that is not coming is not a slow one. Say which.
            !loaded ? (
              openError ? (
                <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 32, gap: 12, transform: [{ scaleY: -1 }] }}>
                  <Icon name="cloud_off" size={26} color={c.faint} />
                  <Text style={{ fontSize: 14, color: c.muted, textAlign: 'center' }}>{openError}</Text>
                  <SmallButton title={T('tryAgain')} onPress={() => setTryCount((n) => n + 1)} />
                </View>
              ) : (
                <View style={{ transform: [{ scaleY: -1 }], paddingTop: 4 }}><TranscriptSkeleton /></View>
              )
            ) : (
              <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 32, gap: 8, transform: [{ scaleY: -1 }] }}>
                <Text style={{ fontSize: 22, fontWeight: '600', letterSpacing: em(22, -0.01), textAlign: 'center' }}>
                  {T(helloKey, { name: ownerName ? `, ${ownerName}` : '' })}
                </Text>
              </View>
            )
          }
          renderItem={renderItem}
        />
        {away && (
          <Pressable accessibilityRole="button" accessibilityLabel={T('toLatest')} hitSlop={6}
            // At once, not a glide: a message arriving during one moves the end,
            // and it stopped short of it.
            onPress={() => listRef.current?.scrollToOffset({ offset: 0, animated: false })}
            style={({ pressed }) => [{ position: 'absolute', right: 14, bottom: 12, width: 40, height: 40, borderRadius: 20,
                                       alignItems: 'center', justifyContent: 'center', backgroundColor: c.card,
                                       borderWidth: 1, borderColor: c.lineStrong, boxShadow: c.shadow.raised }, pressed && { opacity: 0.6 }]}>
            <Icon name="arrow_downward" size={20} />
          </Pressable>
        )}
      </Animated.View>

      {toast && (
        <View pointerEvents="none" style={{ position: 'absolute', alignSelf: 'center', bottom: composerBottom + 110, flexDirection: 'row', alignItems: 'center', gap: 8,
                                            backgroundColor: c.ink, borderRadius: 999, paddingVertical: 9, paddingHorizontal: 16,
                                            boxShadow: c.shadow.raised }}>
          <Icon name="inventory_2" size={18} color={c.onInk} />
          <Text style={{ fontSize: 14, fontWeight: '500', color: c.onInk }}>{toast}</Text>
        </View>
      )}

      <ChatComposer
        ref={composerRef}
        chatId={id!}
        online={online}
        dot={dot}
        busy={!!busy}
        bottom={composerBottom}
        modelLabel={modelLabel}
        effortLabel={effortLabel}
        accountId={chat?.account_id}
        provider={chat?.provider}
        planLabel={planLabel}
        onOpenModelSheet={openModelSheet}
        onLimitsOpenChange={onLimitsOpenChange}
        onSpoken={onSpoken}
      />

      {/* What is about to happen if the finger lets go. Drawn over everything
          and touchable by nothing: a drag in flight belongs to the system. */}
      {dropping && (
        <View pointerEvents="none" style={[StyleSheet.absoluteFill, { backgroundColor: c.veil, padding: 24, alignItems: 'center', justifyContent: 'center' }]}>
          <View style={{ width: '100%', height: '100%', borderWidth: 2, borderStyle: 'dashed', borderColor: c.ink, borderRadius: 34, alignItems: 'center', justifyContent: 'center', gap: 12 }}>
            <Icon name="download" size={44} />
            <Text style={{ fontSize: 20, fontWeight: '600' }}>{T('dropHere')}</Text>
            <Text style={{ fontSize: 13, color: c.muted }}>{T('dropHint', { host: hostName })}</Text>
          </View>
        </View>
      )}
      </GalleryProvider>
    </KeyboardAvoidingView>
  );
}

const sq40 = { width: 40, height: 40, alignItems: 'center', justifyContent: 'center' } as const;

/** `/chat/<id>`: the conversation the address names. */
export default function ChatRoute() {
  const { id, at, since } = useLocalSearchParams<{ id: string; at?: string; since?: string }>();
  return <Conversation id={id!} at={at} since={since} />;
}
