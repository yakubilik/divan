/** The company board as the Board page holds it: the last snapshot, and what
 *  was done here that the computer has not answered yet.
 *
 *  Asked for every four seconds while the page is open and the browser tab is
 *  in front, with the `rev` it already has, so an idle board costs a few bytes.
 *  Three things keep a poll from moving what somebody has in hand:
 *
 *   · **nothing is taken while a card is in the air** (`hold`), so no column
 *     closes up under the cursor;
 *   · **nothing is taken while a move or a new item is on its way**, and an
 *     answer that was asked for before one is thrown away: it is the board from
 *     before, and would put the card back for four seconds;
 *   · **what did not change is the same object it was** (`fold`), so only the
 *     cards that did are drawn again.
 *
 *  A move is drawn at once, over the snapshot and not into it, so one that is
 *  refused is simply not drawn any more: the card is where it was and nothing
 *  else has moved.
 *
 *  The item that is open over the board is read by the same clock and under the
 *  same rules, so the two never say different things for longer than a poll.
 *  It is read whole each time: the steps of the agent's ticket are the queue's,
 *  and do not change the board's `rev`.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  answerBoardItem, askBoard, boardItem, boardSnapshot, commentBoardItem, createBoardItem, decideBoardRequest, moveBoardItem,
  updateBoardItem,
} from './actions';
import { afterMove, fold, keep, withItem, type BoardMove } from './board';
import { oldDaemon } from './divan';
import { useFleet } from './fleet';
import { errText } from './i18n';
import type { BoardChange, BoardDraft, BoardEvent, BoardItem, BoardItemDetail, BoardSnapshot } from './protocol';

export const BOARD_POLL_MS = 4000;

/** The last board each computer sent in this tab: coming back to the page draws
 *  it at once, and the first poll says what is new. */
const last = new Map<string, BoardSnapshot>();

/** The item that is open, as the computer last answered it. */
export interface OpenItem {
  id: string;
  detail: BoardItemDetail | null;
  /** Why there is none, in words: it is gone, or it is not this caller's. */
  refused: string;
}

export interface BoardLive {
  board: BoardSnapshot | null;
  /** The item asked for, once the computer has answered about that one. */
  opened: OpenItem | null;
  /** Why there is nothing to draw: the computer's daemon has no such board, or
   *  it was asked and did not answer. */
  none: 'old' | 'failed' | null;
  /** Why the queue was not asked to start an item that was moved, by item. */
  unfiled: Record<string, string>;
  /** A move refused because the item has no English title to be filed under. */
  untitled: BoardMove | null;
  /** Nothing is taken from the computer while this is on. */
  hold: (on: boolean) => void;
  move: (move: BoardMove) => Promise<void>;
  /** Write an item down; `then` moves it on, which is what starts the agent. */
  create: (draft: BoardDraft, then?: Omit<BoardMove, 'id'>) => Promise<void>;
  /** Answer `untitled`, and make that move again; null gives it up. */
  entitle: (title: string | null) => Promise<void>;
  update: (id: string, fields: BoardChange) => Promise<void>;
  comment: (id: string, text: string) => Promise<void>;
  /** The admin's two. */
  answer: (id: string, text: string) => Promise<void>;
  decide: (id: string, decision: 'approve' | 'reject', note: string) => Promise<void>;
  /** The requests being decided: it can take the computer two minutes. */
  deciding: readonly string[];
  /** Any other write to the board (`board.item.plan`, `board.sprint.*`,
   *  `board.meeting.*`), held like the rest; the board is read again behind it. */
  ask: <V = any>(type: string, data: Record<string, unknown>) => Promise<V>;
}

