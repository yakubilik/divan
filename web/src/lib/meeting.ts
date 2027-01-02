/** Meetings: the room recorded here and written down on the computer while it
 *  talks.
 *
 *  What the computer does with it is daemon/divan/meeting.py. What is here is
 *  the half that must not lose a word. The microphone is cut into pieces of
 *  about two minutes, at a pause, and a piece is in this browser's own storage
 *  (IndexedDB) before anything tries to send it; the piece still being
 *  recorded is written there too, every few seconds. Sending is a queue that
 *  keeps going until the computer has said yes to every piece, in order: a
 *  dropped connection or a computer that does not answer only makes it wait,
 *  and what is left goes when the line is back or the panel is open again. A
 *  piece leaves this browser once the computer has it, and the meeting once
 *  the computer has its end.
 *
 *  A tab closed in the middle of a meeting ends it there: the next panel to
 *  open sends what was kept, the open piece included, and the end with it.
 */
import { create } from 'zustand';
import { meetingFile, meetingRequest } from './actions';
import { openMic, type Mic } from './dictate';
import { useFleet } from './fleet';
import { t } from './i18n';

const RATE = 16000;
/** A piece is cut at the first pause after this long… */
const PIECE_S = 120;
/** …and here whatever is being said. */
const PIECE_MAX_S = 140;
/** A pause: this long under `QUIET`. */
const PAUSE_S = 0.4;
const QUIET = 0.012;
/** How often the open piece is written down here as well. */
const KEEP_S = 15;
/** A meeting whose recording tab has not said it is alive for this long was
 *  cut off (a reload, a crash, a closed lid) and is ended as it stands. */
const ORPHAN_MS = 60_000;
/** The shortest last piece worth sending. */
const MIN_TAIL_S = 0.5;
const BACKOFF_MAX_MS = 60_000;

export interface Line { speaker: number; start: number; end: number; text: string }
export interface Speaker { name: string; by: string }
/** One of the people of the Divan (`GET /meeting/people`). */
export interface Person { key: string; name: string }

/** A meeting as the computer has it. */
export interface MeetingView {
  id: string; title: string; started_at: number; ended_at: number | null;
  /** `writing`: over, and the last of it is being written down and summed up. */
  status: 'recording' | 'writing' | 'done';
  /** Pieces the computer was told the meeting has (once it is over), has, and has written down. */
  pieces: number | null; received: number; written: number;
  /** Seconds of it the computer has. */
  seconds: number;
  speakers: Record<string, Speaker>;
  summary: string;
  /** Markdown; `""` when nothing was decided, null on a meeting from before decisions. */
  decisions: string | null;
  /** The people of the Divan in the room, picked when it started. */
  participants: Person[];
  /** The keys it was shared with. */
  shared_with: string[];
  /** Minutes somebody else shared: a meeting that is only read here. */
  shared_by: Person | null;
  /** The summary could not be written or posted; `retryMeeting` tries again. */
  failed: boolean;
  /** The chat the summary was posted in. */
  chat_id: string | null;
}
export interface MeetingFull extends MeetingView { lines: Line[]; notes: string[] }

/** A meeting as this browser holds it, until the computer has all of it. */
export interface Local {
  id: string; host: string; title: string; started_at: number; ended_at: number | null;
  participants?: Person[];
  /** Pieces cut and kept here, and how many of them the computer has. */
  cut: number; sent: number;
  /** The piece being recorded is kept here as piece `cut`. */
  open: boolean;
  /** The computer has the meeting, with its title as it is now. */
  opened: boolean;
  /** When the tab recording it last said it still is. */
  beat: number;
  /** Why the computer refused it: shown, and tried again when the computer may have changed or on demand. */
  refused?: string;
  refused_status?: number;
}

/** The recording in this tab. */
export interface Recording {
  id: string; host: string; title: string; started: number;
  seconds: number;
  /** The microphone's level, 0–1, for a meter. */
  level: number;
}

