import { delivery, saveDelivery, newDeliveryId } from './delivery';
import { t } from './i18n';
import { useLogs } from './timeline';
import { directoryKey, hostKey, useFleet } from './fleet';
import { httpBase, talkUrl } from './ws';
import { noteRefusal, refusedFor, refusalText } from './refusal';
import type {
  BoardAnswer, BoardChange, BoardDraft, BoardEvent, BoardItem, BoardItemDetail, Chat, DaemonStatus, DivanCard, DivanColumn, DivanCardGet, DivanExecutor, DivanOpenItem, HostConfig,
  PoolView,
  Provider, RunPage,
} from './protocol';

function slot(key: string) {
  const s = useFleet.getState().hosts[key];
  if (!s) throw new Error(t('errNoSuchComputer'));
  return s;
}

function call<T = any>(key: string, type: string, data: Record<string, any> = {}, timeoutMs?: number): Promise<T> {
  return useFleet.getState().call<T>(key, type, data, timeoutMs);
}

const sending = new Map<string, Promise<{ accepted: boolean; queued: boolean; client_id?: string }>>();
export const send = async (key: string, chatId: string, text: string, attachments: any[] = [],
                           clientId: string = newDeliveryId()) => {
  const prior = delivery(clientId)?.ack;
  if (prior?.accepted) return prior;
  const pending = sending.get(clientId);
  if (pending) return pending;
  const work = call<{ accepted: boolean; queued: boolean; client_id?: string }>(key, 'chat.send', {
    chat_id: chatId, text, client_id: clientId, ...(attachments.length ? { attachments } : {}),
  }).then((ack) => {
    if (ack?.accepted !== true || (ack.client_id && ack.client_id !== clientId)) {
      throw new Error(t('sendUnconfirmed'));
    }
    saveDelivery(clientId, { ack });
    return ack;
  });
  sending.set(clientId, work);
  try { return await work; }
  catch (error: any) {
    if (error?.code === 'delivery_failed') saveDelivery(clientId, { failed: true });
    throw error;
  } finally { sending.delete(clientId); }
};

/** Set the folder new chats open in on that computer — for the phone as well,
 *  which reads the same answer. Null goes back to the computer's first root.
 *  Every client hears it as `host.status`, this one included. */
export const setDefaultCwd = (key: string, cwd: string | null) =>
  call<{ cwd: string; chosen: boolean }>(key, 'host.default_cwd', { cwd });

/** What the agent on a ticket has printed, a page at a time.
 *
 *  The run's stream-json is hundreds of kilobytes by the time a worker is
 *  done, so the daemon hands out the end of it and then whatever has been
 *  appended since, keeping the place in a cursor. The phone asks the same
 *  question of the same handler (`app/src/store.ts`, `readRun`). */
export const readRun = (key: string, id: number, cursor: string | null) =>
  call<RunPage>(key, 'ustabasi.run', { id, ...(cursor ? { cursor } : {}) });

/** An answer to a ticket in one computer's queue. The queue re-opens a stopped
 *  ticket the moment a note lands, which is why this is the whole of answering a
 *  question a worker asked: nothing else has to be moved or restarted. */
/** What a ticket came back with: `daemon/divan/ustabasi.py:report`. */
export interface TicketReport {
  id: number; title: string; status: string;
  summary: string; verdict: string; verdict_summary: string;
  files: { path: string; name: string; size: number; cut: boolean; text: string }[];
}
export const ticketReport = (key: string, id: number) =>
  call<TicketReport>(key, 'ustabasi.report', { id });

/** One thing the queue sent: `daemon/divan/ustabasi.py:notifications`. */
export interface QueueNotice {
  id: number; ticket: number | null; ts: number; kind: string;
  headline: string; body: string; title: string; status: string; project: string | null;
  /** The chat this notification was put in, where it is read and answered;
   *  null for one that opens no chat, and absent from an older daemon. */
  chat?: string | null;
}
export const queueNotices = (key: string, after = 0) =>
  call<{ available: boolean; items: QueueNotice[]; last: number }>(key, 'ustabasi.notifications', { after });

export const ticketNote = (key: string, id: number, text: string) =>
  call<{ message?: string }>(key, 'ustabasi.note', { id, text });

