import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { useFocusEffect } from 'expo-router';
import { useStore } from './store';
import { BADGE_POLL_MS, oldHost, POLL_MS, redCount, RUN_POLL_MS, wall, type Wall } from './tickets';
import { attach, silence, trim, turns, type RunSilence, type Turn } from './transcript';
import { DIVAN_POLL_MS, entries, merge, type DivanView } from './divan';
import { opening, type Open } from './card';
import { BOARD_POLL_MS, NO_BOARD, unfinished, type HostBoard, type OpenBoardItem } from './board';
import type { Ticket, UstabasiSnapshot } from './protocol';

/** The ustabasi queue, kept fresh for as long as a screen is looking at it.
 *
 *  The queue is somebody else's program and sends this app nothing: no event, no
 *  push, no socket of its own. The only way to know a ticket went red is to ask,
 *  so the two screens that draw it ask on a timer — the same eight seconds the
 *  desktop panel uses — and again whenever the phone comes back to the
 *  foreground, which is the moment the answer is most likely to be stale and the
 *  one where a timer that has been asleep in the background cannot help. */
export function useQueue(): {
  snapshot: UstabasiSnapshot | null; tickets: Ticket[]; state: Wall; error: string | null; reload: () => void;
} {
  const conn = useStore((s) => s.conn);
  const snapshot = useStore((s) => s.ustabasi);
  const error = useStore((s) => s.ustabasiError);
  const old = useStore((s) => s.ustabasiOld);
  const loadUstabasi = useStore((s) => s.loadUstabasi);
  const online = conn === 'online';

  const reload = useCallback(() => { if (online) void loadUstabasi(); }, [online, loadUstabasi]);

  // Tied to focus rather than to being mounted: the wall stays mounted under an
  // opened ticket, and two screens polling the same queue is two requests every
  // eight seconds for one answer.
  useFocusEffect(useCallback(() => {
    reload();
    const timer = setInterval(reload, POLL_MS);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') reload(); });
    return () => { clearInterval(timer); sub.remove(); };
  }, [reload]));

  return { snapshot, tickets: snapshot?.tickets ?? [], error,
           state: wall({ online, snapshot, error, oldHost: old }) , reload };
}

/** The same queue, asked slowly, for the one line about it that is on a screen
 *  nobody opened the wall from: how many of its tickets stopped to ask.
 *
 *  Nothing else keeps that number honest. The queue is asked once on connect
 *  and then only by the wall, which is not open — so a ticket that went red an
 *  hour ago would sit behind an unbadged row until something reconnected. Asked
 *  again on the way back to the foreground, and slowly while the Dashboard is
 *  up: one local read a minute, against a ticket nobody would otherwise find
 *  out about for hours.
 *
 *  …and not at all on a computer that has already said it does not know the
 *  request: that answer cannot change without a restart, and a minute is a long
 *  time to keep asking a question already answered. */
export function useQueueBadge(): { available: boolean; red: number } {
  const conn = useStore((s) => s.conn);
  const snapshot = useStore((s) => s.ustabasi);
  const old = useStore((s) => s.ustabasiOld);
  const loadUstabasi = useStore((s) => s.loadUstabasi);

  useFocusEffect(useCallback(() => {
    if (conn !== 'online' || old) return;
    void loadUstabasi();
    const timer = setInterval(() => void loadUstabasi(), BADGE_POLL_MS);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') void loadUstabasi(); });
    return () => { clearInterval(timer); sub.remove(); };
  }, [conn, old, loadUstabasi]));

  return {
    available: !!snapshot?.available,
    red: snapshot?.available ? redCount(snapshot.tickets) : 0,
  };
}

/** The queue's snapshot, kept fresh while a screen that shows a few of its
 *  tickets in passing is open — the chat, whose filed-ticket chips say what
 *  each ticket is doing now.
 *
 *  One timer for the screen, never one per chip, and the wall's own eight
 *  seconds through the store's own loader, so what the chips say and what the
 *  wall says come from the same answer. It asks only while `on` (the chat has
 *  filed something), and not at all of a computer that has already said it
 *  does not know the request, for the reason `useQueueBadge` gives. */