interface MeetingsState {
  rec: Recording | null;
  /** What this browser still has to send, by meeting. */
  local: Local[];
  /** The last try to send had no answer: offline, or the computer is not reachable.
   *  Everything is kept and sent when it answers again. */
  waiting: boolean;
  /** Why, in words, when `waiting`. */
  problem: string | null;
  /** Per-meeting send failure, cleared once that meeting's upload goes through. */
  problems: Record<string, string>;
  /** A failure reading this browser's own storage during `drain`. */
  storageProblem: string | null;
  /** What stopped a recording here: a storage that would not keep it, or
   *  another tab that ended it. Stays until the next meeting starts. */
  notice: string | null;
}

export const useMeetings = create<MeetingsState>(() => ({
  rec: null, local: [], waiting: false, problem: null, problems: {}, storageProblem: null, notice: null,
}));

/* ── this browser's storage ─────────────────────────────────────────────── */

type StoreName = 'meetings' | 'pieces';
let opening: Promise<IDBDatabase> | null = null;

function idb(): Promise<IDBDatabase> {
  return opening ??= new Promise((resolve, reject) => {
    const r = indexedDB.open('divan-meetings', 1);
    r.onupgradeneeded = () => {
      r.result.createObjectStore('meetings', { keyPath: 'id' });
      r.result.createObjectStore('pieces');
    };
    r.onsuccess = () => {
      // Safari closes a connection under a page now and then; the next
      // request opens another rather than failing on the closed one.
      r.result.onclose = () => { opening = null; };
      resolve(r.result);
    };
    r.onerror = () => { opening = null; reject(r.error); };
  });
}

/** One request in a transaction of its own, answered once it is on disk. */
async function one<T>(store: StoreName, mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest): Promise<T> {
  const d = await idb();
  return new Promise<T>((resolve, reject) => {
    const tx = d.transaction(store, mode);
    const r = fn(tx.objectStore(store));
    tx.oncomplete = () => resolve(r.result as T);
    tx.onerror = tx.onabort = () => reject(tx.error ?? r.error);
  });
}

const pieceKey = (id: string, seq: number) => `${id}:${seq}`;
const locals = () => one<Local[]>('meetings', 'readonly', (s) => s.getAll());
const getLocal = (id: string) => one<Local | undefined>('meetings', 'readonly', (s) => s.get(id));
const dropLocal = (id: string) => one('meetings', 'readwrite', (s) => s.delete(id));
const putPiece = (id: string, seq: number, pcm: ArrayBuffer) => one('pieces', 'readwrite', (s) => s.put(pcm, pieceKey(id, seq)));
const getPiece = (id: string, seq: number) => one<ArrayBuffer | undefined>('pieces', 'readonly', (s) => s.get(pieceKey(id, seq)));
const dropPiece = (id: string, seq: number) => one('pieces', 'readwrite', (s) => s.delete(pieceKey(id, seq)));

/** Read, change and write one meeting in a single transaction: the recorder
 *  and the sender both change it, and neither may undo the other. */
async function change(id: string, fn: (m: Local) => void): Promise<Local | undefined> {
  const d = await idb();
  return new Promise((resolve, reject) => {
    const tx = d.transaction('meetings', 'readwrite');
    const s = tx.objectStore('meetings');
    let m: Local | undefined;
    const r = s.get(id);
    r.onsuccess = () => {
      m = r.result;
      if (m) { fn(m); s.put(m); }
    };
    tx.oncomplete = () => resolve(m);
    tx.onerror = tx.onabort = () => reject(tx.error);
  });
}

/** The recording tab holds a lock named after its meeting for as long as it
 *  records (Web Locks, shared by every tab of this panel and let go when the
 *  tab goes). Where there are no locks, its heartbeat stands in. */
const lockName = (id: string) => `divan-meeting:${id}`;
let unlock: (() => void) | null = null;