/** Stop a ticket, wherever it had got to. A running one is killed with its
 *  process group; the queue's own CLI owns what that means. */
export const cancelTicket = (key: string, id: number) =>
  call<{ message?: string }>(key, 'ustabasi.cancel', { id });

/** …and put a stopped or finished one back in the queue. */
export const restartTicket = (key: string, id: number) =>
  call<{ message?: string }>(key, 'ustabasi.restart', { id });

/** Which one the supervisor takes next. */
export const prioritiseTicket = (key: string, id: number, priority = 1) =>
  call<{ message?: string }>(key, 'ustabasi.priority', { id, priority });

/** Rewrite what a ticket asks for. Refused by the queue while a worker holds
 *  the card — a brief that changed under somebody is a brief nobody agreed
 *  to. */
export const editTicket = (key: string, id: number, card: {
  title?: string; goal?: string; done_criteria?: string[]; verify_cmd?: string;
}) => call<{ message?: string }>(key, 'ustabasi.edit', { id, ...card });

/** Take a ticket off the queue for good. A branch with work nobody merged is
 *  kept unless `force`, and the queue says which it did. */
export const deleteTicket = (key: string, id: number, force = false) =>
  call<{ message?: string }>(key, 'ustabasi.delete', { id, force });

/** Move a card into a column of the board: at the bottom of it, or at
 *  `position` — an index in that column once the card has left it, which is
 *  how Queued is put in order of priority.
 *
 *  The move has happened by the time this answers, whatever `error` says: a
 *  card landing in In Progress with a coding agent on it is also what files it
 *  with that computer's queue, and a queue that is not installed or that
 *  refuses leaves the card where it was put and says why. The board never
 *  springs back under a cursor, so a screen reports the line and keeps the
 *  card. */
export const moveCard = (key: string, cardId: string, column: string, position?: number) =>
  call<{ card: DivanCard; error: string | null }>(key, 'divan.card.move',
    { card_id: cardId, column, ...(position != null ? { position } : {}) });

/** One card with **both faces**, and the live half where a ticket was filed for
 *  it. The board's cards carry the human face only — this is the one request
 *  that has the brief as well, which is what keeps agent text off a card
 *  everywhere else. */
export const cardGet = (key: string, cardId: string) =>
  call<DivanCardGet>(key, 'divan.card.get', { card_id: cardId });

/** A card written down in one go: a title, the sentences under it, and the
 *  column it lands in. Everything else is the daemon's default — `ice_box`,
 *  `engineering`, this computer, the product's first repository — because a card
 *  written mid-thought is a line and not a form. The executor and the brief are
 *  filled in later or never. */
export const createCard = (key: string, data: {
  project_id: string; title: string; summary?: string; branch?: string; column?: string;
}) => call<DivanCard>(key, 'divan.card.create', data);

/** A card's faces, rewritten. Only what is sent is touched, and nothing the
 *  mirror owns can be written from here — the column has `moveCard`, the
 *  executor has `setExecutor`, and a field writable from two places is how a
 *  status update ends up dragging a card. */
export const updateCard = (key: string, cardId: string, fields: {
  title?: string; summary?: string; repo?: string; machine?: string;
  agent?: Record<string, any>;
}) => call<DivanCard>(key, 'divan.card.update', { card_id: cardId, ...fields });

/** Who does this one, or nobody. Clearing is a value rather than an omission:
 *  a card whose agent was the wrong guess goes back to having none, not to
 *  having a person on it. */
export const setExecutor = (
  key: string, cardId: string, executor: DivanExecutor | null, machine?: string | null,
) => call<DivanCard>(key, 'divan.card.executor',
  { card_id: cardId, executor, ...(machine ? { machine } : {}) });

/** The company board, or `{same: true}` when nothing on it has changed since
 *  `since`, the `rev` of the last answer. */
export const boardSnapshot = (key: string, since: number | null) =>
  call<BoardAnswer>(key, 'board.snapshot', since == null ? {} : { since });

/** An item for a person or for the agent. The daemon puts anybody's but the
 *  admin's in the Backlog, whatever column is asked for. */
export const createBoardItem = (key: string, draft: BoardDraft) =>
  call<{ item: BoardItem }>(key, 'board.item.create', { ...draft });