export function useQueueWhile(on: boolean): UstabasiSnapshot | null {
  const conn = useStore((s) => s.conn);
  const snapshot = useStore((s) => s.ustabasi);
  const old = useStore((s) => s.ustabasiOld);
  const loadUstabasi = useStore((s) => s.loadUstabasi);

  useFocusEffect(useCallback(() => {
    if (!on || conn !== 'online' || old) return;
    void loadUstabasi();
    const timer = setInterval(() => void loadUstabasi(), POLL_MS);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') void loadUstabasi(); });
    return () => { clearInterval(timer); sub.remove(); };
  }, [on, conn, old, loadUstabasi]));

  return snapshot;
}

/** The company board on one computer, kept fresh while a screen of it is open.
 *
 *  `visit` changes when the first answer since the screen came up is in: the
 *  moment the board may be dealt afresh, because nobody has read it yet. Every
 *  poll after that only changes what a card says, never where it is
 *  (`board.ts holding`). */
export function useBoard(host: string | null): HostBoard & { visit: number } {
  const board = useStore((s) => (host ? s.boards[host] : undefined)) ?? NO_BOARD;
  const loadBoard = useStore((s) => s.loadBoard);
  // The computer on the socket answers only once the socket is up.
  const online = useStore((s) => s.conn) === 'online';
  const [visit, setVisit] = useState(0);

  useFocusEffect(useCallback(() => {
    if (!host) return;
    let on = true;
    const arrive = () => void loadBoard(host).then(() => { if (on) setVisit((v) => v + 1); });
    arrive();
    const timer = setInterval(() => void loadBoard(host), BOARD_POLL_MS);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') arrive(); });
    return () => { on = false; clearInterval(timer); sub.remove(); };
  }, [host, loadBoard, online]));

  return useMemo(() => ({ ...board, visit }), [board, visit]);
}

/** …and one item on it. The board is asked what changed, and the item is read
 *  again when something did. A ticket that is still being worked on is read on
 *  the same clock anyway: its steps are the queue's, and the board's number
 *  does not move for them. */
export function useBoardItem(host: string | null, id: string): { board: HostBoard; open: OpenBoardItem | null } {
  const board = useBoard(host);
  const open = useStore((s) => (s.boardItem && s.boardItem.host === host && s.boardItem.id === id ? s.boardItem : null));
  const loadBoardItem = useStore((s) => s.loadBoardItem);
  const rev = board.snap?.rev;
  const live = unfinished(open?.detail?.item);
  // A read that failed while the socket was away is made again when it is
  // back, though the board's number did not move meanwhile.
  const online = useStore((s) => s.conn) === 'online';

  useFocusEffect(useCallback(() => {
    if (!host) return;
    void loadBoardItem(host, id);
    if (!live) return;
    const timer = setInterval(() => void loadBoardItem(host, id), BOARD_POLL_MS);
    return () => clearInterval(timer);
  }, [host, id, rev, live, online, loadBoardItem]));

  return { board, open };
}

/** A clock for the "twelve minutes in this state" lines, in seconds. Nothing
 *  else on these screens moves on its own, so it ticks slowly: the numbers it
 *  feeds are minutes and hours. */
export function useNow(everyMs = 5000): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now() / 1000), everyMs);
    return () => clearInterval(t);
  }, [everyMs]);
  return now;
}

/** What the agent on a ticket is printing, kept up to date while the page is
 *  open.
 *
 *  The log is a file the run appends to, so this is a cursor and a timer: the
 *  first ask gets the end of it, every ask after that gets what has been
 *  written since, and the turns are appended to what is already on screen.
 *  Nothing of it is kept in the store — a run is a river, and what is worth
 *  holding is the part being read.
 *
 *  It stops asking when the run is over and there is nothing more to read.
 *  A finished run is a finished file: polling it is asking the same question
 *  of the same bytes every three seconds for as long as the page is open.
 *  Until the ticket moves: a new stage, a new round, a start — what the queue
 *  says of it (`runKey`) — may be a new run, and the asking starts again. */