function holdLock(id: string): void {
  const locks = (navigator as any).locks;
  if (!locks?.request) return;
  void locks.request(lockName(id), () => new Promise<void>((done) => { unlock = done; }));
}

async function recordedElsewhere(id: string): Promise<boolean | null> {
  const locks = (navigator as any).locks;
  if (!locks?.query) return null;
  const { held = [] } = await locks.query();
  return held.some((l: { name?: string }) => l.name === lockName(id));
}

/** Ended as it stands: a tab that stopped recording it without saying so.
 *  Decided again inside the transaction, on the meeting as it is now. */
function orphaned(live: boolean | null) {
  return (m: Local) => {
    if (m.ended_at || live || (live === null && Date.now() - m.beat <= ORPHAN_MS)) return;
    if (m.open) { m.cut += 1; m.open = false; }
    m.ended_at = m.beat / 1000;
  };
}

async function refresh(): Promise<void> {
  try {
    useMeetings.setState({ local: await locals() });
  } catch { /* no storage: `problem` says so where it matters */ }
}

/* ── the microphone ─────────────────────────────────────────────────────── */

let mic: Mic | null = null;
let buf = new Int16Array(RATE * (PIECE_MAX_S + 2));
let len = 0;
let quiet = 0;
let heard = 0;
let keptAt = 0;
let shownAt = 0;
let peak = 0;
/** The recorder's writes, in the order they were made. */
let keeping: Promise<unknown> = Promise.resolve();
let wake: { release: () => Promise<void>; released?: boolean } | null = null;

function newId(): string {
  // crypto.randomUUID needs a secure page; getRandomValues does not.
  const b = crypto.getRandomValues(new Uint8Array(12));
  return Date.now().toString(36) + '-' + Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
}

function keep(work: () => Promise<unknown>): Promise<unknown> {
  keeping = keeping.then(work).catch((e) => {
    // Nothing more can be kept here: stop, rather than record into nothing.
    const why = t('meetingNotKept', { why: String(e?.message ?? e) });
    if (useMeetings.getState().rec) halt(why);
    else useMeetings.setState({ notice: why });
  });
  return keeping;
}

/** A piece written down here, tried again on a fresh connection before it is given up. */
async function putPieceSurely(id: string, seq: number, pcm: ArrayBuffer): Promise<void> {
  for (let attempt = 0; ; attempt++) {
    try {
      await putPiece(id, seq, pcm);
      return;
    } catch (e) {
      if (attempt >= 2) throw e;
      opening = null;
      await new Promise((r) => setTimeout(r, 500));
    }
  }
}

function onBlock(block: Float32Array) {
  const rec = useMeetings.getState().rec;
  if (!rec) return;
  if (len + block.length > buf.length) cut();
  let sum = 0;
  for (let i = 0; i < block.length; i++) {
    const v = Math.max(-1, Math.min(1, block[i]));
    buf[len++] = v * 32767;
    sum += v * v;
  }
  const rms = Math.sqrt(sum / Math.max(1, block.length));
  peak = Math.max(peak, rms);
  quiet = rms < QUIET ? quiet + block.length : 0;
  heard += block.length;
  const s = len / RATE;
  if ((s >= PIECE_S && quiet >= PAUSE_S * RATE) || s >= PIECE_MAX_S) cut();
  else if ((heard - keptAt) / RATE >= KEEP_S) keepOpen();
  if (heard - shownAt >= RATE / 10) {
    shownAt = heard;
    useMeetings.setState({ rec: { ...rec, seconds: heard / RATE, level: Math.min(1, peak * 4) } });
    peak = 0;
  }
}

/** The piece so far, as a buffer of its own. */
const taken = () => buf.slice(0, len).buffer as ArrayBuffer;

/** The meeting was ended under this tab (another tab took it for cut off):
 *  what was kept is on its way, and this recording stops rather than record
 *  into a meeting that is over. */