/** Only what is sent is touched. */
export const updateBoardItem = (key: string, itemId: string, fields: BoardChange) =>
  call<{ item: BoardItem }>(key, 'board.item.update', { item_id: itemId, ...fields });

/** One item, opened: its description, its agent's face, what is asked of whom
 *  and what happened to it. */
export const boardItem = (key: string, itemId: string) =>
  call<BoardItemDetail>(key, 'board.item.get', { item_id: itemId });

/** A comment under an item: anybody who can read it may say something. */
export const commentBoardItem = (key: string, itemId: string, text: string) =>
  call<{ event: BoardEvent }>(key, 'board.comment', { item_id: itemId, text });

/** The admin's answer to an agent that is asking. */
export const answerBoardItem = (key: string, itemId: string, text: string) =>
  call<{ item: BoardItem; event: BoardEvent }>(key, 'board.answer', { item_id: itemId, text });

/** The admin's decision on a production request. The computer gives the tool
 *  that makes it two minutes, so the answer is waited for a little longer.
 *  `digest` is the request's as it was shown (`BoardRequest.digest`): an
 *  approval of a request changed since is refused. */
export const decideBoardRequest = (key: string, itemId: string, decision: 'approve' | 'reject', note: string,
                                   digest = '') =>
  call<{ item: BoardItem }>(key, 'board.request.decide',
    { item_id: itemId, decision, ...(note ? { note } : {}), ...(digest ? { digest } : {}) }, 130_000);

/** A planning write to the company board: the backlog's drag, the sprints and
 *  the meetings (docs/PROTOCOL.md, *The company board*). */
export const askBoard = <V = any>(key: string, type: string, data: Record<string, unknown>) => call<V>(key, type, data);

/** Move an item on the company board. `position` as on `moveCard`. `error` is
 *  why the queue was not asked to start it: the move stands all the same. */
export const moveBoardItem = (key: string, itemId: string, column: DivanColumn, position?: number) =>
  call<{ item: BoardItem; error: string | null }>(key, 'board.item.move',
    { item_id: itemId, column, ...(position != null ? { position } : {}) });

/** Who may know a product is on the company board: everybody, or admins only
 *  (`divan.project.update`). Only the admin's computer takes it. */
export const setAdminsOnly = (key: string, projectId: string, adminsOnly: boolean) =>
  call(key, 'divan.project.update', { project_id: projectId, admins_only: adminsOnly });

/** What a product is still waiting on. Every one of these answers with the
 *  whole list in the board's own order, so nothing here has to work out what a
 *  change did to it — the caller replaces what it holds. */
export const openItems = (key: string, projectId: string, d: Record<string, any> = {}) =>
  call<{ project_id: string; open_items: DivanOpenItem[] }>(
    key, 'divan.project.open', { project_id: projectId, ...d });

export const addOpenItem = (key: string, projectId: string, add: {
  title: string; body?: string; state?: string; owner?: string; area?: string;
}) => openItems(key, projectId, { add });

export const setOpenItem = (
  key: string, projectId: string, itemId: string, set: Record<string, any>,
) => openItems(key, projectId, { item_id: itemId, set });

/** `who` is passed rather than guessed: a line from you is a decision and a
 *  line from the assistant is a finding, and the card says which it is. */
export const commentOpenItem = (
  key: string, projectId: string, itemId: string, comment: string, who = 'you',
) => openItems(key, projectId, { item_id: itemId, comment, who });

export const removeOpenItem = (key: string, projectId: string, itemId: string) =>
  openItems(key, projectId, { item_id: itemId, remove: true });

/** Somebody is looking at the chat: its light goes out on every screen. */
export const markSeen = (key: string, chatId: string) =>
  call(key, 'chat.seen', { chat_id: chatId });

export const interrupt = (key: string, chatId: string) =>
  call(key, 'chat.interrupt', { chat_id: chatId });

export const respond = (
  key: string, chatId: string, requestId: string,
  decision: 'allow' | 'allow_session' | 'deny',
  response?: Record<string, unknown>,
) => call(key, 'approval.respond', { chat_id: chatId, request_id: requestId, decision,
  ...(response !== undefined ? { response } : {}) });

export const createChat = (key: string, data: {
  provider: Provider; model?: string; effort?: string | null; perm_mode?: string;
  cwd?: string; group_id?: string | null; project_id?: string; title?: string;
  max_turns?: number | null; max_budget_usd?: number | null;
  account_id?: string | null; agent_id?: string | null;
}) => call<Chat>(key, 'chat.create', data);

