import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Animated, AppState, FlatList, Image as RNImage, Keyboard, KeyboardAvoidingView, Modal, Platform, Pressable, StyleSheet, View, type TextInput as RNTextInput } from 'react-native';
import { useLocalSearchParams, useRouter, useFocusEffect } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import * as ImagePicker from 'expo-image-picker';
import * as DocumentPicker from 'expo-document-picker';
import * as Haptics from 'expo-haptics';
import { AudioModule, RecordingPresets, setAudioModeAsync, useAudioRecorder, useAudioRecorderState } from 'expo-audio';
import { useShallow } from 'zustand/react/shallow';
import { buildTimeline, fileUrl, useStore, useT, type Attachment, type TimelineItem } from '../../src/store';
import type { CliAccount } from '../../src/protocol';
import { useNavGuard } from '../../src/nav';
import { useFileDrop, type DroppedFile } from '../../modules/drop-target';
import { getOpenChat, isProtectedChat, onJumpInChat, setChatOnScreen, setOpenChat } from '../../src/push';
import { PLACE_ROUTE } from '../../src/shell';
import { LimitsRing } from '../../src/components/limits';
import { em, useColors } from '../../src/theme';
import { Icon, SmallButton, Spinner, Text, TextInput } from '../../src/components/ui';
import { alert, measure, openMenu, prompt, replaceMenu, type MenuItem } from '../../src/components/overlay';
import { Sheet, useSheet } from '../../src/components/sheet';
import { GalleryProvider } from '../../src/components/media';
import { isPhoto } from '../../src/media-size';
import { tailCwd, tilde } from '../../src/components/pickers';
import { CardBoundary, Widget } from '../../src/components/widget';
import { widgetOf } from '../../src/widgets';
import { chatOptionAnswers } from '../../src/option-answers';
import { orbOfTool, orbOfTurn } from '../../src/orb';
import { ApprovalCard, AssistantText, CardLink, ConnectionBanner, FiledRule, LearnedNote, SwitchNote, ThinkingRow, ToolCard, ToolGroup, TaskStack, TranscriptSkeleton, TurnFooter, UserBubble, WorkingRow } from '../../src/components/chat';
import { useDivanView, useQueueWhile } from '../../src/queue';
import { client } from '../../src/ws';
import { PressWatch } from '../../src/press';
import { filedBy, filedLabel, filedUnder, ticketRoute } from '../../src/filed';
import { cardWords, filedStatus } from '../../src/task-row';
import { errText, type Key } from '../../src/i18n';
import { unseen } from '../../src/light';
import { delivered } from '../../src/outbox';
import { anchorKey, nameOf, stateOf } from '../../src/roster';
import { useDictation } from '../../src/use-dictation';
import { AgentLine, AgentPicture, OriginLabel } from '../../src/components/agents';
import { HandoverCard } from '../../src/components/handover';

const HELLOS: Key[] = ['hello1', 'hello2', 'hello3', 'hello4', 'hello5', 'hello6'];

/** What the tools call a tier, written the way the billing page writes it.
 *  Anything unrecognised is title-cased rather than dropped: a plan we have
 *  never heard of is still the plan the message is being charged to. */
const PLAN_NAMES: Record<string, string> = {
  max: 'Max', pro: 'Pro', plus: 'Plus', team: 'Team', enterprise: 'Enterprise',
  free: 'Free', api: 'API', business: 'Business',
};
function planName(account: CliAccount | undefined, provider: string | undefined): string {
  const p = (account?.plan ?? '').trim();
  if (p) return PLAN_NAMES[p] ?? p.replace(/[_-]+/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase());
  // No tier from the tool — the account's own name still answers "which
  // sign-in is this", which is more than the vendor's name ever does.
  if (account && !account.is_default && account.label.trim()) return account.label.trim();
  return provider === 'codex' ? 'Codex' : 'Claude';
}

const WINDOW_WORDS: Record<string, Key> = { five_hour: 'win5h', seven_day: 'winWeekly', seven_day_opus: 'winWeeklyOpus', seven_day_sonnet: 'winWeeklySonnet' };