function lost(m: Local | undefined): boolean {
  if (m && !m.ended_at) return false;
  halt(t('meetingEndedElsewhere'));
  return true;
}

/** Stop recording here, saying why; what was kept goes on being sent. */
function halt(why: string) {
  mic?.close();
  mic = null;
  len = 0;
  unlock?.();
  unlock = null;
  useMeetings.setState({ rec: null, notice: why });
  window.removeEventListener('beforeunload', warnLeaving);
  void refresh();
  void drain();
}

function cut() {
  const rec = useMeetings.getState().rec;
  if (!rec || !len) return;
  const piece = taken();
  len = 0; quiet = 0; keptAt = heard;
  void keep(async () => {
    const m = await getLocal(rec.id);
    if (lost(m) || !m) return;
    await putPieceSurely(rec.id, m.cut, piece);
    await change(rec.id, (x) => { x.cut += 1; x.open = false; x.beat = Date.now(); });
    void refresh();
    void drain();
  });
}

function keepOpen() {
  const rec = useMeetings.getState().rec;
  if (!rec || !len) return;
  const piece = taken();
  keptAt = heard;
  void keep(async () => {
    const m = await getLocal(rec.id);
    if (lost(m) || !m) return;
    await putPiece(rec.id, m.cut, piece);
    await change(rec.id, (x) => { x.open = true; x.beat = Date.now(); });
  });
}

async function holdScreen() {
  try {
    wake = await (navigator as any).wakeLock?.request('screen') ?? null;
  } catch {
    wake = null;
  }
}

function warnLeaving(e: BeforeUnloadEvent) {
  e.preventDefault();
  e.returnValue = '';
}

/** Stop recording here when the microphone disappears: what was heard so far
 *  is cut into its piece and ended, and the page says so at once. */
function loseMic(id: string) {
  const rec = useMeetings.getState().rec;
  if (!rec || rec.id !== id) return;
  mic?.close();
  mic = null;
  const tail = len >= MIN_TAIL_S * RATE ? taken() : null;
  len = 0;
  unlock?.();
  unlock = null;
  window.removeEventListener('beforeunload', warnLeaving);
  void wake?.release().catch(() => {});
  wake = null;
  useMeetings.setState({ rec: null, notice: t('dictateNoMicrophoneAnswered') });
  void keep(async () => {
    const m = await getLocal(id);
    if (!m || m.ended_at) return;
    if (tail) await putPieceSurely(id, m.cut, tail);
    else await dropPiece(id, m.cut);
    await change(id, (x) => {
      if (tail) x.cut += 1;
      x.open = false;
      x.ended_at = Date.now() / 1000;
      x.beat = Date.now();
    });
    void refresh();
    void drain();
  });
}

/** Start recording a meeting on computer `host`. Throws when the microphone
 *  or this browser's storage will not do it; nothing is left behind then. */
export async function startMeeting(host: string, title: string, participants: Person[] = []): Promise<string> {
  if (useMeetings.getState().rec) throw new Error(t('meetingAlreadyRecording'));
  const id = newId();
  holdLock(id);
  len = 0; quiet = 0; heard = 0; keptAt = 0; shownAt = 0; peak = 0;
  let opened: Mic;
  let lostWhileStarting = false;
  try {
    // The microphone first: a meeting is kept, and sent, only once there is one.
    opened = await openMic(onBlock, true, () => {
      if (useMeetings.getState().rec?.id === id) loseMic(id);
      else lostWhileStarting = true;
    });
  } catch (e) {
    unlock?.();
    throw e;
  }
  const now = Date.now();
  try {
    // Then storage: a recording that could not be kept is worse than none.
    await one('meetings', 'readwrite', (s) => s.put({
      id, host, title, started_at: now / 1000, ended_at: null, cut: 0, sent: 0,
      open: false, opened: false, beat: now, participants,
    } satisfies Local));
  } catch (e) {
    opened.close();
    unlock?.();
    throw e;
  }
  if (lostWhileStarting) {
    opened.close();
    await dropLocal(id).catch(() => {});
    unlock?.();
    throw new Error(t('dictateNoMicrophoneAnswered'));
  }
  mic = opened;
  void (navigator.storage as any)?.persist?.();
  useMeetings.setState({ rec: { id, host, title, started: now, seconds: 0, level: 0 }, notice: null });
  void holdScreen();
  window.addEventListener('beforeunload', warnLeaving);
  void refresh();
  void drain();
  return id;
}