export function useRun(ticketId: number): {
  turns: Turn[]; live: boolean; loading: boolean; silence: RunSilence; jumped: boolean;
} {
  const conn = useStore((s) => s.conn);
  const readRun = useStore((s) => s.readRun);
  const online = conn === 'online';
  const moved = useStore((s) => runKey(s.ustabasi?.tickets.find((t) => t.id === ticketId)));
  const movedNow = useRef(moved);
  movedNow.current = moved;

  const [list, setList] = useState<Turn[]>([]);
  const [live, setLive] = useState(false);
  const [loading, setLoading] = useState(true);
  const [quiet, setQuiet] = useState<RunSilence>(null);
  const [jumped, setJumped] = useState(false);
  /** In a ref rather than in state: it changes on every poll and nothing draws
   *  it, so a render for it would be a render a second for nothing. */
  const cursor = useRef<string | null>(null);
  /** Where the turn numbering got to, which is not how many turns are on
   *  screen: a record can spend a number without drawing anything, and `trim`
   *  drops turns off the front of a long read. Counting what is drawn gave two
   *  turns the same key on the second page. */
  const numbered = useRef(0);
  const over = useRef(false);
  const busy = useRef(false);
  /** The run the turns on screen are from. A page of another one is its
   *  start, not a jump ahead. */
  const runName = useRef<string | null>(null);
  /** Whether anything has been read for this ticket yet. A page that starts
   *  again is an ordinary first open the first time and a jump every time
   *  after — the reader had fallen more than a page behind. */
  const opened = useRef(false);

  // A different ticket is a different run. Everything on screen belongs to the
  // one that was open, so it goes with it.
  useEffect(() => {
    cursor.current = null;
    numbered.current = 0;
    over.current = false;
    opened.current = false;
    runName.current = null;
    setList([]);
    setJumped(false);
    setLoading(true);
  }, [ticketId]);

  const poll = useCallback(async () => {
    if (!online || busy.current || over.current || !Number.isFinite(ticketId)) return;
    busy.current = true;
    const asked = movedNow.current;
    try {
      const page = await readRun(ticketId, cursor.current);
      cursor.current = page.cursor;
      setLive(!!page.live);
      setQuiet(page.available ? silence(page.reason) : 'noQueue');
      // A page that is not continuous with the last one — a first open, or a
      // reader moved up to the end because it had fallen a page behind —
      // replaces what is on screen rather than being appended to it.
      const fresh = !!page.reset;
      // Read outside the updater rather than inside it: numbering the page is
      // the one part of this that has to happen exactly once, and a state
      // updater is not promised that.
      if (fresh) numbered.current = 0;
      const { turns: more, answers, next } = turns(page.events || [], numbered.current);
      numbered.current = next;
      setList((had) => trim(attach([...(fresh ? [] : had), ...more], answers)));
      const another = !!page.run && page.run !== runName.current;
      if (page.run) runName.current = page.run;
      if (fresh && opened.current) setJumped(!another);
      opened.current = true;
      // Nothing is going to be appended to a run that has ended, and the file
      // has been read to its end — unless the ticket moved while this was out.
      if (!page.live && page.caught_up && movedNow.current === asked) over.current = true;
    } catch (e: any) {
      // A poll that failed against a run already on screen changes nothing: the
      // turns are still the turns, and replacing them with "the queue did not
      // answer" because one request in twenty dropped is the screen panicking.
      // A failure with nothing read yet is the only one worth a sentence.
      if (!opened.current) setQuiet(oldHost(e) ? 'oldHost' : 'offline');
    } finally {
      busy.current = false;
      setLoading(false);
    }
  }, [online, readRun, ticketId]);

  // The ticket moved on since the log was read to its end: a run may have
  // begun, so the log is asked for again.
  useEffect(() => { over.current = false; }, [moved]);

  useFocusEffect(useCallback(() => {
    void poll();
    const timer = setInterval(() => { void poll(); }, RUN_POLL_MS);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') void poll(); });
    return () => { clearInterval(timer); sub.remove(); };
  }, [poll, moved]));

  return { turns: list, live, loading, silence: quiet, jumped };
}

/** What the queue says of a ticket that changes when a run of it may begin or
 *  end: its status, its stage, its round and when it last started. */
export function runKey(t: Ticket | undefined): string {
  return t ? [t.status, t.stage, t.round, t.started_at ?? '', t.round_started_at ?? ''].join('|') : '';
}