export const updateChat = (key: string, chatId: string, patch: Record<string, any>) =>
  call<Chat>(key, 'chat.update', { chat_id: chatId, ...patch });

export const deleteChat = async (key: string, chatId: string) => {
  const result = await call(key, 'chat.delete', { chat_id: chatId });
  useLogs.getState().forget(key, chatId);
  return result;
};

/** Install (or reinstall) a tool's CLI on that computer. The daemon streams
 *  what the installer prints as `tool.install.output` events while it runs, and
 *  answers with the version it ended on — `already: true` where the CLI was
 *  there all along and nobody asked for it again. */
export const installTool = (key: string, provider: Provider, force = false) =>
  call<{ provider: string; version: string | null; already?: boolean; ok?: boolean }>(
    key, 'tool.install', { provider, ...(force ? { force: true } : {}) }, 16 * 60_000);

/** The account pool: what it is set to, and where every sign-in stands under
 *  it. The pool is what moves a chat onto another sign-in when the one it is on
 *  runs out, so this is the one place where "what happens at the limit" is a
 *  setting rather than a surprise. */
export const poolGet = (key: string, provider?: Provider) =>
  call<PoolView>(key, 'pool.get', provider ? { provider } : {});

export const poolSet = (key: string, patch: Record<string, any>) =>
  call<PoolView>(key, 'pool.set', patch);

/** What a restart would cost right now, asked before anybody presses it rather
 *  than reported after. */
export const daemonStatus = (key: string) => call<DaemonStatus>(key, 'daemon.status', {});

/** Unpair this browser from that computer — the token this panel holds stops
 *  working, and nothing else's does. */
export const revokeSelf = (key: string) => call<{ ok: boolean }>(key, 'device.revoke_self', {});

export const createGroup = (key: string, name: string) => call(key, 'group.create', { name });
export const renameGroup = (key: string, group_id: string, name: string) =>
  call(key, 'group.rename', { group_id, name });
export const deleteGroup = (key: string, group_id: string) =>
  call(key, 'group.delete', { group_id });

export const listAgents = (key: string, account_id?: string | null, cwd?: string, provider: Provider = 'claude') =>
  call(key, 'agent.list', { provider, ...(account_id ? { account_id } : {}), ...(cwd ? { cwd } : {}) });

export const toolStatus = (key: string) => call(key, 'tool.status', {});

function base(cfg: HostConfig): string {
  return httpBase(cfg.host, cfg.port, cfg.via);
}

/** Refuse locally what the computer has already refused: a token it said no to
 *  is not sent again from this tab (lib/refusal.ts). */
function stillWelcome(cfg: HostConfig): void {
  const r = refusedFor(cfg.token);
  if (r) throw new Error(refusalText(r).long);
}

function httpOriginUrl(raw: unknown): URL | null {
  if (typeof raw !== 'string' || !raw.trim()) return null;
  try {
    const u = new URL(raw.trim());
    return u.protocol === 'http:' || u.protocol === 'https:' ? u : null;
  } catch { return null; }
}

function bareHost(h: string): string {
  return h.trim().replace(/^\[|\]$/g, '').toLowerCase();
}

function sharedDomain(a: string, b: string): boolean {
  const ha = bareHost(a), hb = bareHost(b);
  if (!ha || !hb || ha.includes(':') || hb.includes(':')
      || /^\d+(?:\.\d+)*$/.test(ha) || /^\d+(?:\.\d+)*$/.test(hb)) return false;
  const la = ha.split('.'), lb = hb.split('.');
  let common = 0;
  for (let i = 1; i <= la.length && i <= lb.length; i++) {
    if (la[la.length - i] !== lb[lb.length - i]) break;
    common++;
  }
  return common >= 2;
}

function validPlaneBase(raw: unknown, host: string): string {
  const u = httpOriginUrl(raw);
  if (!u) return '';
  const target = bareHost(u.hostname), asked = bareHost(host);
  if (target !== asked && !sharedDomain(asked, target)) return '';
  return String(raw).trim().replace(/\/+$/, '');
}