function fmt(sec: number) { const s = Math.max(0, Math.floor(sec)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; }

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
  const agentMarks = useStore((s) => s.agentMarks);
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
  const groups = useStore((s) => s.groups);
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
  const { openChat, peekChat, loadEarlier, send, retrySend, discardSend, interrupt, respond, uploadAttachment, updateChat, deleteChat, createGroup, settleLive, loadAccounts } =
    useStore(useShallow((s) => ({
      openChat: s.openChat, peekChat: s.peekChat, loadEarlier: s.loadEarlier, send: s.send, retrySend: s.retrySend, discardSend: s.discardSend, interrupt: s.interrupt, respond: s.respond,
      uploadAttachment: s.uploadAttachment, updateChat: s.updateChat, deleteChat: s.deleteChat,
      createGroup: s.createGroup, settleLive: s.settleLive, loadAccounts: s.loadAccounts,
    })));
  const [text, setText] = useState('');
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
  const [pending, setPending] = useState<Attachment[]>([]);
  const [uploading, setUploading] = useState(0);
  const [attachOpen, setAttachOpen] = useState(false);
  const [dropping, setDropping] = useState(false);
  const [onScreen, setOnScreen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [kbVisible, setKbVisible] = useState(false);
  const [dim, setDim] = useState<0 | 1 | 2>(0);   // 1: the chat menu is open, 2: the limits card
  const listRef = useRef<FlatList>(null);
  const inputRef = useRef<RNTextInput>(null);
  const moreRef = useRef<View>(null);

  /** iOS keeps its own copy of the field's text while autocorrect is mid-word,
   *  and a bare `setText('')` loses the race with it — the message goes out but
   *  the native view puts the old string straight back. Clearing the native
   *  field too is what actually empties the composer. */
  function clearComposer() { setText(''); inputRef.current?.clear(); }

  const recorder = useAudioRecorder({ ...RecordingPresets.HIGH_QUALITY, isMeteringEnabled: true });
  const rec = useAudioRecorderState(recorder, 120);
  const [recording, setRecording] = useState(false);
  const levels = useRef<number[]>([]);
  useEffect(() => {
    if (!recording) { levels.current = []; return; }
    const m = rec.metering ?? -160;              // dBFS, roughly -60..0
    const v = Math.max(0, Math.min(1, (m + 50) / 50));
    levels.current = [...levels.current.slice(-27), v];
  }, [rec.durationMillis, recording]); // eslint-disable-line react-hooks/exhaustive-deps

  // The mic dictates into the box where the computer can (use-dictation.ts):
  // a tap starts it with a sound, words appear as they are said, a second
  // tap stops it. Holding the mic still records a voice note.
  // Development: `?dictateFile=/path/to.wav` dictates a recording, as the
  // call screen's `file` does (daemon/scripts/dictate_phone.py is the same
  // thing without a phone). `&dictateTap=MS&dictateStopAfter=MS` also taps
  // the mic MS after the screen can dictate and taps it off MS after it
  // listens, which is how a simulator with nobody at it times the two taps.
  const { dictateFile, dictateTap, dictateStopAfter } = useLocalSearchParams<{ dictateFile?: string; dictateTap?: string; dictateStopAfter?: string }>();
  const dictation = useDictation({
    chatId: id, text, setText, audioFile: __DEV__ && typeof dictateFile === 'string' ? dictateFile : null,
    onProblem: (why) => alert(T('error'), why === 'microphone' ? T('talkNoMic') : why === 'lost' ? T('dictateLost') : T('dictateFailed', { why })),
  });
  const devTapped = useRef(false);
  useEffect(() => {
    if (!__DEV__ || !dictateTap || !dictation.available || conn !== 'online' || devTapped.current) return;
    devTapped.current = true;
    const t = setTimeout(() => void dictation.start(), Number(dictateTap) || 0);
    return () => clearTimeout(t);
  }, [dictateTap, dictation.available, conn]); // eslint-disable-line react-hooks/exhaustive-deps
  const devStopping = useRef(false);
  useEffect(() => {
    if (!__DEV__ || !dictateStopAfter || dictation.phase !== 'listening' || devStopping.current) return;
    devStopping.current = true;
    setTimeout(() => dictation.stop(), Number(dictateStopAfter) || 0);
  }, [dictateStopAfter, dictation.phase]); // eslint-disable-line react-hooks/exhaustive-deps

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
  // Whether the computer has history above what is on screen, and whether a
  // page of it is on its way.
  const hasEarlier = useStore((s) => !!s.truncated?.[id!]);
  const hasLater = useStore((s) => !!s.later?.[id!]);
  const loadLater = useStore((s) => s.loadLater);
  const loadingEarlier = useStore((s) => !!s.earlier?.[id!]);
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
  // A message that has left the composer counts even before its event comes
  // back: the answer is on its way, and the chat is no longer unused.
  const spokenTo = useRef(false);
  // Read the store at the moment of leaving rather than a value captured while
  // rendering. An unmount the user did not ask for — the stack being popped by
  // a notification tap — arrives after the last render, and a stale "this is
  // empty" from before the first message deleted chats out from under it.
  useEffect(() => () => {
    if (spokenTo.current || isProtectedChat(id!)) return;
    const st = useStore.getState();
    const ch = st.chats[id!];
    const empty = !!st.loadedChats[id!] && !st.busy[id!] && !st.live[id!]
      && (st.events[id!]?.length ?? 0) === 0
      && (ch?.total_cost_usd ?? 0) === 0
      && ch?.title === 'New chat';
    if (empty) void st.deleteChat(id!).catch(() => {});
  }, [id]);

  const items = useMemo(() => buildTimeline(events || []), [events]);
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
      const lastTool = [...items].reverse().find((i) => i.kind === 'tool' && !i.result);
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

  // ── sending ────────────────────────────────────────────────────────────
  async function sendNow(t: string, atts: Attachment[]) {
    const voice = atts.find((a) => a.kind === 'audio');
    const body = t || voice?.transcript || (voice ? T('voiceMessage') : T('lookAtFile'));
    // Into the outbox, which delivers it whenever the computer can be reached:
    // a connection that is coming back is not a reason to say anything. Only
    // a phone paired with no computer at all gets here with an error.
    try { await send(id!, body, atts); }
    catch (e: any) {
      alert(T('notSent'), e?.message ? `${T('notSentBody')}\n${e.message}` : T('notSentBody'));
      setText((current) => current ? `${t}\n${current}` : t);
      setPending((current) => [...atts, ...current]);
    }
  }
  /** A message given up on: try it again, or take it back into the composer. */
  function onOutboxTap(clientId: string, error?: string | null) {
    alert(T('outFailedTitle'), error || T('notSentBody'), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('outDiscard'), style: 'destructive', onPress: () => {
          void discardSend(clientId).then((m) => {
            if (!m) return;
            // Back into the composer, unless something new is already there.
            setText((cur) => (cur.trim() ? cur : m.text));
            setPending((p) => (p.length ? p : m.attachments as Attachment[]));
          }).catch(err);
        } },
      { text: T('outRetry'), onPress: () => { void retrySend(clientId).catch(err); } },
    ]);
  }
  // The send button, watched from underneath (press.ts): a tap that lands on
  // it and that no press follows still sends, and says what was seen of it.
  const onSendRef = useRef<() => Promise<void>>(async () => {});
  const sendRect = useRef<View>(null);
  const sendWatch = useRef<PressWatch | null>(null);
  if (!sendWatch.current) {
    sendWatch.current = new PressWatch({
      onLost: (seen) => {
        void onSendRef.current();
        // Where the button is, as the layout knows it, beside where the finger
        // was: a tap inside the button that a stale measurement put outside it
        // is one of the three suspects.
        const tell = (rect: number[] | null) => {
          void client.call('client.note', { kind: 'send.lost', data: { ...seen, rect } }, 5000).catch(() => {});
        };
        const view = sendRect.current;
        if (view?.measureInWindow) view.measureInWindow((x, y, w, h) => tell([x, y, w, h].map(Math.round)));
        else tell(null);
      },
    });
  }
  useEffect(() => () => sendWatch.current?.stop(), []);
  async function onSend() {
    const t = text.trim();
    if (!t && pending.length === 0) return;
    const atts = pending;
    clearComposer(); setPending([]);
    spokenTo.current = true;
    await sendNow(t, atts);
  }
  onSendRef.current = onSend;

  // ── attachments ────────────────────────────────────────────────────────
  async function addAssets(assets: { uri: string; fileName?: string | null; duration?: number | null }[]) {
    let left = assets.length;
    setUploading((n) => n + left);
    try {
      for (const a of assets) {
        const name = a.fileName || a.uri.split('/').pop() || `file-${Date.now()}`;
        try {
          const up = await uploadAttachment(id!, a.uri, name);
          setPending((p) => [...p, { ...up, name, duration: a.duration != null ? a.duration / 1000 : undefined }]);
        } finally { left -= 1; setUploading((n) => Math.max(0, n - 1)); }
      }
    } catch (e: any) {
      // Only this batch's own uploads are given up on; another batch still
      // in flight keeps Send waiting for it.
      alert(T('uploadFailed'), e.message);
      const rest = left;
      setUploading((n) => Math.max(0, n - rest));
    }
  }
  // PHPicker needs no library permission; only the camera does.
  const pickPhotos = async () => { const r = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images'], quality: 0.85, allowsMultipleSelection: true, selectionLimit: 4 }); if (!r.canceled) await addAssets(r.assets); };
  const pickVideo = async () => { const r = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['videos'], videoMaxDuration: 120 }); if (!r.canceled) await addAssets(r.assets); };
  const takePhoto = async () => {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) { alert(T('noPermission'), T('photosDenied')); return; }
    const r = await ImagePicker.launchCameraAsync({ quality: 0.85 });
    if (!r.canceled) await addAssets(r.assets);
  };
  const pickFile = async () => { const r = await DocumentPicker.getDocumentAsync({ multiple: false, copyToCacheDirectory: true }); if (!r.canceled) await addAssets(r.assets.map((a) => ({ uri: a.uri, fileName: a.name }))); };
  /** Dragged in from another app — a screenshot out of Photos, a PDF out of
   *  Files. iOS has already copied it somewhere we can read, so it joins the
   *  queue the picker fills: uploaded now, sent when the message is. Only
   *  while this chat is the one on screen; a drop belongs to what you are
   *  looking at. */
  const onDropped = useCallback((files: DroppedFile[]) => {
    setDropping(false);
    if (!files.length) return;
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    void addAssets(files.map((f) => ({ uri: f.uri, fileName: f.name })));
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  const onDragEnter = useCallback(() => setDropping(true), []);
  const onDragExit = useCallback(() => setDropping(false), []);
  useFileDrop(onScreen, { onDrop: onDropped, onEnter: onDragEnter, onExit: onDragExit });

  const attachActions: AttachAction[] = [
    { key: 'photos', label: T('photos'), icon: 'photo_library', run: pickPhotos },
    { key: 'camera', label: T('camera'), icon: 'photo_camera', run: takePhoto },
    { key: 'video', label: T('video'), icon: 'videocam', run: pickVideo },
    { key: 'file', label: T('file'), icon: 'draft', run: pickFile },
  ];

  // ── voice ──────────────────────────────────────────────────────────────
  async function startRecording() {
    try {
      const perm = await AudioModule.requestRecordingPermissionsAsync();
      if (!perm.granted) { alert(T('noPermission'), T('micDenied')); return; }
      await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
      await recorder.prepareToRecordAsync();
      recorder.record();
      setRecording(true);
      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    } catch (e: any) { setRecording(false); alert(T('error'), e?.message ?? String(e)); }
  }
  async function stopRecording(sendIt: boolean) {
    const seconds = Math.max(rec.durationMillis, recorder.currentTime * 1000) / 1000;
    try { await recorder.stop(); } catch {}
    setRecording(false);
    await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => {});
    const uri = recorder.uri;
    if (!sendIt || !uri || seconds < 0.5) return;
    setUploading((n) => n + 1);
    try {
      const up = await uploadAttachment(id!, uri, `voice-${Date.now()}.m4a`);
      const att: Attachment = { ...up, kind: 'audio', duration: seconds };
      spokenTo.current = true;
      await sendNow(text.trim(), [...pending, att]);
      clearComposer(); setPending([]);
    } catch (e: any) { alert(T('uploadFailed'), e.message); }
    finally { setUploading((n) => Math.max(0, n - 1)); }
  }

  const openModelSheet = () => go(() => router.push({ pathname: '/model-sheet', params: { id } }));

  // ── chat menu ──────────────────────────────────────────────────────────
  const err = (e: any) => alert(T('error'), e?.message ?? String(e));
  function moveItems(): MenuItem[] {
    if (!chat) return [];
    const newGroup = () => prompt({
      title: T('newGroupTitle'), placeholder: T('groupName'), confirm: T('create'), cancel: T('cancel'),
      submit: async (n) => { if (!n.trim()) return T('groupNameEmpty'); const g = await createGroup(n.trim()); await updateChat(chat.id, { group_id: g.id } as any); },
    });
    return [
      { kind: 'back', label: T('moveToGroup'), onPress: () => replaceMenu(menuItems()) },
      ...groups.map((g) => ({ label: g.name, checked: g.id === chat.group_id, onPress: () => void updateChat(chat.id, { group_id: g.id } as any).catch(err) })),
      { kind: 'divider' as const },
      { label: T('noGroup'), onPress: () => void updateChat(chat.id, { group_id: null, project_id: '' }).catch(err) },
      { label: T('newGroupAction'), icon: 'add', onPress: newGroup },
    ];
  }
  function menuItems(): MenuItem[] {
    if (!chat) return [];
    return [
      { label: T('rename'), icon: 'edit', onPress: () => prompt({
          title: T('renameChat'), value: chat.title, placeholder: T('chatName'), confirm: T('save'), cancel: T('cancel'),
          submit: async (t) => { if (t.trim()) await updateChat(chat.id, { title: t.trim().slice(0, 60) } as any); },
        }) },
      { label: T('moveToGroup'), icon: 'folder_open', submenu: true, onPress: () => replaceMenu(moveItems()) },
      { label: chat.pinned ? T('unpin') : T('pin'), icon: chat.pinned ? 'keep_off' : 'keep', onPress: () => void updateChat(chat.id, { pinned: chat.pinned ? 0 : 1 } as any).catch(err) },
      { label: chat.archived ? T('unarchive') : T('archiveAction'), icon: chat.archived ? 'unarchive' : 'inventory_2', onPress: () => {
          updateChat(chat.id, { archived: chat.archived ? 0 : 1 } as any)
            .then(() => { if (!chat.archived) { showToast(T('archived')); setTimeout(() => { if (router.canGoBack()) router.back(); else router.replace(PLACE_ROUTE.chat); }, 400); } })
            .catch(err);
        } },
      { label: T('chatSettingsItem'), icon: 'tune', onPress: () => go(() => router.push({ pathname: '/chat-settings', params: { id } })) },
      { kind: 'divider' },
      { label: T('deleteChat'), icon: 'delete', danger: true, onPress: () => alert(T('deleteChat'), T('deleteChatBody'), [
          { text: T('cancel'), style: 'cancel' },
          { text: T('delete'), style: 'destructive', onPress: () => {
              if (router.canGoBack()) router.back(); else router.replace(PLACE_ROUTE.chat);
              deleteChat(chat.id).catch(err);
            } }]) },
    ];
  }
  async function chatMenu() {
    if (!chat) return;
    const anchor = await measure(moreRef);
    setDim(1);
    openMenu({ anchor, align: 'right', width: 236, items: menuItems(), onClose: () => setDim(0) });
  }

  const online = conn === 'online';
  const dot = online ? c.ok : conn === 'connecting' ? c.warn : c.lineStrong;
  // Not tied to the connection: a message typed with none goes into the outbox
  // and leaves when the computer is back (#292). Attachments and voice notes
  // still need it, to be uploaded first, and say so by being greyed out.
  const canSend = (!!text.trim() || pending.length > 0) && uploading === 0;
  const modelLabel = chat ? (catalog?.[chat.provider]?.models.find((m) => m.id === chat.model)?.label ?? chat.model) : '';
  const effortLabel = chat?.effort === 'medium' ? 'med' : chat?.effort;
  const account = useMemo(
    () => (chat ? accounts.find((a) => a.id === (chat.account_id || `default-${chat.provider}`)) : undefined),
    [accounts, chat?.account_id, chat?.provider]); // eslint-disable-line react-hooks/exhaustive-deps
  const planLabel = planName(account, chat?.provider);
  // Two sign-ins on one tool means the tier alone no longer says which one is
  // being spent; the account's name does.
  const planSub = useMemo(() => {
    const same = accounts.filter((a) => a.provider === chat?.provider && a.logged_in);
    return same.length > 1 && account?.plan && account.label !== planLabel ? (account.is_default ? T('ownShort') : account.label) : undefined;
  }, [accounts, account, chat?.provider, planLabel, T]);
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
  const fullest = (accId?: string | null) => {
    const w = [...(limits[accId || ''] ?? [])].sort((a, b) => (b.utilization ?? 0) - (a.utilization ?? 0))[0];
    return w && WINDOW_WORDS[w.window] ? T(WINDOW_WORDS[w.window]) : undefined;
  };

  // HANDOVER §4.8: where Hermes filed this conversation, and the cards it filed.
  const view = useDivanView();
  const filed = filedUnder(view.projects, host?.id, chat?.project_id);
  const cardsNow = useRef(view.cards);
  cardsNow.current = view.cards;
  const openTicket = (n: number) => go(() => router.push(ticketRoute(cardsNow.current, n)));
  // A ticket filed with no board card says its own status in the queue, so the
  // queue is asked while this chat has filed anything — once for the screen.
  const filesTickets = useMemo(() => (events ?? []).some((e: any) =>
    e.event === 'tool.result' && !e.data?.is_error && !!filedBy(e.data?.output)), [events]);
  const queue = useQueueWhile(filesTickets);
  const queueNow = useRef(queue);
  queueNow.current = queue;
  // The rows are drawn by a memoised renderItem; this changes only when some
  // ticket's status does, which is when a chip has a new word to show.
  const queueWords = useMemo(() => (queue?.tickets ?? []).map((t) => `${t.id}:${t.status}:${t.round}`).join(','), [queue]);
  // …and the same for a board card a ticket has: its column and its agent's
  // status (the ring and pill), its title and its latest detail (the dropdown).
  const boardWords = useMemo(() => cardWords(view.cards), [view.cards]);
  const links = (results: any[]) => {
    const rows = results.map((r) => (r && !r.is_error ? filedBy(r.output) : null))
      .filter((f): f is NonNullable<typeof f> => !!f)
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
      case 'user': return <UserBubble text={item.data.text} attachments={item.data.attachments} queued={item.data.queued} onTicket={openTicket}
                                      out={item.data.out} onOut={item.data.client_id ? () => onOutboxTap(item.data.client_id, item.data.error) : undefined} />;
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
              <Widget tool={item.data.tool} input={item.data.input} shown answer={answers.get(item.data.id)}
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
        <ApprovalCard tool={item.data.tool} input={item.data.input} preview={item.data.preview} danger={item.data.danger} decision={item.decision ?? null} why={item.why ?? null} cwd={chat?.cwd}
          onDecide={(d, response) => respond(id!, item.data.request_id, d, response).catch((e) => {
            if (item.data.input?.kind === 'mcp_elicitation' || item.data.input?.kind === 'user_input') throw e;
            alert(T('error'), errText(e?.code, e?.message));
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
      case 'switch': return <SwitchNote to={item.data.to} until={item.data.until} label={accountLabel(item.data.to)}
                              from={accountLabel(item.data.from)} window={fullest(item.data.from)} reason={item.data.reason} />;
      default: return null;
    }
  }, [id, respond, T, accounts, limits, turnStart, progress, queueWords, boardWords, answers]); // eslint-disable-line react-hooks/exhaustive-deps

  const agentMark = chat?.agent_id ? agentMarks?.[chat.agent_id] ?? null : null;
  const meta = !online ? (conn === 'connecting' ? T('connecting') : T('offline')) : chat?.perm_mode;
  const metaColor = !online ? c.warn : chat?.perm_mode === 'bypass' ? c.accentText : c.muted;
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
      {/* Header: back · plan chip (what this is being billed to) · more.
          The model moved down into the composer, where it is chosen. */}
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
              {chat && (
                <Text mono numberOfLines={1} ellipsizeMode="head" style={{ fontSize: 11, color: metaColor }}>
                  {online ? hostName : meta} · {tailCwd(chat.cwd)}
                </Text>
              )}
            </View>
          </Pressable>
        ) : (
        /* The meta line may run a little under the two buttons: their glyphs
           sit in the middle of 40 pt squares, and the path is worth the room. */
        <View style={{ flex: 1, alignItems: 'center', gap: 5, minWidth: 0, marginHorizontal: -8 }}>
          <LimitsRing chatId={id} accountId={chat?.account_id} provider={chat?.provider} label={planLabel} sub={planSub} dot={dot}
            onOpenChange={(o) => setDim(o ? 2 : 0)} />
          {chat && (
            // State and computer first, because both are short and neither has
            // anywhere else to be read. The path gives way when the line runs
            // out, and gives way at the head: a path is identified by its tail.
            // The agent leads and never gives way: which one is answering —
            // Hermes or the coach — is the first thing asked of a chat (23 Nov 2026).
            <View style={{ flexDirection: 'row', alignItems: 'center', maxWidth: '100%', gap: 4 }}>
              {!!agentMark && (
                <Text numberOfLines={1} style={{ fontSize: 11, fontWeight: '600', color: c.text2, flexShrink: 0 }}>
                  {agentMark.glyph} {agentMark.label} ·
                </Text>
              )}
              <Text mono numberOfLines={1} ellipsizeMode="head" style={{ fontSize: 11, color: metaColor, flexShrink: 1 }}>
                {meta} · {hostName} · {tailCwd(chat.cwd)}
              </Text>
            </View>
          )}
        </View>
        )}
        <View style={{ flexDirection: 'row', alignItems: 'center' }}>
          {resident && (
            <LimitsRing compact chatId={id} accountId={chat?.account_id} provider={chat?.provider} label={planLabel} sub={planSub} dot={dot}
              onOpenChange={(o) => setDim(o ? 2 : 0)} />
          )}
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

      {/* The rule says where Hermes filed this one. */}
      {!!filed && (
        <View style={{ paddingHorizontal: 14, paddingTop: 4 }}>
          <FiledRule project={filed} />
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
          initialNumToRender={20}
          windowSize={9}
          // The list is inverted, so its end is the top of the conversation:
          // getting near it is the moment to fetch the page above, before the
          // finger arrives there.
          onEndReached={() => { if (hasEarlier && conn === 'online') void loadEarlier(id!).catch(() => {}); }}
          onEndReachedThreshold={1.5}
          ListHeaderComponent={hasLater ? (
            <SmallButton title={T('loadNewer')} onPress={() => {
              if (conn === 'online') void loadLater(id!).catch(() => {});
            }} />
          ) : null}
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
                {chat && (
                  <Text style={{ fontSize: 13, color: c.muted, textAlign: 'center' }}>
                    {T('worksInLabel')}<Text mono style={{ color: c.text2 }}>{tilde(chat.cwd)}</Text>
                  </Text>
                )}
              </View>
            )
          }
          renderItem={renderItem}
        />
      </Animated.View>

      {toast && (
        <View pointerEvents="none" style={{ position: 'absolute', alignSelf: 'center', bottom: composerBottom + 110, flexDirection: 'row', alignItems: 'center', gap: 8,
                                            backgroundColor: c.ink, borderRadius: 999, paddingVertical: 9, paddingHorizontal: 16,
                                            boxShadow: c.shadow.raised }}>
          <Icon name="inventory_2" size={18} color={c.onInk} />
          <Text style={{ fontSize: 14, fontWeight: '500', color: c.onInk }}>{toast}</Text>
        </View>
      )}

      {/* Composer */}
      <View style={{ paddingHorizontal: 10, paddingBottom: composerBottom, gap: 8 }}>
        {(pending.length > 0 || uploading > 0) && (
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, alignItems: 'center', paddingHorizontal: 4, paddingTop: 6 }}>
            {/* A picture waiting to be sent is shown as the picture. The name of
                a photo out of the camera roll says nothing about which one it is. */}
            {pending.map((a) => a.kind === 'image' ? (
              <View key={a.path} style={{ width: 56, height: 56 }}>
                <View style={{ width: 56, height: 56, borderRadius: 12, overflow: 'hidden', backgroundColor: c.fill }}>
                  <RNImage source={{ uri: a.localUri || fileUrl(a.view || a.path) || undefined }} style={StyleSheet.absoluteFill} resizeMode="cover" />
                </View>
                <Pressable onPress={() => setPending((p) => p.filter((x) => x.path !== a.path))} hitSlop={8}
                  style={{ position: 'absolute', top: -6, right: -6, width: 20, height: 20, borderRadius: 10, backgroundColor: c.ink, alignItems: 'center', justifyContent: 'center' }}>
                  <Icon name="close" size={14} weight={400} color={c.onInk} />
                </Pressable>
              </View>
            ) : (
              <Pressable key={a.path} onPress={() => setPending((p) => p.filter((x) => x.path !== a.path))}
                style={{ flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: c.card, borderWidth: 1, borderColor: c.line, borderRadius: 12, paddingHorizontal: 10, height: 56 }}>
                <Icon name={a.kind === 'video' ? 'videocam' : a.kind === 'audio' ? 'mic' : 'draft'} size={20} weight={400} color={c.muted} />
                <View>
                  <Text numberOfLines={1} style={{ fontSize: 13, fontWeight: '500', maxWidth: 180 }}>{a.name}</Text>
                  {!!a.size && <Text mono style={{ fontSize: 10.5, color: c.faint }}>{fmtSize(a.size)}</Text>}
                </View>
              </Pressable>
            ))}
            {Array.from({ length: uploading }).map((_, i) => (
              <View key={`up${i}`} style={{ width: 56, height: 56, borderRadius: 12, backgroundColor: c.fill, alignItems: 'center', justifyContent: 'center' }}>
                <Spinner size={18} track={c.spinTrack} />
              </View>
            ))}
          </View>
        )}
        {recording ? (
          <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong, borderRadius: 28, padding: 6, flexDirection: 'row', alignItems: 'center', gap: 10 }}>
            <Pressable onPress={() => void stopRecording(false)} style={{ width: 40, height: 40, borderRadius: 20, backgroundColor: c.line, alignItems: 'center', justifyContent: 'center' }}>
              <Icon name="close" size={22} weight={400} color={c.text2} />
            </Pressable>
            <View style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: c.danger }} />
            <Text mono style={{ fontSize: 14, fontWeight: '500' }}>{fmt(rec.durationMillis / 1000)}</Text>
            <View style={{ flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', height: 28 }}>
              {Array.from({ length: 28 }, (_, i) => {
                const have = levels.current.length;
                const v = i >= 28 - have ? levels.current[have - (28 - i)] ?? 0 : null;
                const hgt = v == null ? 4 : 4 + v * 22;
                const col = v == null ? c.lineStrong : hgt >= 17 ? c.ink : hgt >= 12 ? c.text2 : hgt >= 8 ? c.muted : c.faint;
                return <View key={i} style={{ width: 2.5, height: hgt, borderRadius: 2, backgroundColor: col }} />;
              })}
            </View>
            <Pressable onPress={() => void stopRecording(true)} style={{ width: 40, height: 40, borderRadius: 20, backgroundColor: c.accent, alignItems: 'center', justifyContent: 'center' }}>
              <Icon name="check" size={22} weight={500} color="#FFFFFF" />
            </Pressable>
          </View>
        ) : (
          <View style={{ backgroundColor: online ? c.card : c.fill, borderWidth: 1, borderColor: c.lineStrong, borderRadius: 26, padding: 8, gap: 6, boxShadow: c.shadow.card }}>
            <TextInput
              ref={inputRef}
              value={text} onChangeText={setText} placeholder={online ? T('message') : T('noConnection')}
              // The box is the dictation's while it runs (use-dictation.ts):
              // a word typed now would be written over by the next one heard.
              editable={!dictation.active}
              multiline numberOfLines={Platform.OS === 'web' ? 1 : undefined}
              style={{ fontSize: 15, paddingVertical: 4, paddingHorizontal: 8, minHeight: 26, maxHeight: 160 }}
            />
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
              <Pressable accessibilityLabel={T('attach')} onPress={() => setAttachOpen(true)} disabled={!online || uploading > 0}
                style={{ width: 34, height: 34, borderRadius: 17, backgroundColor: c.fill, alignItems: 'center', justifyContent: 'center', opacity: online ? 1 : 0.45 }}>
                <Icon name="add" size={20} weight={400} />
              </Pressable>
              {/* The model sits where it is picked, one tap from the message
                  being written with it. */}
              <Pressable onPress={openModelSheet} disabled={!online}
                style={{ flexDirection: 'row', alignItems: 'center', gap: 4, borderWidth: 1, borderColor: c.line, borderRadius: 999, paddingVertical: 6, paddingHorizontal: 10, opacity: online ? 1 : 0.45 }}>
                <Text mono numberOfLines={1} style={{ fontSize: 11.5, color: c.text2 }}>{[modelLabel || '…', effortLabel].filter(Boolean).join(' · ')}</Text>
                <Icon name="expand_more" size={14} color={c.text2} />
              </Pressable>
              <View style={{ flex: 1 }} />
              {/* A running turn is not a locked door. Stop is always there, and
                  anything typed next goes in the queue for the agent to pick up
                  when it comes up for air — no need to cut it off first. */}
              {busy && online && (
                <Pressable accessibilityLabel={T('stop')} onPress={() => interrupt(id!)} style={{ width: 34, height: 34, borderRadius: 17, borderWidth: 1.5, borderColor: c.ink, alignItems: 'center', justifyContent: 'center' }}>
                  <View style={{ width: 10, height: 10, borderRadius: 2, backgroundColor: c.ink }} />
                </Pressable>
              )}
              {dictation.active ? (
                // Dictating: the mic is the stop button, whatever the box holds.
                <Pressable key="dictating" accessibilityLabel={T('dictateStop')} onPress={dictation.stop} hitSlop={10}
                  disabled={dictation.phase === 'finishing'}
                  style={{ width: 34, height: 34, borderRadius: 17, backgroundColor: c.accent, alignItems: 'center', justifyContent: 'center', opacity: dictation.phase === 'finishing' ? 0.6 : 1 }}>
                  {dictation.phase === 'opening' || dictation.phase === 'finishing'
                    ? <Spinner size={16} track="rgba(255,255,255,0.35)" color="#FFFFFF" />
                    : <View style={{ width: 10, height: 10, borderRadius: 2, backgroundColor: '#FFFFFF', transform: [{ scale: dictation.phase === 'hearing' ? 1.25 : 1 }] }} />}
                </Pressable>
              ) : canSend ? (
                // Its own key: the mic below is a different button, not this
                // one with other handlers. The View is what hears the touches
                // whatever becomes of the press (press.ts), and both reach a
                // little past the 34 points that are drawn.
                <View key="send" ref={sendRect} hitSlop={10}
                  onTouchStart={(e) => sendWatch.current?.touchStart(e.nativeEvent.pageX, e.nativeEvent.pageY)}
                  onTouchMove={(e) => sendWatch.current?.touchMove(e.nativeEvent.pageX, e.nativeEvent.pageY)}
                  onTouchEnd={(e) => sendWatch.current?.touchEnd(e.nativeEvent.pageX, e.nativeEvent.pageY)}
                  onTouchCancel={() => sendWatch.current?.touchCancel()}>
                  <Pressable accessibilityLabel={T('send')} hitSlop={10} disabled={false}
                    onPressIn={() => sendWatch.current?.pressIn()} onPressOut={() => sendWatch.current?.pressOut()}
                    onPress={() => { if (sendWatch.current?.press() ?? true) void onSend(); }}
                    style={{ width: 34, height: 34, borderRadius: 17, backgroundColor: c.accent, alignItems: 'center', justifyContent: 'center' }}>
                    <Icon name="arrow_upward" size={20} weight={500} color="#FFFFFF" />
                  </Pressable>
                </View>
              ) : (
                <Pressable key="mic" accessibilityLabel={dictation.available ? T('dictate') : T('record')}
                  accessibilityHint={dictation.available ? T('dictateHold') : undefined}
                  onPress={() => void (dictation.available ? dictation.start() : startRecording())}
                  onLongPress={dictation.available ? () => void startRecording() : undefined}
                  disabled={!online || uploading > 0} style={{ width: 34, height: 34, alignItems: 'center', justifyContent: 'center', opacity: online ? 1 : 0.45 }}>
                  <Icon name="mic" size={22} color={c.muted} />
                </Pressable>
              )}
            </View>
          </View>
        )}
      </View>

      {/* Attach sheet */}
      <Modal visible={attachOpen} transparent animationType="none" onRequestClose={() => setAttachOpen(false)} statusBarTranslucent>
        <AttachSheet host={hostName} actions={attachActions} onClose={() => setAttachOpen(false)} />
      </Modal>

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