/** Stop and end the meeting: the rest of it is sent, and the computer sums it up. */
export async function stopMeeting(): Promise<void> {
  const rec = useMeetings.getState().rec;
  if (!rec) return;
  mic?.close();
  mic = null;
  const tail = len >= MIN_TAIL_S * RATE ? taken() : null;
  len = 0;
  await keep(async () => {
    const m = await getLocal(rec.id);
    if (!m) return;
    if (tail) await putPieceSurely(rec.id, m.cut, tail);
    else await dropPiece(rec.id, m.cut);
    await change(rec.id, (x) => {
      if (tail) x.cut += 1;
      x.open = false;
      x.ended_at = Date.now() / 1000;
      x.beat = Date.now();
    });
  });
  useMeetings.setState({ rec: null });
  unlock?.();
  unlock = null;
  window.removeEventListener('beforeunload', warnLeaving);
  void wake?.release().catch(() => {});
  wake = null;
  void refresh();
  void drain();
}

/* ── sending ────────────────────────────────────────────────────────────── */

let draining = false;
let again = false;
let backoff = 0;
let timer: ReturnType<typeof setTimeout> | undefined;

type Failure = Error & { status?: number };

/** Send whatever this browser still holds, in order, until the computer has
 *  it all or stops answering; then try again later, less often the longer it
 *  lasts. Safe to call at any time and as often as anything likes. */
export async function drain(): Promise<void> {
  if (draining) { again = true; return; }
  draining = true;
  clearTimeout(timer);
  let failure: unknown = null;
  let storageProblem: string | null = null;
  const problems: Record<string, string> = {};
  try {
    do {
      again = false;
      failure = null;
      storageProblem = null;
      for (const k of Object.keys(problems)) delete problems[k];
      // Each meeting on its own: one whose computer does not answer must not
      // hold up the others, the one being recorded least of all.
      for (const m of await locals()) {
        try {
          await push(m);
        } catch (e) {
          failure ??= e;
          problems[m.id] = (e as Error)?.message ?? String(e);
        }
      }
    } while (again);
  } catch (e) {
    failure = e;           // no storage to read
    storageProblem = (e as Error)?.message ?? String(e);
  }
  try {
    if (failure) {
      backoff = Math.min(BACKOFF_MAX_MS, backoff ? backoff * 2 : 2000);
      useMeetings.setState({
        waiting: true,
        problem: (failure as Error)?.message ?? String(failure),
        problems,
        storageProblem,
      });
      timer = setTimeout(() => void drain(), backoff);
    } else {
      backoff = 0;
      useMeetings.setState({ waiting: false, problem: null, problems: {}, storageProblem: null });
    }
  } finally {
    draining = false;
    void refresh();
  }
}