/** The board (Plane) for one computer: where its gateway answers for this
 *  page, and the ticket the frame carries there to be let in. `base` empty is
 *  a computer with no way to show it here; `upstream` is Plane's own address,
 *  which the snapshot's links use. */
export async function planePass(key: string): Promise<{ base: string; upstream: string; ticket?: string; ticket_param?: string; forward?: boolean }> {
  const { cfg } = slot(key);
  stillWelcome(cfg);
  const r = await fetch(`${base(cfg)}/plane/pass`, {
    headers: { Authorization: `Bearer ${cfg.token}` }, credentials: 'include',
  });
  if (!r.ok) throw new Error(cfg.via && r.status === 404
    ? t('planeGatewayUnavailable') : t('actionsTheBoardDidNot', { status: r.status }));
  const gate = await r.json();
  const checkedBase = validPlaneBase(gate?.base, cfg.host);
  const checkedUpstream = httpOriginUrl(gate?.upstream) ? String(gate.upstream).trim().replace(/\/+$/, '') : '';
  const clean = { ...gate, base: checkedBase, upstream: checkedUpstream };
  // Older direct passes work locally, but do not prove a gateway can forward
  // a peer's board. Never embed a private peer address on that assumption.
  return cfg.via && clean.forward !== true ? { ...clean, forward: false } : clean;
}

/** Uploads go over plain HTTP, not the socket: the daemon shrinks images and
 *  transcribes audio on the way in, and hands back the path to attach. */
export async function upload(key: string, chatId: string, file: File): Promise<any> {
  const { cfg } = slot(key);
  stillWelcome(cfg);
  const body = new FormData();
  body.append('file', file);
  body.append('chat_id', chatId);
  const r = await fetch(`${base(cfg)}/upload`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${cfg.token}` },
    body,
  });
  if (!r.ok) {
    if (r.status === 413) throw new Error(t('errFileTooLarge100'));
    if (r.status === 415) throw new Error(t('errFileTypeUnsupported'));
    if (r.status === 401) throw new Error(refusalText(await noteRefusal(cfg.token, r)).long);
    throw new Error(t('errUploadFailedStatus', { status: r.status }));
  }
  return r.json();
}

/** Dictation: one phrase of speech up, its words back.
 *
 *  Not an upload: nothing is kept and nothing is attached. What goes up is the
 *  audio whisper wants — 16 kHz mono signed 16-bit PCM, made in the panel
 *  (`lib/dictate.ts`) — and what comes back is the words. The vocabulary and
 *  the language ride in the query rather than in the body, because the body is
 *  the audio, and not in headers of their own, because a chat on another
 *  paired computer is another origin and the daemon's CORS answer names only
 *  the two headers below.
 */
export async function dictate(key: string, pcm: Int16Array, prompt: string, lang: string,
                              context = '', peek = false): Promise<string> {
  const { cfg } = slot(key);
  stillWelcome(cfg);
  // `peek`: a look at the phrase still being spoken, written fast and skipped
  // when the computer is busy (`transcribe.dictate`).
  const q = new URLSearchParams({ lang, ...(prompt ? { prompt } : {}), ...(context ? { context } : {}),
    ...(peek ? { peek: '1' } : {}) });
  // Admission retries must send the original phrase, even if the microphone
  // reuses its buffer or the composer advances while this request waits.
  const url = `${base(cfg)}/dictate?${q}`;
  const request = {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${cfg.token}`,
      'Content-Type': 'application/octet-stream',
    },
    body: pcm.buffer.slice(pcm.byteOffset, pcm.byteOffset + pcm.byteLength) as ArrayBuffer,
  };
  for (let attempt = 0; ; attempt++) {
    stillWelcome(cfg);
    const r = await fetch(url, request);
    if (r.status === 429 && !peek && attempt < 2) {
      const seconds = Number(r.headers.get('Retry-After') || '1');
      const delay = Number.isFinite(seconds) && seconds > 0 ? Math.min(seconds, 5) : 1;
      await new Promise((resolve) => setTimeout(resolve, delay * 1000));
      continue;
    }
    if (!r.ok) {
      if (r.status === 429) throw new Error(t('dictationBusy'));
      if (r.status === 504) throw new Error(t('dictationExpired'));
      if (r.status === 503) throw new Error(t('errNoTranscriber'));
      if (r.status === 413) throw new Error(t('errAudioTooLong'));
      if (r.status === 401) throw new Error(refusalText(await noteRefusal(cfg.token, r)).long);
      throw new Error(t('errDictationFailedStatus', { status: r.status }));
    }
    return String((await r.json()).text ?? '');
  }
}