type AttachAction = { key: string; label: string; icon: string; run: () => Promise<void> };

/** The attach sheet. The picker it leads to only opens once the sheet is
 *  gone: iOS will not present one modal over another that is still leaving. */
function AttachSheet({ host, actions, onClose }: { host: string; actions: AttachAction[]; onClose: () => void }) {
  const picked = useRef<AttachAction | null>(null);
  return (
    <Sheet onClose={() => { onClose(); const a = picked.current; if (a) setTimeout(() => void a.run(), 350); }}>
      <AttachBody host={host} actions={actions} onPick={(a) => { picked.current = a; }} />
    </Sheet>
  );
}

function AttachBody({ host, actions, onPick }: { host: string; actions: AttachAction[]; onPick: (a: AttachAction) => void }) {
  const c = useColors();
  const T = useT();
  const insets = useSafeAreaInsets();
  const { close } = useSheet();
  return (
    <View style={{ paddingTop: 16, paddingHorizontal: 16, paddingBottom: insets.bottom + 10, gap: 16 }}>
      <View style={{ flexDirection: 'row', gap: 10 }}>
        {actions.map((a) => (
          <Pressable key={a.key} onPress={() => { onPick(a); close(); }} style={{ flex: 1, alignItems: 'center', gap: 8 }}>
            <View style={{ width: '100%', aspectRatio: 1, borderRadius: 16, backgroundColor: c.card, borderWidth: 1, borderColor: c.line, alignItems: 'center', justifyContent: 'center' }}>
              <Icon name={a.icon} size={26} />
            </View>
            <Text style={{ fontSize: 12, color: c.text2 }}>{a.label}</Text>
          </Pressable>
        ))}
      </View>
      <View style={{ height: 1, backgroundColor: c.line }} />
      <View style={{ gap: 4, paddingHorizontal: 2 }}>
        <Text style={{ fontSize: 13, color: c.muted }}>{T('uploadsNote', { host })}</Text>
        <Text mono style={{ fontSize: 12.5 }}>~/.divan/uploads</Text>
      </View>
      <Text style={{ fontSize: 12, color: c.faint, paddingHorizontal: 2 }}>{T('uploadsLimits')}</Text>
    </View>
  );
}

function fmtSize(n?: number): string {
  if (!n) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

const sq40 = { width: 40, height: 40, alignItems: 'center', justifyContent: 'center' } as const;

/** `/chat/<id>`: the conversation the address names. */
export default function ChatRoute() {
  const { id, at, since } = useLocalSearchParams<{ id: string; at?: string; since?: string }>();
  return <Conversation id={id!} at={at} since={since} />;
}