/** `open` is the item that is open over the board, if one is. */
export function useBoardLive(key: string, open: string | null): BoardLive {
  const online = useFleet((s) => s.hosts[key]?.status === 'online');
  const [base, setBase] = useState<BoardSnapshot | null>(() => last.get(key) ?? null);
  const [moves, setMoves] = useState<BoardMove[]>([]);
  const [none, setNone] = useState<BoardLive['none']>(null);
  const [unfiled, setUnfiled] = useState<Record<string, string>>({});
  const [untitled, setUntitled] = useState<BoardMove | null>(null);
  const [opened, setOpened] = useState<OpenItem | null>(null);
  const [deciding, setDeciding] = useState<string[]>([]);
  /** What a poll has to know at the moment it answers rather than when it was
   *  drawn. `turn` counts the writes that have begun or ended. */
  const now = useRef({ asking: false, reading: false, held: false, writing: 0, turn: 0, open });
  now.current.open = open;

  const poll = useCallback(async () => {
    const n = now.current;
    if (n.asking || n.held || n.writing || document.hidden) return;
    if (useFleet.getState().hosts[key]?.status !== 'online') return;
    n.asking = true;
    const turn = n.turn;
    try {
      const said = await boardSnapshot(key, last.get(key)?.rev ?? null);
      if (n.held || turn !== n.turn) return;
      if (!('same' in said)) {
        // Not a board at all: nothing here could draw it.
        if (!Array.isArray(said?.items)) { setNone('old'); return; }
        const next = fold(last.get(key) ?? null, said);
        last.set(key, next);
        setBase(next);
      }
      setNone(null);
    } catch (e: any) {
      setNone(oldDaemon(e) ? 'old' : 'failed');
    } finally {
      n.asking = false;
      // Thrown away because something was written meanwhile: ask again now.
      if (turn !== n.turn) void poll();
    }
  }, [key]);

  const read = useCallback(async () => {
    const n = now.current;
    const id = n.open;
    if (!id || n.reading || n.writing || document.hidden) return;
    if (useFleet.getState().hosts[key]?.status !== 'online') return;
    n.reading = true;
    const turn = n.turn;
    const still = () => turn === n.turn && n.open === id;
    try {
      const said = await boardItem(key, id);
      if (still()) {
        setOpened((was) => {
          const detail = keep(was?.id === id ? was.detail : null, said);
          return was?.id === id && was.detail === detail && !was.refused ? was : { id, detail, refused: '' };
        });
      }
    } catch (e: any) {
      // Only the computer's own no is an answer about the item; anything else
      // is asked again at the next poll.
      if (still() && (e?.code === 'no_such_item' || e?.code === 'not_allowed')) {
        setOpened({ id, detail: null, refused: errText(e.code, e.message) });
      }
    } finally {
      n.reading = false;
      if (!still()) void read();
    }
  }, [key]);

  useEffect(() => {
    if (!online) return undefined;
    const ask = () => { void poll(); void read(); };
    ask();
    const timer = setInterval(ask, BOARD_POLL_MS);
    document.addEventListener('visibilitychange', ask);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', ask);
    };
  }, [online, poll, read]);
  useEffect(() => { void read(); }, [open, read]);

  /** A request that changes the board: no poll is taken until it is answered,
   *  and one goes out the moment it is. */
  const write = useCallback(async <V,>(ask: () => Promise<V>): Promise<V> => {
    const n = now.current;
    n.turn += 1;
    n.writing += 1;
    try {
      return await ask();
    } finally {
      n.turn += 1;
      n.writing -= 1;
      void poll();
      void read();
    }
  }, [poll, read]);

  /** The answer, into the snapshot the next poll is laid over. */
  const take = useCallback((change: (items: BoardSnapshot['items']) => BoardSnapshot['items']) => {
    const was = last.get(key);
    if (!was) return;
    const next = { ...was, items: change(was.items) };
    last.set(key, next);
    setBase(next);
  }, [key]);

  /** …and into the item that is open, with what was just said under it. */
  const settle = useCallback((id: string, item: BoardItem | null, event?: BoardEvent) => {
    if (item) take((items) => items.map((i) => (i.id === id ? item : i)));
    setOpened((was) => {
      if (was?.id !== id || !was.detail) return was;
      const { activity } = was.detail;
      const said = event && !activity.some((e) => e.id === event.id) ? [...activity, event] : activity;
      return { ...was, detail: { ...was.detail, item: item ?? was.detail.item, activity: said } };
    });
  }, [take]);

  const move = useCallback(async (m: BoardMove) => {
    setMoves((list) => [...list, m]);
    setUnfiled(({ [m.id]: _, ...rest }) => rest);
    try {
      const { item, error } = await write(() => moveBoardItem(key, m.id, m.column, m.position));
      take((items) => afterMove(items, m).map((i) => (i.id === item.id ? item : i)));
      if (error) setUnfiled((u) => ({ ...u, [m.id]: error }));
    } catch (e: any) {
      // Refused, or never heard: the card is back where it was. The one thing
      // a person can put right is asked for.
      if (e?.code === 'needs_english_title') setUntitled(m);
    } finally {
      setMoves((list) => list.filter((x) => x !== m));
    }
  }, [key, take, write]);

  const create = useCallback(async (draft: BoardDraft, then?: Omit<BoardMove, 'id'>) => {
    const { item } = await write(() => createBoardItem(key, draft));
    take((items) => withItem(items, item));
    if (then) void move({ ...then, id: item.id });
  }, [key, move, take, write]);

  const entitle = useCallback(async (title: string | null) => {
    if (title != null && untitled) {
      const { id } = untitled;
      await write(() => updateBoardItem(key, id, { ticket_title: title }));
      void move(untitled);
    }
    setUntitled(null);
  }, [key, move, untitled, write]);

  const update = useCallback(async (id: string, fields: BoardChange) => {
    settle(id, (await write(() => updateBoardItem(key, id, fields))).item);
  }, [key, settle, write]);

  const comment = useCallback(async (id: string, text: string) => {
    settle(id, null, (await write(() => commentBoardItem(key, id, text))).event);
  }, [key, settle, write]);

  const answer = useCallback(async (id: string, text: string) => {
    const said = await write(() => answerBoardItem(key, id, text));
    settle(id, said.item, said.event);
  }, [key, settle, write]);

  // Not a `write`: it can take two minutes, and the board is not held for it.
  // Only what was asked before the answer is thrown away.
  const decide = useCallback(async (id: string, decision: 'approve' | 'reject', note: string) => {
    setDeciding((ids) => [...ids, id]);
    try {
      const { item } = await decideBoardRequest(key, id, decision, note);
      now.current.turn += 1;
      settle(id, item);
    } finally {
      setDeciding((ids) => ids.filter((x) => x !== id));
      void poll();
      void read();
    }
  }, [key, poll, read, settle]);

  const ask = useCallback(<V,>(type: string, data: Record<string, unknown>) => (
    write(() => askBoard<V>(key, type, data))), [key, write]);

  const hold = useCallback((on: boolean) => {
    now.current.held = on;
    if (!on) void poll();
  }, [poll]);

  const board = useMemo(
    () => base && (moves.length ? { ...base, items: moves.reduce(afterMove, base.items) } : base), [base, moves]);

  return {
    board, none, unfiled, untitled, deciding, opened: opened?.id === open ? opened : null,
    hold, move, create, entitle, update, comment, answer, decide, ask,
  };
}