/** One request to a computer's meetings (daemon meeting.py, `lib/meeting.ts`).
 *  The answer's JSON, or an Error carrying the HTTP status (0: no answer at
 *  all), which is how the uploader tells "try again" from "never". */
export async function meetingRequest<T = any>(key: string, path: string, query: Record<string, string | number>,
                                              body?: ArrayBuffer | object): Promise<T> {
  return (await meetingFetch(key, path, query, body)).json();
}

/** A file a meeting route answers with (its PDFs). */
export async function meetingFile(key: string, path: string, query: Record<string, string | number>): Promise<Blob> {
  return (await meetingFetch(key, path, query)).blob();
}

async function meetingFetch(key: string, path: string, query: Record<string, string | number>,
                            body?: ArrayBuffer | object): Promise<Response> {
  const { cfg } = slot(key);
  stillWelcome(cfg);
  const q = new URLSearchParams(Object.entries(query).map(([k, v]) => [k, String(v)]));
  const binary = body instanceof ArrayBuffer;
  // A connection that went half-dead holds a request open for minutes, and
  // the uploader behind it: given up on, it is simply sent again.
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), binary ? 120_000 : 20_000);
  let r: Response;
  try {
    r = await fetch(`${base(cfg)}/meeting/${path}?${q}`, {
      signal: abort.signal,
      method: body === undefined ? 'GET' : 'POST',
      headers: {
        Authorization: `Bearer ${cfg.token}`,
        ...(body === undefined ? {} : { 'Content-Type': binary ? 'application/octet-stream' : 'application/json' }),
      },
      ...(body === undefined ? {} : { body: binary ? body : JSON.stringify(body) }),
    });
  } catch (e) {
    throw Object.assign(new Error(t('meetingNoAnswer')), { status: 0 });
  } finally {
    clearTimeout(timer);
  }
  if (!r.ok) {
    if (r.status === 401) throw Object.assign(new Error(refusalText(await noteRefusal(cfg.token, r)).long), { status: 401 });
    if (r.status === 503) throw Object.assign(new Error(t('errNoTranscriber')), { status: 503 });
    throw Object.assign(new Error(t('meetingRefused', { status: r.status })), { status: r.status });
  }
  return r;
}

/** Where a computer is dictated to live (`lib/talk.ts`): the voice call's
 *  socket, on the computer itself or through the gateway it is reached by. */
export function dictateTalk(key: string): string {
  const { cfg } = slot(key);
  stillWelcome(cfg);
  return talkUrl(cfg.host, cfg.port, cfg.token, cfg.via);
}

/** Load the model while the microphone is still opening. Fire and forget: a
 *  computer that will not warm up will say so when the audio arrives. */
export function warmDictation(key: string): void {
  let cfg: HostConfig;
  try { cfg = slot(key).cfg; } catch { return; }
  if (refusedFor(cfg.token)) return;
  void fetch(`${base(cfg)}/dictate/warm`, {
    method: 'POST', headers: { Authorization: `Bearer ${cfg.token}` },
  }).catch(() => { /* it is a courtesy, not a step */ });
}

/** An uploaded file read back for a bubble. The token is a query parameter
 *  because an <img> tag cannot carry a header. `download` asks the daemon for
 *  a Content-Disposition — the <a download> attribute is ignored when the file
 *  comes from another computer, and every computer but this one is another. */
export function fileUrl(key: string, path: string, download = false): string {
  const { cfg } = slot(key);
  // An empty source draws nothing and asks nothing, which is right for a
  // computer that has refused this token.
  if (refusedFor(cfg.token)) return '';
  const q = new URLSearchParams({ path, token: cfg.token });
  if (download) q.set('download', '1');
  return `${base(cfg)}/files?${q}`;
}

const art = new Map<string, Promise<string>>();

/** One picture of an agent's look, as a local address an <img> can draw. An
 *  <img> cannot carry a header and this route takes no token in the address
 *  (PROTOCOL.md, HTTP: agent art), so the picture is fetched here with one and
 *  kept by the version the list came with: a changed pack is a new version,
 *  and so a new fetch. */