async function push(m: Local): Promise<void> {
  if (m.refused) return;
  if (!m.ended_at && m.id !== useMeetings.getState().rec?.id) {
    m = await change(m.id, orphaned(await recordedElsewhere(m.id))) ?? m;
  }
  // A computer no longer paired here: kept, in case it comes back.
  if (!useFleet.getState().hosts[m.host]) return;
  try {
    if (!m.opened) {
      const title = m.title;
      const view = await meetingRequest<MeetingView>(m.host, 'start', { id: m.id }, {
        title, started_at: m.started_at, ...(m.participants?.length ? { participants: m.participants } : {}),
      });
      // Renamed while that was on its way: the new name goes next time round.
      m = await change(m.id, (x) => {
        if (x.title === title) x.opened = true;
        if (typeof view?.received === 'number') x.sent = Math.min(x.cut, Math.max(0, view.received));
      }) ?? m;
    }
    while (m.sent < m.cut) {
      const seq = m.sent;
      // A piece this browser lost (storage cleared under it) goes as silence:
      // the computer writes pieces in order and would wait for it forever.
      const pcm = await getPiece(m.id, seq) ?? new ArrayBuffer(0);
      await meetingRequest(m.host, 'chunk', { id: m.id, seq }, pcm);
      await dropPiece(m.id, seq);
      m = await change(m.id, (x) => { x.sent = Math.max(x.sent, seq + 1); }) ?? m;
      void refresh();
    }
    if (m.ended_at && !m.open && m.sent >= m.cut) {
      await meetingRequest(m.host, 'end', { id: m.id, pieces: m.cut }, { ended_at: m.ended_at });
      await dropLocal(m.id);
    }
  } catch (e) {
    const status = (e as Failure).status ?? 0;
    // Gone from the computer: open it there again, and send on. A computer
    // that does not know the route at all (a Divan from before meetings)
    // answers the opening itself with 404, and will not learn it by retrying.
    if (status === 404 && m.opened) await change(m.id, (x) => { x.opened = false; });
    else if (status === 404) {
      await change(m.id, (x) => { x.refused = (e as Error).message; x.refused_status = 404; });
      return;
    }
    // 503: a computer that cannot write meetings down right now; kept here
    // until it updates, gains a transcriber, or is tried again.
    else if (status === 503 || (status >= 400 && status < 500 && ![401, 408, 429].includes(status))) {
      await change(m.id, (x) => { x.refused = (e as Error).message; x.refused_status = status; });
      return;
    }
    throw e;
  }
}

/** Clear 404 and 503 refusals so a daemon update or newly installed transcriber
 *  gets another try without manual site-data surgery. */
export async function clearRetryableRefusals(host?: string): Promise<boolean> {
  let cleared = false;
  try {
    for (const m of await locals()) {
      if (!m.refused || (host && m.host !== host)) continue;
      if (m.refused_status === undefined || m.refused_status === 404 || m.refused_status === 503) {
        await change(m.id, (x) => { delete x.refused; delete x.refused_status; });
        cleared = true;
      }
    }
  } catch { /* no storage */ }
  if (cleared) await refresh();
  return cleared;
}

/** Clear a kept meeting's refusal and send it again now. */
export async function retryLocalMeeting(id: string): Promise<void> {
  await change(id, (x) => { delete x.refused; delete x.refused_status; });
  await refresh();
  void drain();
}

/** Reassign a kept meeting whose computer is no longer paired here to `host`. */
export async function moveLocalMeeting(id: string, host: string): Promise<void> {
  const rec = useMeetings.getState().rec;
  if (rec?.id === id) useMeetings.setState({ rec: { ...rec, host } });
  const cur = await getLocal(id).catch(() => undefined);
  let firstKept = cur?.sent ?? 0;
  for (let seq = 0; seq < (cur?.sent ?? 0); seq++) {
    if ((await getPiece(id, seq).catch(() => undefined)) !== undefined) {
      firstKept = seq;
      break;
    }
  }
  await change(id, (x) => {
    x.host = host;
    x.opened = false;
    x.sent = firstKept;
    delete x.refused;
    delete x.refused_status;
  });
  await refresh();
  void drain();
}

/** Once per panel: send what an earlier visit left behind, and again whenever
 *  the line comes back or the panel is looked at. */
