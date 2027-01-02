// Chat list, archive paging, groups, resident roster, transcript windowing,
// live token buffering, and outbox send actions.
import type { StoreApi } from 'zustand';
import { reach } from './reach';
import { t as tt } from './i18n';
import type { Agent, AgentLooks, Chat, Group, Project, RacEvent, Resident } from './protocol';
import { oldHost } from './tickets';
import { delivered, type Outbox, type OutboxStorage } from './outbox';
import {
  BACK_PAGE, CATCH_UP_PAGES, FIRST_PAGE, KEEP, LEGACY_TAIL, MEMORY_CHATS,
  prepend, snapshot, WINDOW,
} from './history';
import { history } from './store-disk';
import { NOBODY, type Attachment, type State } from './store';

/** How many archived chats come at a time: the first page with the list, the
 *  next ones as the archive is scrolled to its end. */
export const ARCHIVE_PAGE = 10;

const DELTA_FLUSH_MS = 80;
const ROSTER_RETRY_MS = [1500, 4000, 10000, 15000];

/** A folder this computer still has: one of the paths it named, or something
 *  inside one. A remembered path that fails this was renamed, deleted, or
 *  belongs to another computer — either way it is not worth offering again.
 *  The roots count as well as the projects: a chat may sit on a root itself,
 *  and the project list only names what is directly under one. */
function onThisHost(cwd: string | null | undefined, known: string[]): boolean {
  if (!cwd) return false;
  const norm = (p: string) => p.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
  const c = norm(cwd);
  return known.some((k) => { const r = norm(k); return c === r || c.startsWith(r + '/'); });
}