export function agentArt(key: string, name: string, version: string): Promise<string> {
  const id = `${key}\n${version}\n${name}`;
  let got = art.get(id);
  if (!got) {
    got = (async () => {
      const { cfg } = slot(key);
      stillWelcome(cfg);
      const r = await fetch(`${base(cfg)}/agent-art?${new URLSearchParams({ name, v: version })}`, {
        headers: { Authorization: `Bearer ${cfg.token}` },
      });
      if (r.status === 401) await noteRefusal(cfg.token, r);
      if (!r.ok) throw new Error(`No picture (${r.status})`);
      return URL.createObjectURL(await r.blob());
    })();
    // A failure is not kept: the next draw asks again.
    got.catch(() => art.delete(id));
    art.set(id, got);
  }
  return got;
}

/** The office page a computer serves (daemon office.py), or '' once it has
 *  refused this token. The token rides in the query, as on /screen.jpg. */
export function officeUrl(key: string): string {
  const { cfg } = slot(key);
  if (refusedFor(cfg.token)) return '';
  // `v` names this build of the page, so a browser that kept an older one
  // asks again instead of showing it.
  return `${base(cfg)}/office/?v=1795562000&token=${encodeURIComponent(cfg.token)}`;
}

/** One frame of a computer's screen, or '' once it has refused this token.
 *  The token rides in the query for the reason `fileUrl`'s does. */
export function screenUrl(cfg: HostConfig, w: number, display: string, tick: number): string {
  if (refusedFor(cfg.token)) return '';
  return `${base(cfg)}/screen.jpg?token=${encodeURIComponent(cfg.token)}&w=${w}&q=72`
    + `&display=${encodeURIComponent(display)}&t=${tick}`;
}

/** The scheme `divan pair` prints its link under. */
export const SCHEME = 'divan';

// ── LEGACY NAME BLOCK: begin ─────────────────────────────────────────────────
// The scheme from before the product was called Divan. It is accepted on
// input only, so an old QR code or a link copied out of an old build still
// pairs; nothing writes it. This is the one place the panel spells the old name.
export const LEGACY_SCHEME = 'remoteaichat';
// ── LEGACY NAME BLOCK: end ───────────────────────────────────────────────────

const PAIR_LINK = new RegExp(`^(?:${SCHEME}|${LEGACY_SCHEME})://`);

/** Pair this panel with another computer from a link the `pair` command printed
 *  — the same `divan://pair?…` the phone scans. */
export function parsePairing(input: string): HostConfig | null {
  const text = input.trim();
  if (!text) return null;
  try {
    const j = JSON.parse(text);
    if (j && j.host && j.port && j.token) {
      return { host: String(j.host), port: Number(j.port), token: String(j.token),
               name: String(j.name ?? j.host), device_id: j.device_id };
    }
  } catch { /* not the QR payload; try the link form */ }
  try {
    const u = new URL(text.replace(PAIR_LINK, 'https://divan/'));
    const q = u.searchParams;
    const token = q.get('token');
    const host = q.get('host');
    if (!token || !host) return null;
    return {
      host, port: Number(q.get('port') || 8790), token,
      name: q.get('name') || host, device_id: q.get('device_id') || undefined,
    };
  } catch { return null; }
}

/** Pair a computer from the link its `divan pair` printed.
 *
 *  Where a computer here keeps a shared machine directory, the link goes
 *  there: that computer proves it, keeps the credential, and every browser
 *  that opens this panel sees the new row — this one included, through the
 *  gateway. Only with no such computer (or a link for that very computer, or
 *  a daemon from before directories) does this browser pair on its own. */
export async function pairComputer(link: string): Promise<string> {
  const cfg = parsePairing(link);
  if (!cfg) throw new Error(t('errNotPairingLink'));
  const fleet = useFleet.getState();
  const home = directoryKey(fleet);
  if (home && fleet.hosts[home]?.status === 'online') {
    try {
      return await fleet.registerPeer(link.trim());
    } catch (e: any) {
      const local = e?.code === 'peer_is_self' || /unknown type: fleet\.add/.test(String(e?.message));
      if (!local) throw e;
    }
  }
  fleet.addHost(cfg);
  return hostKey(cfg);
}

export { hostKey };