/** One card, opened, kept up to date while the page is open: its brief, its
 *  ticket, and what the worker on it is printing as it prints it.
 *
 *  `useRun` above does the same job for a ticket on the computer this phone
 *  holds a socket to. A Divan card is not that: it is on whichever machine it is
 *  on, so it is asked of that machine by name and the answer carries the card's
 *  two faces as well as the page of the run (`store.loadCard`, `src/card.ts`).
 *
 *  What is kept, and the folding of one page of a run into the last, is in the
 *  store and in `src/card.ts` — a screen that held a log would lose it on the
 *  way to another page and back. What is here is the asking: on opening, on the
 *  way back to the foreground, and on a timer that knows the difference between
 *  a worker being watched and a card nobody is working on.
 *
 *  A card that is not the one the store holds answers as a card nothing has been
 *  read about yet, which is what it is: the first page is on its way. */
export function useCard(card: string, host: string | null | undefined): Open {
  const loadCard = useStore((s) => s.loadCard);
  const held = useStore((s) => s.openCard);
  // Not a gate, a dependency: which socket carries the request is the store's
  // business, and what this is for is the ask being made again the moment a
  // connection comes back.
  const conn = useStore((s) => s.conn);
  const open = held && held.id === card && held.host === host ? held : null;
  const live = !!open?.live;
  const mine = useMemo(() => open ?? opening(card, host || ''), [open, card, host]);

  useFocusEffect(useCallback(() => {
    if (!card || !host) return;
    const ask = () => { void loadCard({ card, host }); };
    ask();
    // Three seconds is for a worker being watched; a card nobody is working on
    // is a minute's worth of gentle, which is what a board itself costs.
    const timer = setInterval(ask, live ? RUN_POLL_MS : DIVAN_POLL_MS);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') ask(); });
    return () => { clearInterval(timer); sub.remove(); };
  }, [card, host, live, conn, loadCard]));

  return mine;
}

/** The Divan view of every paired computer, kept fresh while a screen is looking
 *  at it.
 *
 *  `useDivanView`, not `useDivan`: the design system already has one of those
 *  (`components/divan.tsx`) and it hands out tokens. A screen that reached for
 *  the wrong one would be asking for a palette and getting a fleet.
 *
 *  Same shape as `useQueue` above and for the same reason — nothing on the other
 *  end pushes, so the only way to know is to ask — with two differences that
 *  come out of there being several computers rather than one.
 *
 *  It is slower. A dashboard is a minute's worth of gentle: the board moves when
 *  a worker crosses a stage, which is minutes apart, and every tick is one
 *  request per machine rather than one in total. A laptop that is asleep is
 *  woken by each of them.
 *
 *  And it does not care which computer is active. The socket the phone holds
 *  decides where a terminal opens and whose screen is mirrored; a board is every
 *  machine at once, so this reads the paired list and the snapshots and nothing
 *  else. Switching computers leaves what is on screen exactly as it was.
 *
 *  `now` comes from the same slow clock the ticket screens age their lines with,
 *  which is what makes "unreachable · 2h 14m" go on being true while nobody
 *  asks anything. */
export function useDivanView(): DivanView & { reload: () => void } {
  const hosts = useStore((s) => s.hosts);
  const divan = useStore((s) => s.divan);
  const loadDivan = useStore((s) => s.loadDivan);
  const now = useNow();

  const reload = useCallback(() => { void loadDivan(); }, [loadDivan]);

  // Tied to focus rather than to being mounted: a dashboard stays mounted under
  // the project page opened from it, and two screens polling four machines is
  // eight requests for one answer.
  useFocusEffect(useCallback(() => {
    reload();
    const timer = setInterval(reload, DIVAN_POLL_MS);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') reload(); });
    return () => { clearInterval(timer); sub.remove(); };
  }, [reload]));

  // The clock the merge aged the machines against comes back on the view itself
  // (`DivanView.now`): a screen that asked for its own would be a second timer
  // ticking at a second's offset, and two answers to "how long has mini been
  // quiet" on one page.
  const view = useMemo(() => merge(entries(hosts, divan), now), [hosts, divan, now]);
  return { ...view, reload };
}

/** The same merged view, read and never asked for: the line over every page
 *  draws what the screens under it have already polled, and does not start a
 *  second timer of its own. */
export function useDivanShown(): DivanView {
  const hosts = useStore((s) => s.hosts);
  const divan = useStore((s) => s.divan);
  const now = useNow();
  return useMemo(() => merge(entries(hosts ?? [], divan ?? {}), now), [hosts, divan, now]);
}
