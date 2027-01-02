// Multi-machine Divan boards, company boards, open cards, and ticket queue actions.
import type { StoreApi } from 'zustand';
import { errText } from './i18n';
import type {
  BoardItem, BoardItemDetail, BoardSame, BoardSnapshot, DivanCard, DivanCardDetail,
  DivanSnapshot, RunPage, TicketReport, UstabasiSnapshot,
} from './protocol';
import { oldHost } from './tickets';
import { answered, DIVAN_TIMEOUT_MS, Polls, silent, type HostDivan } from './divan';
import { doorOf, NO_BOARD, tookBoard, withItem, type Doors, type HostBoard, type OpenBoardItem } from './board';
import { missed, opening, took, type Open, type Say } from './card';
import { filed, NO_DRAFT } from './compose';
import type { Moved, State, StoredHost } from './store';

type ClientCall = { call: <T = any>(type: string, data: Record<string, any>, timeoutMs?: number) => Promise<T> };
type OnHost = <T = any>(hostId: string, type: string, data: Record<string, any>, timeoutMs?: number) => Promise<T>;

export type BoardActionKeys =
  | 'compose' | 'drafts' | 'setCompose' | 'setDraft'
  | 'divan' | 'openCard' | 'boardDoors' | 'boards' | 'boardAt' | 'boardItem'
  | 'loadUstabasi' | 'loadDivan' | 'loadBoard' | 'setBoardAt' | 'loadBoardItem' | 'writeBoard'
  | 'readRun' | 'ticketReport' | 'queueNotices'
  | 'loadCard' | 'sayCard' | 'answerCard' | 'handCard' | 'openItem' | 'setAdminsOnly'
  | 'moveCard' | 'createCard' | 'noteTicket';