function guessMime(name: string) {
  const ext = name.split('.').pop()?.toLowerCase();
  return ({ png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', heic: 'image/heic', pdf: 'application/pdf' } as Record<string, string>)[ext ?? ''] || 'application/octet-stream';
}

type ClientCall = { call: <T = any>(type: string, data: Record<string, any>, timeoutMs?: number) => Promise<T> };

export type ChatActionKeys =
  | 'chats' | 'groups' | 'people' | 'agentMarks' | 'projectMarks'
  | 'showArchived' | 'archiveMore' | 'archiveLoading'
  | 'events' | 'live' | 'progress' | 'thinking' | 'busy' | 'loadedChats' | 'truncated' | 'earlier'
  | 'outbox' | 'outboxRecovered' | 'outboxError'
  | 'refresh' | 'loadMoreArchived' | 'setShowArchived' | 'settleLive' | 'loadProjects'
  | 'openChat' | 'peekChat' | 'holdChat' | 'frontChat' | 'loadEarlier'
  | 'createChat' | 'updateChat' | 'deleteChat'
  | 'send' | 'dismissOutboxWarning' | 'pendingSends' | 'retrySend' | 'discardSend'
  | 'interrupt' | 'markSeen' | 'respond' | 'uploadAttachment'
  | 'listAgents' | 'loadResidents' | 'residentHome' | 'agentCall'
  | 'createGroup' | 'renameGroup' | 'deleteGroup';

export function createChatActions({
  set, get, client, httpBase, outbox, outboxStorage, dismissChatNotifications, settleSwitch,
}: {
  set: StoreApi<State>['setState'];
  get: () => State;
  client: ClientCall;
  httpBase: (host: string, port: number) => string;
  outbox: Outbox;
  outboxStorage: OutboxStorage;
  dismissChatNotifications: (id: string) => unknown;
  settleSwitch: (extra?: Partial<State>) => void;
}): {
  noteSocketDropped: () => void;
  clearRosterRetry: () => void;
  bumpHistoryEpoch: () => void;
  resetForConnect: () => void;
  wipe: () => void;
  isRosterStale: () => boolean;
  listFromDisk: (hostId: string) => Promise<void>;
  flushBeforeEvent: (eventName: string) => void;
  handleEvent: (ev: RacEvent) => void;
  actions: Pick<State, ChatActionKeys>;
} {
  /** Deletion/eviction invalidates only this chat's outstanding history reads. */
  const historyLives = new Map<string, object>();
  function historyLife(id: string): object {
    let life = historyLives.get(id);
    if (!life) { life = {}; historyLives.set(id, life); }
    return life;
  }
  /** chat id -> the chat.get already in the air for it. */
  const inFlightOpen = new Map<string, Promise<void>>();
  /** Chats on screen from this phone's own copy that the computer has not yet
   *  been asked about: how far behind the copy is, is not known. */
  const fromCopy = new Set<string>();
  /** The oldest `updated_at` of the archived chats in hand: the next page is
   *  older than this. */
  let archiveCursor: number | null = null;
  /** chat id -> the last sequence number it held when the socket went. A
   *  reconnect is caught up from here, not from the newest event in hand: the
   *  new socket starts delivering live events the moment it is up, before the
   *  open chat has asked for what it missed, and asking forward from the newest
   *  of those skipped everything that happened while there was no socket. The
   *  soak (scripts/soak-ws.cjs) lost exactly the events a restarting daemon
   *  wrote while it shut down, every time, until this. */
  const resumeFrom = new Map<string, number>();

  /** Tokens arrive from the tool one or two characters at a time - sixty-odd
   *  events a second on a fast model. Writing each one to the store re-rendered
   *  the open chat that many times a second, on top of the typewriter's own tick.
   *  Collect them and write on a frame the eye can actually see; the chat screen
   *  still types out whatever has landed. */
  const pendingDeltas = new Map<string, { segment: number; text: string; reset?: boolean }>();
  let deltaTimer: ReturnType<typeof setTimeout> | null = null;

  function flushDeltas() {
    if (deltaTimer) { clearTimeout(deltaTimer); deltaTimer = null; }
    if (pendingDeltas.size === 0) return;
    const live = { ...get().live };
    for (const [cid, d] of pendingDeltas) {
      if (d.reset) {
        live[cid] = d.text ? { segment: d.segment, text: d.text } : null;
        continue;
      }
      const cur = live[cid];
      live[cid] = cur && cur.segment === d.segment ? { ...cur, text: cur.text + d.text } : { segment: d.segment, text: d.text };
    }
    pendingDeltas.clear();
    set({ live });
  }

  function bufferDelta(cid: string, segment: number, text: string, reset?: boolean) {
    const cur = pendingDeltas.get(cid);
    if (reset) {
      if (cur && cur.segment !== segment) flushDeltas();
      pendingDeltas.set(cid, { segment, text, reset: true });
    } else if (cur && cur.segment === segment) cur.text += text;
    else {
      // A new segment cannot wait behind the previous one's tail.
      if (cur) flushDeltas();
      pendingDeltas.set(cid, { segment, text });
    }
    if (!deltaTimer) deltaTimer = setTimeout(flushDeltas, DELTA_FLUSH_MS);
  }

  /** If the chat screen is not mounted to type it out, drop the finished segment
   *  anyway — the persisted message renders it in full. */
  function scheduleSettle(chatId: string) {
    setTimeout(() => {
      const st = get();
      if (st.live[chatId]?.final) st.settleLive(chatId);
    }, 4000);
  }

  /** Take a chat out of every per-chat table at once. Forgetting it in `chats`
   *  alone left its transcript, its live text and its "loaded" flag behind, so a
   *  chat that came back under the same id started half-remembered. */
  function forgetChat(id: string) {
    historyLives.delete(id);
    inFlightOpen.delete(id);
    void dismissChatNotifications(id);
    const drop = <T,>(m: Record<string, T>) => { const n = { ...m }; delete n[id]; return n; };
    const st = get();
    set({
      chats: drop(st.chats), events: drop(st.events), live: drop(st.live),
      progress: drop(st.progress), thinking: drop(st.thinking), busy: drop(st.busy),
      loadedChats: drop(st.loadedChats), truncated: drop(st.truncated), earlier: drop(st.earlier),
    });
    resumeFrom.delete(id);
    fromCopy.delete(id);
    // Its copy on this phone goes with it, or the chat would open again from
    // disk the next time something asked for it.
    if (st.activeHostId) void history.forget(st.activeHostId, id);
  }

  /** A loaded chat changed: its copy on this phone is written soon
   *  (history.ts). What is written is read at the moment of writing, and
   *  nothing is if the chat or its computer is no longer the one in hand. */
  function saveSoon(id: string) {
    const host = get().activeHostId;
    if (!host) return;
    history.touch(host, id, () => {
      const st = get();
      if (st.activeHostId !== host || !st.loadedChats[id]) return null;
      // While a catch-up is still owed, what is held past the point it is
      // owed from may sit after a gap. The copy records only where it ends,
      // so writing that down would lose the gap for good: write only the
      // part that is known to be whole.
      const owed = resumeFrom.get(id);
      const list = st.events[id] || [];
      const whole = owed == null ? list : list.filter((e) => (e.seq ?? 0) <= owed);
      return snapshot(st.chats[id] ?? null, whole, !!st.truncated[id], Date.now());
    });
  }

  /** The chat list changed: its copy on this phone is written soon. Only a
   *  list the computer has answered with — a copy drawn from disk is not
   *  written back as if it were news. */
  function saveListSoon() {
    const host = get().activeHostId;
    if (!host) return;
    history.touchList(host, () => {
      const st = get();
      if (st.activeHostId !== host || !st.chatsLoaded) return null;
      return { v: 1, chats: Object.values(st.chats), groups: st.groups, people: st.people,
               agentMarks: st.agentMarks, projectMarks: st.projectMarks, at: Date.now(),
               // What an agent is doing is news only while it is live: the copy keeps who they are.
               residents: st.residents.map(({ presence, ...r }) => r), looks: st.looks };
    });
  }

  const recentChats = new Map<string, true>();
  /** The chat on the screen in front. It stays first in `recentChats` even
   *  when a chat under it on the stack finishes a catch-up of its own. */
  let inHand: string | null = null;
  /** The chats with a screen open: the same one can be on the stack twice. */
  const screens: string[] = [];
  function rememberChat(id: string) {
    const ids = [inHand ?? id, id, ...recentChats.keys()].filter((x, i, all) => all.indexOf(x) === i && get().loadedChats[x]);
    recentChats.clear();
    for (const key of ids) recentChats.set(key, true);
    trimChats();
  }
  /** Chats the person has read back in since opening them. Nothing goes from
   *  the top of those: that is where they are, and a page is only put above
   *  the event it was asked for. Over once another chat is in front,
   *  its screen is gone, or a catch-up leaves a hole. */
  const readBack = new Set<string>();
  /** How many events the chat in hand may hold. */
  const roomFor = (id: string) => (readBack.has(id) ? Number.POSITIVE_INFINITY : WINDOW);

  function trimChats() {
    const st = get();
    const events = { ...st.events }, loadedChats = { ...st.loadedChats };
    const truncated = { ...st.truncated }, earlier = { ...st.earlier };
    // Capture pending disk snapshots before releasing their RAM windows.
    void history.flush();
    for (const [index, id] of [...recentChats.keys()].entries()) {
      if (index >= MEMORY_CHATS && !inFlightOpen.has(id)) {
        delete events[id]; delete loadedChats[id]; delete truncated[id];
        // The invalidated request cannot release this flag in its finally;
        // a reopened chat owns a different lifetime and its own paging lock.
        delete earlier[id];
        resumeFrom.delete(id); fromCopy.delete(id); recentChats.delete(id); historyLives.delete(id);
      } else if (index > 0 && events[id]?.length > KEEP) {
        events[id] = events[id].slice(-KEEP); truncated[id] = true;
      }
      if (index > 0) readBack.delete(id);
    }
    set({ events, loadedChats, truncated, earlier });
  }

  /** Replayed completion must settle the same live state as a live answer.
   *  The tail can be read separately while the user stays in older history. */
  function reconciledTurn(id: string, busy: boolean, events: RacEvent[]): Partial<State> {
    const st = get(), live = st.live[id];
    let stale = !!live && !busy;
    if (live && busy) {
      // The live segment was finished while the socket was away if its final
      // form is anywhere in this turn, not only last: a tool closes a segment,
      // and the next ones may have been written after it.
      const lastAsked = events.map((e) => e.event).lastIndexOf('message.user');
      stale = events.some((e, i) => i > lastAsked && e.event === 'message.assistant'
        && e.data?.segment === live.segment);
    }
    return {
      busy: { ...st.busy, [id]: busy },
      ...(stale ? { live: { ...st.live, [id]: null } } : {}),
      ...(busy ? {} : { thinking: { ...st.thinking, [id]: '' }, progress: { ...st.progress, [id]: null } }),
    };
  }

  let historyEpoch = 0;
  /** The computer whose roster has answered: its answer, even an empty one,
   *  is never replaced by the phone's older copy. */
  let rosterFrom: string | null = null;
  let rosterStale = false;
  let rosterRetryStep = 0;
  let rosterTimer: ReturnType<typeof setTimeout> | null = null;
  let rosterInFlight: Promise<void> | null = null;
  let rosterQueued = false;

  function clearRosterRetry() {
    if (rosterTimer) { clearTimeout(rosterTimer); rosterTimer = null; }
  }

  function noteSocketDropped() {
    const st = get();
    for (const id of Object.keys(st.loadedChats)) {
      const evs = st.events[id];
      const last = evs?.length ? evs[evs.length - 1].seq : null;
      if (last != null && !resumeFrom.has(id)) resumeFrom.set(id, last);
    }
  }

  function bumpHistoryEpoch() {
    historyEpoch++;
  }

  function resetForConnect() {
    historyEpoch++;
    rosterFrom = null;
    rosterStale = false;
    rosterRetryStep = 0;
    rosterQueued = false;
    clearRosterRetry();
    inFlightOpen.clear();
  }

  function wipe() {
    pendingDeltas.clear();
    resumeFrom.clear();
    fromCopy.clear();
    recentChats.clear();
    readBack.clear();
    historyLives.clear();
  }

  /** Draw a computer's chat list from this phone's copy of it, until the
   *  computer answers with the real one: the chats are on screen the moment
   *  the app opens, and stay readable when the computer cannot be reached. */
  async function listFromDisk(hostId: string) {
    if (get().host?.historyDenied) return;
    const epoch = historyEpoch;
    const saved = await history.loadList(hostId);
    const st = get();
    if (!saved || epoch !== historyEpoch || st.host?.historyDenied || st.activeHostId !== hostId || st.chatsLoaded) return;
    const chats: Record<string, Chat> = {};
    for (const c of saved.chats as Chat[]) chats[c.id] = c;
    const list = { chats, groups: saved.groups as Group[], people: saved.people ?? NOBODY,
                   agentMarks: saved.agentMarks, projectMarks: saved.projectMarks,
                   // The roster may have answered already; a copy never replaces it.
                   ...(rosterFrom === hostId ? {} : { residents: saved.residents as Resident[] }),
                   ...(st.looks ? {} : { looks: saved.looks as AgentLooks | null }) };
    // Mid-switch this is the new computer's list arriving, from disk rather
    // than from the socket: the outgoing one's goes, as it would on refresh.
    if (st.switching) settleSwitch(list); else set(list);
  }

  /** Put a chat on screen from this phone's own copy, if it is not in hand
   *  and there is one. True when it did. The copy ends where the phone last
   *  saw the chat, so that is where the computer is asked from (`resumeFrom`)
   *  — not from whatever has streamed in since, which would skip everything
   *  written while this phone was not looking. */
  async function fromDisk(id: string): Promise<boolean> {
    const host = get().activeHostId;
    if (!host || get().host?.historyDenied || get().loadedChats[id]) return false;
    const epoch = historyEpoch;
    const life = historyLife(id);
    const saved = await history.load(host, id);
    const st = get();
    if (!saved || life !== historyLives.get(id) || epoch !== historyEpoch || st.host?.historyDenied || st.activeHostId !== host || st.loadedChats[id]) {
      if (life === historyLives.get(id) && !st.loadedChats[id] && !inFlightOpen.has(id)) historyLives.delete(id);
      return false;
    }
    const last = saved.events[saved.events.length - 1].seq!;
    const since = (st.events[id] || []).filter((e) => (e.seq ?? 0) > last);
    if (!resumeFrom.has(id)) resumeFrom.set(id, last);
    fromCopy.add(id);
    set({
      events: { ...st.events, [id]: [...saved.events, ...since] },
      loadedChats: { ...st.loadedChats, [id]: true },
      truncated: { ...st.truncated, [id]: saved.truncated },
      // The list's own row is newer where there is one.
      ...(st.chats[id] || !saved.chat ? {} : { chats: { ...st.chats, [id]: saved.chat } }),
    });
    rememberChat(id);
    return true;
  }

  function flushBeforeEvent(eventName: string) {
    if (eventName !== 'text.delta' && pendingDeltas.size) flushDeltas();
  }

  function handleEvent(ev: RacEvent) {
    const s = get();
    const cid = ev.chat_id;
    switch (ev.event) {
      case 'agent.activity': {
        const id = ev.data?.id;
        if (!id) return;
        set({ agentActivity: { ...get().agentActivity, [id]: {
          tools: ev.data.tools ?? 0, tool: ev.data.tool, text: ev.data.text } } });
        return;
      }
      case 'groups.changed': set({ groups: ev.data.groups }); saveListSoon(); return;
      case 'chats.changed': {
        const chats: Record<string, Chat> = {};
        for (const c of ev.data.chats as Chat[]) chats[c.id] = c;
        set({ chats }); saveListSoon(); return;
      }
      case 'chat.created':
      case 'chat.updated': set({ chats: { ...s.chats, [ev.data.id]: ev.data } }); saveListSoon(); return;
      case 'chat.deleted': { forgetChat(ev.data.id); saveListSoon(); return; }
      // What an agent is doing moved: folded in without asking. Its envelope
      // names the home chat, which has nothing of its own to do with it.
      case 'agent.presence': {
        const d = ev.data;
        set({ residents: s.residents.map((r) => (r.agent_id === d?.agent_id ? { ...r, presence: d } : r)) });
        const aid = d?.agent_id;
        const onRoster = typeof aid === 'string' && !!aid && aid !== 'default' && !aid.startsWith('chat:') && !aid.startsWith('divan:');
        if (rosterStale || (rosterFrom === s.activeHostId && onRoster && !s.residents.some((r) => r.agent_id === aid))) {
          void get().loadResidents();
        }
        return;
      }
      // A routine added, run or finished, or an agent made or taken off.
      case 'routines.changed': void get().loadResidents(); return;
    }
    if (!cid) return;
    // The timeline's own copy of a message the outbox sent: its waiting
    // bubble is done, whether or not this chat's events are kept here.
    if (ev.event === 'message.user' && ev.data?.client_id) outbox.seen([ev.data.client_id]);
    switch (ev.event) {
      case 'turn.started': {
        // Keep live start evidence beside its durable predecessor. A synthetic
        // sequence would corrupt pagination; old daemons do not persist starts.
        const list = s.events[cid];
        if (s.loadedChats[cid] && list?.length &&
            list.some((event) => event.event === 'message.user' && event.data?.delivery_state == null && event.data?.queued)) {
          const last = list[list.length - 1];
          set({ events: { ...s.events, [cid]: [...list.slice(0, -1),
            { ...last, data: { ...last.data, _clientTurnStarted: true } }] } });
          saveSoon(cid);
        }
        set({ busy: { ...s.busy, [cid]: true }, live: { ...s.live, [cid]: null },
              progress: { ...s.progress, [cid]: null }, thinking: { ...s.thinking, [cid]: '' } });
        return;
      }
      case 'text.delta':
        bufferDelta(cid, ev.data.segment as number, (ev.data.text ?? '') as string, Boolean(ev.data.reset));
        return;
      case 'turn.progress':
        set({ progress: { ...s.progress, [cid]: ev.data } });
        return;
      case 'thinking.delta':
        set({ thinking: { ...s.thinking, [cid]: ((s.thinking[cid] || '') + ev.data.text).slice(-600) } });
        return;
    }
    if (ev.seq != null) {
      // Only a chat this phone has actually loaded keeps its events. A chat
      // nobody has opened has no history here, just whatever happened to
      // stream past while it was on another screen — and appending to that
      // builds a timeline that starts in the middle. openChat then asks for
      // everything *after* that fragment, so the chat opens as a fragment for
      // good, which is the phone showing an afternoon-old conversation while
      // the panel shows the real one. chat.get is what fills a chat in.
      const known = s.loadedChats[cid] || inFlightOpen.has(cid);
      const patch: Partial<State> = {};
      if (known) {
        const list = s.events[cid] || [];
        const last = list.length ? list[list.length - 1].seq! : 0;
        if (ev.seq <= last) return;
        const limit = recentChats.keys().next().value === cid ? roomFor(cid) : KEEP;
        const next = [...list, ev];
        patch.events = { ...s.events, [cid]: next.slice(-limit) };
        if (next.length > limit) patch.truncated = { ...s.truncated, [cid]: true };
        if (s.loadedChats[cid]) saveSoon(cid);
      }
      if (ev.event === 'message.assistant') {
        const cur = s.live[cid];
        // Hand the authoritative text to the live item and mark it final; the chat
        // screen keeps typing it out and calls settleLive() when it catches up.
        if (cur && cur.segment === ev.data.segment) {
          patch.live = { ...s.live, [cid]: { segment: cur.segment, text: ev.data.text, final: true } };
          scheduleSettle(cid);
        }
        patch.thinking = { ...s.thinking, [cid]: '' };
      }
      if (ev.event === 'turn.done' || ev.event === 'turn.error') {
        patch.busy = { ...s.busy, [cid]: false };
        const cur = s.live[cid];
        if (!cur?.final) patch.live = { ...s.live, [cid]: null };
        patch.thinking = { ...s.thinking, [cid]: '' };
        // No agent is still working once the turn is over, and a stale "running
        // 12 tools" under a finished card would be a lie.
        patch.agentActivity = {};
      }
      set(patch);
    }
  }

  const actions: Pick<State, ChatActionKeys> = {
    chats: {},
    groups: [],
    people: NOBODY,
    agentMarks: {},
    projectMarks: {},
    showArchived: false,
    archiveMore: false,
    archiveLoading: false,
    events: {},
    live: {},
    progress: {},
    thinking: {},
    busy: {},
    loadedChats: {},
    truncated: {},
    earlier: {},
    outbox: [],
    outboxRecovered: false,
    outboxError: null,

    refresh: async () => {
      const owner = get().host;
      if (owner?.historyDenied) return;
      if (rosterStale) void get().loadResidents();
      // Every chat in the list, but only the newest page of the archive: sent
      // whole it was 1.4 MB at 1001 archived chats (29 Nov 2026), and the
      // phone stopped reading it part way. The rest comes as it is scrolled.
      const r = await client.call('chat.list', { include_archived: true, archived_limit: ARCHIVE_PAGE });
      if (get().host?.historyDenied || get().host?.token !== owner?.token) return;
      const chats: Record<string, Chat> = {};
      for (const c of r.chats as Chat[]) chats[c.id] = c;
      // A chat open on a screen stays, though the answer holds only the newest
      // page of the archive: an older archived one being read is not gone. One
      // the computer really deleted is dropped when its screen asks for it.
      if (!get().switching) {
        for (const id of screens) if (!chats[id] && get().chats[id]) chats[id] = get().chats[id];
      }
      const archived = (r.chats as Chat[]).filter((c) => c.archived);
      archiveCursor = archived.length ? Math.min(...archived.map((c) => c.updated_at)) : null;
      set({ archiveMore: archived.length >= ARCHIVE_PAGE });
      // Swapping the list and dropping the old computer's per-chat state in one
      // set() is what makes the switch a single frame instead of a flicker.
      const people = r.people ?? NOBODY;
      const agentMarks = r.agent_marks ?? {};
      const projectMarks = r.project_marks ?? {};
      if (get().switching) settleSwitch({ chats, groups: r.groups, people, agentMarks, projectMarks, chatsLoaded: true });
      else set({ chats, groups: r.groups, people, agentMarks, projectMarks, chatsLoaded: true });
      saveListSoon();
    },

    loadMoreArchived: async () => {
      const st = get();
      if (!st.archiveMore || st.archiveLoading || st.conn !== 'online') return;
      const host = st.activeHostId;
      set({ archiveLoading: true });
      try {
        const r = await client.call('chat.archived', { before: archiveCursor, limit: ARCHIVE_PAGE });
        if (get().activeHostId !== host || get().host?.historyDenied) return;
        const page = (r.chats ?? []) as Chat[];
        if (page.length) archiveCursor = Math.min(...page.map((c) => c.updated_at));
        const chats = { ...get().chats };
        // A chat already in hand is the newer copy of it.
        for (const c of page) if (!chats[c.id]) chats[c.id] = c;
        set({ chats, archiveMore: !!r.more && page.length > 0,
              agentMarks: { ...get().agentMarks, ...(r.agent_marks ?? {}) },
              projectMarks: { ...get().projectMarks, ...(r.project_marks ?? {}) } });
      } catch {
        // A computer from before chat.archived sent its whole archive already.
        set({ archiveMore: false });
      } finally {
        set({ archiveLoading: false });
      }
    },

    setShowArchived: (v) => { set({ showArchived: v }); },

    /** Drop a finished live segment once the chat screen has typed it out. */
    settleLive: (chatId) => {
      const cur = get().live[chatId];
      if (cur?.final) set({ live: { ...get().live, [chatId]: null } });
    },

    loadProjects: async () => {
      const r = await client.call('host.projects', {});
      set({ projects: r.projects, projectsLoaded: true });
      // The computer just listed what it has. A remembered folder that is not
      // on that list is gone — renamed, deleted, or another computer's — and
      // keeping it only means the next chat fails on a path nobody can open.
      const { defaults, hostInfo } = get();
      const known = [...r.projects.map((p: Project) => p.path), ...(hostInfo?.roots ?? [])];
      if (defaults.cwd && known.length && !onThisHost(defaults.cwd, known)) {
        await get().setDefaults({ cwd: null });
      }
    },

    openChat: async (id) => {
      if (get().host?.historyDenied) return;
      const owner = get().host, host = get().activeHostId;
      const epoch = historyEpoch, life = historyLife(id);
      const valid = () => life === historyLives.get(id) && host === get().activeHostId && epoch === historyEpoch && !get().host?.historyDenied && get().host?.token === owner?.token;
      if (!valid()) return;
      // Two callers asking for the same chat at once both read the same
      // since_seq, and the slower answer overwrites the fuller one. Sharing the
      // in-flight request means they cannot disagree about where the chat ends.
      const running = inFlightOpen.get(id);
      if (running) return running;
      const run = (async () => {
        // This phone's own copy first (history.ts): the chat is on screen
        // before the computer has been asked anything, and what is asked is
        // only what was written since.
        await fromDisk(id);
        if (!valid()) return;
        const kept = fromCopy.has(id);
        const list = get().loadedChats[id] ? (get().events[id] || []) : [];
        const from = list.length ? resumeFrom.get(id) : undefined;
        const since = list.length ? (from ?? list[list.length - 1].seq!) : 0;
        if (since && !resumeFrom.has(id)) resumeFrom.set(id, since);
        const owed = resumeFrom.get(id);
        // A cold open is answered from the end of the chat, a screenful of it
        // (the pages above come when they are scrolled to, `loadEarlier`); a
        // reconnect asks forward from where this phone left off, and keeps
        // asking while the computer says there is more. Stopping at the first
        // page would leave a hole that every later event is appended after,
        // and nothing ever goes back for it.
        const ask = async (start: number, pages: number) => {
          const cold = start === 0;
          let at = start;
          let chat: any = null;
          let busy = false;
          let events: RacEvent[] = [];
          let cut = false;
          let more = false;
          for (let page = 0; page < pages; page++) {
            const r = await client.call('chat.get', { chat_id: id, since_seq: at, ...(cold ? { limit: FIRST_PAGE } : {}) });
            if (!valid()) break;
            chat = r.chat;
            busy = !!r.busy;
            const page_events = (r.events as RacEvent[]).filter((e) => (e.seq ?? 0) > at);
            outbox.seen(delivered(page_events));
            if (events.length + page_events.length > WINDOW) cut = true;
            events = [...events, ...page_events].slice(-WINDOW);
            if (cold) cut = !!r.truncated;
            more = !!r.more && page_events.length > 0;
            if (!more) break;
            at = page_events[page_events.length - 1].seq!;
          }
          return { chat, busy, events, cut, more };
        };
        let fresh = since === 0;
        let a = await ask(since, fresh ? 1 : kept ? CATCH_UP_PAGES : Number.POSITIVE_INFINITY);
        // A copy from disk that is pages behind is not walked through to reach
        // today: the chat opens on its tail, as one never seen here would.
        if (kept && a.more) { a = await ask(0, 1); fresh = true; }
        if (!valid()) return;
        const { chat, busy, events } = a;
        // Re-read rather than close over `list`: events that streamed in while
        // the request was in the air are already in the store, and dropping
        // back to the old array would throw them away. On a cold open only
        // the ones past the answer are kept — anything earlier would be a
        // fragment sitting in front of the history that was just fetched.
        const answered = events.length ? (events[events.length - 1].seq ?? 0) : 0;
        const now = get().events[id] || [];
        const keep = fresh ? now.filter((e) => (e.seq ?? 0) > answered) : now;
        const seen = new Set(keep.map((e) => e.seq));
        const joined = [...keep, ...events.filter((e) => !seen.has(e.seq))]
          .sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0));
        // A catch-up that was itself cut leaves a hole above it: only the
        // part after the hole is kept, wherever the reader was.
        if (a.cut) readBack.delete(id);
        const limit = roomFor(id);
        const merged = joined.slice(-limit);
        set({
          chats: { ...get().chats, [id]: chat },
          events: { ...get().events, [id]: merged },
          ...reconciledTurn(id, busy, merged),
          loadedChats: { ...get().loadedChats, [id]: true },
          truncated: { ...get().truncated, [id]: a.cut || joined.length > limit || (!fresh && !!get().truncated[id]) },
        });
        // A message whose live copy went down with a socket is in this page.
        outbox.seen(delivered(events));
        // Caught up — unless the socket went again while this was out.
        if (resumeFrom.get(id) === owed) resumeFrom.delete(id);
        fromCopy.delete(id);
        saveSoon(id);
        rememberChat(id);
      })();
      inFlightOpen.set(id, run);
      try {
        await run;
      } catch (e: any) {
        // The computer does not have this chat any more — deleted here, or on
        // another device, or by this app itself on the way out. Nothing will
        // ever answer for it, so drop it instead of leaving a row in the list
        // and a screen waiting for a transcript. The caller still gets the
        // error; it is the one that knows whether to go back.
        if (valid() && e?.code === 'no_chat') forgetChat(id);
        throw e;
      } finally {
        if (inFlightOpen.get(id) === run) inFlightOpen.delete(id);
        if (life === historyLives.get(id) && !get().loadedChats[id]) historyLives.delete(id);
        trimChats();
      }
    },

    peekChat: async (id) => { await fromDisk(id).catch(() => false); rememberChat(id); },
    holdChat: (id) => {
      screens.push(id);
      return () => {
        screens.splice(screens.indexOf(id), 1);
        if (screens.includes(id)) return;
        if (inHand === id) inHand = null;
        readBack.delete(id);
      };
    },
    frontChat: (id) => { inHand = id; rememberChat(id); },

    loadEarlier: async (id) => {
      const st = get();
      const held = st.events[id] || [];
      if (!st.truncated[id] || st.earlier[id] || !st.loadedChats[id] || !held.length) return;
      const host = st.activeHostId, life = historyLife(id), epoch = historyEpoch;
      const first = held[0].seq!;
      readBack.add(id);
      set({ earlier: { ...st.earlier, [id]: true } });
      try {
        let r = await client.call('chat.get', { chat_id: id, before_seq: first, limit: BACK_PAGE });
        let above = !!r.truncated;
        // A computer from before `before_seq` ignores it and answers with the
        // tail again. A longer tail is all it can give: ask for the one a cold
        // open always got, and that is as far up as this phone can reach.
        if ((r.events as RacEvent[]).some((e) => (e.seq ?? 0) >= first)) {
          r = await client.call('chat.get', { chat_id: id, since_seq: 0, limit: LEGACY_TAIL });
          above = false;
        }
        if (life !== historyLives.get(id) || epoch !== historyEpoch || get().activeHostId !== host || !get().loadedChats[id]) return;
        // The chat reopened on its tail while this was out: the page belongs
        // above a list that is no longer the one on screen.
        if ((get().events[id] || [])[0]?.seq !== first) return;
        const { events, older } = prepend(get().events[id] || [], r.events as RacEvent[]);
        set({
          // Nothing is let go to make room (WINDOW, history.ts).
          events: { ...get().events, [id]: events },
          // Nothing above came back: that was the top.
          truncated: { ...get().truncated, [id]: above && older > 0 },
        });
        if (older) saveSoon(id);
      } finally {
        if (epoch === historyEpoch && life === historyLives.get(id) && get().earlier[id]) { const earlier = { ...get().earlier }; delete earlier[id]; set({ earlier }); }
      }
    },

    createChat: async (d) => {
      const chat = await client.call<Chat>('chat.create', d);
      // A chat just made has no history, so its screen has nothing to wait
      // for: drawn empty at once rather than on the skeleton until a chat.get
      // that can only say so (29 Nov 2026: two to three seconds after a
      // reconnect). The screen still asks, and anything live is kept.
      const st = get();
      set({
        chats: { ...st.chats, [chat.id]: chat },
        ...(st.loadedChats[chat.id] ? {} : {
          events: { ...st.events, [chat.id]: st.events[chat.id] ?? [] },
          loadedChats: { ...st.loadedChats, [chat.id]: true },
        }),
      });
      rememberChat(chat.id);
      return chat;
    },

    updateChat: async (id, fields) => {
      const chat = await client.call<Chat>('chat.update', { chat_id: id, ...fields });
      set({ chats: { ...get().chats, [id]: chat } });
    },

    deleteChat: async (id) => {
      await client.call('chat.delete', { chat_id: id });
      forgetChat(id);
    },

    send: async (id, text, attachments) => {
      const host = get().activeHostId;
      if (!host) throw new Error(tt('wsNotConnected'));
      await outbox.add(host, id, text, (attachments ?? []) as any);
    },

    dismissOutboxWarning: async () => {
      await outboxStorage.dismissRecovery?.();
      set({ outboxRecovered: false, outboxError: null });
    },
    pendingSends: async (host) => {
      await outbox.load();
      return outbox.items.filter((m) => m.host === host && m.state !== 'sent').length;
    },
    retrySend: (clientId) => outbox.retry(clientId),
    discardSend: (clientId) => outbox.discard(clientId),

    interrupt: async (id) => { await client.call('chat.interrupt', { chat_id: id }); },

    markSeen: async (id) => { await client.call('chat.seen', { chat_id: id }); },

    respond: async (id, requestId, decision, response) => {
      await client.call('approval.respond', { chat_id: id, request_id: requestId, decision, ...(decision === 'allow' && response ? { response } : {}) });
    },

    uploadAttachment: async (chatId, uri, name, voice = false) => {
      const h = get().host;
      if (!h) throw new Error(tt('wsNotConnected'));
      const form = new FormData();
      form.append('chat_id', chatId);
      form.append('file', { uri, name, type: guessMime(name) } as any);
      const at = await reach(h);
      const res = await fetch(`${httpBase(at.host, at.port)}/upload${voice ? '?voice=1' : ''}`, {
        method: 'POST', headers: { Authorization: `Bearer ${h.token}` }, body: form,
      });
      if (!res.ok) throw new Error((await res.json().catch(() => ({})))?.detail || `${tt('uploadFailed')} (${res.status})`);
      const att = (await res.json()) as Attachment;
      return { ...att, localUri: uri };
    },

    listAgents: async (accountId, cwd, provider) => {
      const r = await client.call<{ agents: Agent[] }>('agent.list',
        { account_id: accountId ?? null, cwd: cwd ?? null, ...(provider ? { provider } : {}) });
      return r.agents ?? [];
    },

    loadResidents: async () => {
      if (rosterInFlight) { rosterQueued = true; return rosterInFlight; }
      clearRosterRetry();
      const run = (async () => {
        const host = get().activeHostId;
        // A daemon from before resident agents, or before looks, says no to
        // that one request; the roster or its pictures stay empty, nothing else.
        const [list, looks] = await Promise.allSettled([
          client.call<{ residents: Resident[] }>('resident.list', {}),
          client.call<AgentLooks>('agent.looks', {}),
        ]);
        if (get().activeHostId !== host) return;
        if (list.status === 'fulfilled') {
          rosterFrom = host;
          rosterStale = false;
          rosterRetryStep = 0;
          clearRosterRetry();
        } else if (oldHost(list.reason)) {
          rosterStale = false;
          rosterRetryStep = 0;
          clearRosterRetry();
        } else {
          rosterStale = true;
          if (get().conn === 'online' && !rosterTimer) {
            const delay = ROSTER_RETRY_MS[Math.min(rosterRetryStep++, ROSTER_RETRY_MS.length - 1)];
            rosterTimer = setTimeout(() => {
              rosterTimer = null;
              if (get().activeHostId === host && get().conn === 'online') void get().loadResidents();
            }, delay);
            (rosterTimer as any).unref?.();
          }
        }
        set({
          ...(list.status === 'fulfilled' ? { residents: list.value?.residents ?? [] } : {}),
          // The same version is the same pictures: keep the object, so nothing
          // that draws them is asked to again.
          looks: looks.status === 'fulfilled'
            ? (get().looks?.version === looks.value?.version ? get().looks : looks.value ?? null)
            : (oldHost(looks.reason) ? null : get().looks),
        });
        saveListSoon();
      })().finally(() => {
        rosterInFlight = null;
        if (rosterQueued) {
          rosterQueued = false;
          if (get().conn === 'online') void get().loadResidents();
        }
      });
      rosterInFlight = run;
      return run;
    },

    residentHome: async (agentId) => {
      const known = get().residents.find((r) => r.agent_id === agentId)?.home_chat_id;
      if (known) return known;
      const r = await client.call<{ chat_id: string }>('resident.home', { agent_id: agentId });
      void get().loadResidents();
      return r.chat_id;
    },

    agentCall: (type, data) => client.call(type, data),

    createGroup: async (name) => {
      const g = await client.call<Group>('group.create', { name });
      // The computer tells every socket about the new list (`groups.changed`)
      // before it answers, so the group is usually in hand already.
      set({ groups: get().groups.some((x) => x.id === g.id) ? get().groups : [...get().groups, g] });
      return g;
    },

    renameGroup: async (id, name) => {
      await client.call('group.rename', { group_id: id, name });
      set({ groups: get().groups.map((g) => (g.id === id ? { ...g, name } : g)) });
    },

    deleteGroup: async (id) => {
      await client.call('group.delete', { group_id: id });
      set({ groups: get().groups.filter((g) => g.id !== id) });
      await get().refresh();
    },
  };

  return {
    noteSocketDropped,
    clearRosterRetry,
    bumpHistoryEpoch,
    resetForConnect,
    wipe,
    isRosterStale: () => rosterStale,
    listFromDisk,
    flushBeforeEvent,
    handleEvent,
    actions,
  };
}
