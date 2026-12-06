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
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { boardSnapshot, createBoardItem, moveBoardItem, updateBoardItem } from './actions';
import { afterMove, fold, withItem, type BoardMove } from './board';
import { oldDaemon } from './divan';
import { useFleet } from './fleet';
import type { BoardDraft, BoardSnapshot } from './protocol';

export const BOARD_POLL_MS = 4000;

/** The last board each computer sent in this tab: coming back to the page draws
 *  it at once, and the first poll says what is new. */
const last = new Map<string, BoardSnapshot>();

export interface BoardLive {
  board: BoardSnapshot | null;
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
}

export function useBoardLive(key: string): BoardLive {
  const online = useFleet((s) => s.hosts[key]?.status === 'online');
  const [base, setBase] = useState<BoardSnapshot | null>(() => last.get(key) ?? null);
  const [moves, setMoves] = useState<BoardMove[]>([]);
  const [none, setNone] = useState<BoardLive['none']>(null);
  const [unfiled, setUnfiled] = useState<Record<string, string>>({});
  const [untitled, setUntitled] = useState<BoardMove | null>(null);
  /** What a poll has to know at the moment it answers rather than when it was
   *  drawn. `turn` counts the writes that have begun or ended. */
  const now = useRef({ asking: false, held: false, writing: 0, turn: 0 });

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

  useEffect(() => {
    if (!online) return undefined;
    void poll();
    const timer = setInterval(() => { void poll(); }, BOARD_POLL_MS);
    const wake = () => { void poll(); };
    document.addEventListener('visibilitychange', wake);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', wake);
    };
  }, [online, poll]);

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
    }
  }, [poll]);

  /** The answer, into the snapshot the next poll is laid over. */
  const take = useCallback((change: (items: BoardSnapshot['items']) => BoardSnapshot['items']) => {
    const was = last.get(key);
    if (!was) return;
    const next = { ...was, items: change(was.items) };
    last.set(key, next);
    setBase(next);
  }, [key]);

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

  const hold = useCallback((on: boolean) => {
    now.current.held = on;
    if (!on) void poll();
  }, [poll]);

  const board = useMemo(
    () => base && (moves.length ? { ...base, items: moves.reduce(afterMove, base.items) } : base), [base, moves]);

  return { board, none, unfiled, untitled, hold, move, create, entitle };
}