export function createBoardActions({ set, get, client, onHost, isActive, saveDoors }: {
  set: StoreApi<State>['setState'];
  get: () => State;
  client: ClientCall;
  onHost: OnHost;
  isActive: (h: StoredHost) => boolean;
  saveDoors: (doors: Doors) => void;
}): {
  learnDoor: (id: string, info: any) => void;
  askDoors: () => Promise<void>;
  withoutBoard: (id: string) => Partial<State>;
  actions: Pick<State, BoardActionKeys>;
} {
  /** Which machines have a Divan poll out right now, and whose answer is still
   *  worth keeping. Outside store state: it is about requests in flight, not
   *  about anything a screen draws, and a re-render has no business being
   *  triggered by it. The rules themselves are `Polls` (`src/divan.ts`), where
   *  they can be driven without a phone. */
  const polls = new Polls();

  /** …and which card has one out. One value rather than a set because one card
   *  is open at a time — but the card itself rather than a flag: a read still
   *  out for the card somebody has just left must not be the reason the card
   *  they opened waits a minute for its first page. */
  let cardPoll: string | null = null;

  /** The same two for the company board and its open item. */
  const boardPolls = new Polls();
  const itemPolls = new Polls();

  /** A computer said where its company board is, or that it has none. */
  function learnDoor(id: string, info: any) {
    const door = doorOf(info);
    if ((get().boardDoors[id] ?? null) === door || !get().hosts.some((h) => h.id === id)) return;
    const boardDoors = { ...get().boardDoors };
    if (door) boardDoors[id] = door; else delete boardDoors[id];
    set({ boardDoors });
    saveDoors(boardDoors);
  }

  /** Ask every paired computer but the one on the socket. One that does not
   *  answer keeps what it said last: asleep is not "has no board". */
  async function askDoors() {
    await Promise.all(get().hosts.filter((h) => !isActive(h)).map(async (h) => {
      try { learnDoor(h.id, await onHost(h.id, 'host.info', {})); } catch { /* asleep, or away */ }
    }));
  }

  /** Nothing of a computer's board is kept once it is not this phone's to read. */
  function withoutBoard(id: string): Partial<State> {
    const boards = { ...get().boards }; delete boards[id];
    const boardDoors = { ...get().boardDoors }; delete boardDoors[id];
    saveDoors(boardDoors);
    return { boards, boardDoors, ...(get().boardItem?.host === id ? { boardItem: null } : {}) };
  }

  const actions: Pick<State, BoardActionKeys> = {
    compose: NO_DRAFT,
    drafts: {},
    divan: {},
    openCard: null,
    boardDoors: {},
    boards: {},
    boardAt: { host: null, project: null },
    boardItem: null,

    setCompose: (patch) => { set({ compose: { ...get().compose, ...patch } }); },
    setDraft: (project, patch) => {
      set({ drafts: { ...get().drafts, [project]: { ...(get().drafts[project] ?? NO_DRAFT), ...patch } } });
    },

    loadUstabasi: async () => {
      const host = get().activeHostId;
      try {
        const snap = await client.call<UstabasiSnapshot>('ustabasi.list', {});
        set({ ustabasi: { available: !!snap?.available, tickets: snap?.tickets ?? [], queue: snap?.queue ?? {} },
              ustabasiError: null, ustabasiOld: false });
      } catch (e: any) {
        if (get().activeHostId !== host) return;   // the computer chosen since has its own answer
        // Three different silences, and the wall says which: a daemon that
        // predates the two requests, a queue that would not open, and a
        // connection that went away mid-poll (which is already on screen).
        set({ ustabasiError: e?.message ?? null, ustabasiOld: oldHost(e) });
      }
    },

    loadDivan: async (only) => {
      const targets = get().hosts.filter((h) => !only || h.id === only);
      // Every machine at once, and each on its own clock: one that is asleep
      // must not hold up the view, so nothing here awaits another host's turn.
      await Promise.all(targets.map(async (h) => {
        // A poll that is still out is the answer to this one. Without this, a
        // foreground while a timer's requests are in flight is two requests per
        // machine, and a machine that always times out never stops being asked.
        const era = polls.start(h.id);
        if (era == null) return;
        // …and an answer from before something was written to this board is not
        // an answer about now: it comes back without the card that was just
        // filed on it, and drawing it would take that card off the board again.
        const put = (d: HostDivan) => {
          if (!polls.keep(h.id, era)) return;
          set((st) => ({ divan: { ...st.divan, [h.id]: d } }));
        };
        try {
          const snap = await onHost<DivanSnapshot>(h.id, 'divan.snapshot', {}, DIVAN_TIMEOUT_MS);
          put(answered(snap, Date.now() / 1000));
        } catch (e: any) {
          // The last answer stays, and `silent` is where that rule lives — the
          // one the merged view is built on, so it is checked where the merge is
          // rather than written out again here.
          put(silent(get().divan[h.id], e?.message ?? null, oldHost(e)));
        } finally {
          polls.done(h.id);
        }
      }));
    },

    loadBoard: async (host) => {
      const era = boardPolls.start(host);
      if (era == null) return;              // the one that is out is the answer
      const put = (next: (had: HostBoard) => HostBoard) => {
        if (!boardPolls.keep(host, era)) return;      // from before something written since
        set((st) => {
          const had = st.boards[host] ?? NO_BOARD;
          const now = next(had);
          // An unchanged board is asked about every four seconds and draws nothing.
          return now.snap === had.snap && now.error === had.error ? {} : { boards: { ...st.boards, [host]: now } };
        });
      };
      try {
        const rev = get().boards[host]?.snap?.rev;
        const got = await onHost<BoardSnapshot | BoardSame>(host, 'board.snapshot', rev == null ? {} : { since: rev });
        put((had) => ({ snap: tookBoard(had.snap, got), error: null }));
      } catch (e: any) {
        put((had) => ({ ...had, error: errText(e?.code, e?.message) }));
      } finally { boardPolls.done(host); }
    },

    setBoardAt: (boardAt) => set({ boardAt }),

    loadBoardItem: async (host, id) => {
      const mine = (o: OpenBoardItem | null): o is OpenBoardItem => !!o && o.id === id && o.host === host;
      if (!mine(get().boardItem)) set({ boardItem: { host, id, detail: null, error: null, gone: false } });
      const key = `${host}:${id}`;
      const era = itemPolls.start(key);
      if (era == null) return;
      const put = (patch: Partial<OpenBoardItem>) => {
        if (!itemPolls.keep(key, era)) return;
        set((st) => {
          const had = st.boardItem;
          if (!mine(had) || (Object.keys(patch) as (keyof OpenBoardItem)[]).every((k) => patch[k] === had[k])) return {};
          return { boardItem: { ...had, ...patch } };
        });
      };
      try {
        const got = await onHost<BoardItemDetail>(host, 'board.item.get', { item_id: id });
        // The same answer is the same object, so it is not drawn again.
        const had = get().boardItem?.detail;
        put({ detail: JSON.stringify(had) === JSON.stringify(got) ? had : got, error: null, gone: false });
      } catch (e: any) {
        put({ error: errText(e?.code, e?.message), gone: e?.code === 'no_such_item' });
      } finally { itemPolls.done(key); }
    },

    writeBoard: async (host, type, data, timeoutMs) => {
      const got = await onHost<any>(host, type, data, timeoutMs);
      // Whatever was asked before this write is about a board that is gone.
      boardPolls.wrote(host);
      const item: BoardItem | undefined = got?.item;
      const id = item?.id ?? String(data.item_id ?? '');
      itemPolls.wrote(`${host}:${id}`);
      if (item) set((st) => {
        const had = st.boards[host];
        const open = st.boardItem;
        return {
          ...(had?.snap ? { boards: { ...st.boards, [host]: { ...had, snap: withItem(had.snap, item) } } } : {}),
          ...(open?.detail && open.host === host && open.id === item.id
            ? { boardItem: { ...open, detail: { ...open.detail, item } } } : {}),
        };
      });
      const open = get().boardItem;
      await Promise.all([get().loadBoard(host), open?.host === host && open.id === id ? get().loadBoardItem(host, id) : null]);
      return got;
    },

    readRun: async (id, cursor) => {
      return await client.call<RunPage>('ustabasi.run', { id, ...(cursor ? { cursor } : {}) });
    },

    ticketReport: async (id) => client.call<TicketReport>('ustabasi.report', { id }),

    queueNotices: async (after) => client.call('ustabasi.notifications', { after }),

    loadCard: async ({ card, host }) => {
      const had = get().openCard;
      const mine = (o: Open | null) => !!o && o.id === card && o.host === host;
      // Another card than the one that was open is a different run and a
      // different brief; nothing of the last one is carried over.
      if (!mine(had)) set({ openCard: opening(card, host) });
      // A read that is still out for this card is the answer to this one.
      // Without it, a foreground while a request is in flight is two requests
      // for one page, and a machine that always times out never stops being
      // asked.
      const key = `${host}:${card}`;
      if (cardPoll === key) return;
      cardPoll = key;
      try {
        const open = get().openCard!;
        const got = await onHost<DivanCardDetail>(host, 'divan.card.get',
          { card_id: card, ...(open.cursor ? { cursor: open.cursor } : {}) });
        set((st) => (mine(st.openCard) ? { openCard: took(st.openCard!, got, Date.now() / 1000) } : {}));
      } catch (e: any) {
        set((st) => (mine(st.openCard)
          ? { openCard: missed(st.openCard!, e?.message ?? null, oldHost(e)) } : {}));
      } finally {
        if (cardPoll === key) cardPoll = null;
      }
    },

    sayCard: async (to, text) => {
      const open = get().openCard;
      if (!open) return;
      // Where in the log it was said. The run's own file has no clock in it, so
      // a sentence's place among its steps is not something that can be worked
      // out later — it is what the screen knows at the moment it is sent.
      const mine: Say = { id: `say-${Date.now()}`, at: Date.now() / 1000, text,
                          after: open.turns.length };
      const put = (list: (said: Say[]) => Say[]) =>
        set((st) => (st.openCard ? { openCard: { ...st.openCard, said: list(st.openCard.said) } } : {}));
      put((said) => [...said, mine]);
      try {
        await get().answerCard(to, text);
      } catch (e) {
        // A sentence the machine never took is not in the log, whatever the
        // screen said for a second.
        put((said) => said.filter((s) => s.id !== mine.id));
        throw e;
      }
    },

    answerCard: async (what, text) => {
      await onHost(what.host, 'ustabasi.note', { id: what.ticket, text });
      // The note re-opens the ticket on that computer, so its board is stale the
      // moment this returns — and the whole point of the screen the answer came
      // from is that the card stops waiting once it has been answered. Only the
      // machine that was written to: asking the other three would be three
      // requests about a thing that did not change. A poll already out is
      // about the board before the note (`wrote`): its answer is not drawn,
      // and the read after the write goes out beside it.
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    handCard: async (what, executor) => {
      await onHost(what.host, 'divan.card.executor', { card_id: what.card, executor });
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    openItem: async (what, d) => {
      await onHost(what.host, 'divan.project.open', {
        project_id: what.project, item_id: what.item,
        ...(d.set ? { set: d.set } : {}),
        ...(d.comment != null ? { comment: d.comment, who: 'you' } : {}),
      });
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    setAdminsOnly: async (what, adminsOnly) => {
      await onHost(what.host, 'divan.project.update', { project_id: what.project, admins_only: adminsOnly });
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    moveCard: async (what) => {
      // Position omitted rather than sent as null: no position means the bottom
      // of the column it is arriving in, which is what the daemon's own `move`
      // reads an absent one as.
      const at = what.position == null ? {} : { position: what.position };
      const r = await onHost(what.host, 'divan.card.move',
                             { card_id: what.card, column: what.column, ...at }) as Moved;
      polls.wrote(what.host);
      await get().loadDivan(what.host);
      return { error: r?.error || '' };
    },

    createCard: async ({ host, card }) => {
      const made = await onHost<DivanCard>(host, 'divan.card.create', card);
      // The second half of filing, and the whole of "it appears on the board
      // without a refresh". The board is merged out of the last answer each
      // machine gave and the next one is a minute away, so it is told rather
      // than asked: the row that came back is the row that snapshot will carry
      // (`compose.filed`), and `wrote` is what stops a poll that went out
      // before the card from taking it off the board again.
      polls.wrote(host);
      set((st) => ({ divan: filed(st.divan, host, made) }));
      // …and the ordinary read after it, for whatever else that machine has
      // done. Best effort and only that machine: the board is already right
      // without it, and a quiet one's read runs to the timeout.
      void get().loadDivan(host);
      return made;
    },

    noteTicket: async (id, text) => {
      const r = await client.call<{ ok?: boolean; message?: string }>('ustabasi.note', { id, text });
      // The note re-queues the ticket on the computer, so the wall is stale the
      // moment this returns — and the whole point of the screen is that the red
      // goes away when it has been answered.
      await get().loadUstabasi();
      return r?.message || '';
    },
  };

  return { learnDoor, askDoors, withoutBoard, actions };
}