let booted = false;
export function bootMeetings(): void {
  if (booted || typeof indexedDB === 'undefined') return;
  booted = true;
  const seenHosts = new Map<string, string>();
  useFleet.subscribe((state) => {
    for (const [key, slot] of Object.entries(state.hosts)) {
      const sig = `${slot.status}:${(slot.info as any)?.version ?? ''}:${slot.info?.transcription ?? ''}`;
      const prev = seenHosts.get(key);
      seenHosts.set(key, sig);
      if (prev !== undefined && prev !== sig && slot.status === 'online') {
        void clearRetryableRefusals(key).then(() => drain());
      }
    }
  });
  window.addEventListener('online', () => void drain());
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    // The screen lock is let go of while the page is hidden.
    if (useMeetings.getState().rec && (!wake || wake.released)) void holdScreen();
    void drain();
  });
  void clearRetryableRefusals().then(() => drain());
  // A meeting cut off moments ago is not an orphan yet; it will be by then.
  setTimeout(() => void drain(), ORPHAN_MS + 1000);
}

/* ── the computer's side ────────────────────────────────────────────────── */

/** A computer from before participants, decisions and sharing leaves them out. */
function filled<T extends MeetingView>(m: T): T {
  return { ...m, decisions: m.decisions ?? null, participants: m.participants ?? [],
    shared_with: m.shared_with ?? [], shared_by: m.shared_by ?? null };
}

export const listMeetings = (host: string) =>
  meetingRequest<{ meetings: MeetingView[] }>(host, 'list', {}).then((r) => r.meetings.map(filled));
export const getMeeting = (host: string, id: string) => meetingRequest<MeetingFull>(host, 'get', { id }).then(filled);
export const nameSpeaker = (host: string, id: string, speaker: number, name: string) =>
  meetingRequest<MeetingView>(host, 'speaker', { id }, { speaker, name }).then(filled);
/** Try again what failed at the end: the summary, or posting it. */
export const retryMeeting = (host: string, id: string) => meetingRequest<MeetingView>(host, 'end', { id }, {}).then(filled);
/** The people of the Divan, from the company board: `you` is this computer's owner. */
export const meetingPeople = (host: string) => meetingRequest<{ you: string; people: Person[] }>(host, 'people', {});
/** Send a written-up meeting's summary and decisions to these people's Divans. */
export const shareMeeting = (host: string, id: string, people: string[]) =>
  meetingRequest<MeetingView>(host, 'share', { id }, { people }).then(filled);

/** The summary or the decisions as a PDF, saved by the browser as `name`. */
export async function saveMeetingPdf(host: string, id: string, kind: 'summary' | 'decisions', name: string): Promise<void> {
  const blob = await meetingFile(host, 'pdf', { id, kind });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${name.replace(/[\\/:*?"<>|]+/g, ' ').trim()}.pdf`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export async function renameMeeting(host: string, id: string, title: string): Promise<void> {
  const rec = useMeetings.getState().rec;
  if (rec?.id === id) useMeetings.setState({ rec: { ...rec, title } });
  const kept = await change(id, (x) => { x.title = title; x.opened = false; }).catch(() => undefined);
  if (kept) {
    void refresh();
    void drain();
    return;
  }
  await meetingRequest(host, 'start', { id }, { title });
}

/** "Ayse", or "Speaker 2" where no name is known. */
export function speakerName(speakers: Record<string, Speaker>, n: number): string {
  return speakers[String(n)]?.name || t('meetingSpeaker', { n: n + 1 });
}

/** Notes call the voices S1, S2 (meeting.py), sometimes "S1 (Ayse)"; shown
 *  here by the names they have now. */
export function withNames(text: string, speakers: Record<string, Speaker>): string {
  return text.replace(/\bS([1-9]\d*)(?: \([^)]*\))?/g, (m, d) => {
    const n = Number(d) - 1;
    return Object.prototype.hasOwnProperty.call(speakers, String(n)) ? speakerName(speakers, n) : m;
  });
}
