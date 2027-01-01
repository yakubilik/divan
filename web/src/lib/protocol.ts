// Mirrors docs/PROTOCOL.md

import type { Ticket } from './ustabasi';
import type { TicketUsage } from './usage';

export type Provider = 'claude' | 'codex' | 'gemini';
/** Every tool, in the order the panel lists them. One list, so a tool added
 *  to the union is not left out of the menus that walk it. */
export const PROVIDERS: Provider[] = ['claude', 'codex', 'gemini'];
/** A tool's name as a person reads it. */
export const TOOL_NAMES: Record<Provider, string> = { claude: 'Claude', codex: 'Codex', gemini: 'Gemini' };
export type ChatStatus = 'idle' | 'running' | 'awaiting_approval';

/** The glyph and colour a chat that runs as an agent wears instead of its
 *  tool's icon; chat.list carries one per agent id as `agent_marks`. */
export type AgentMark = { glyph: string; color: string; label: string; image?: string };

/** The picture of the product a chat is filed under, worn instead of its
 *  tool's icon; chat.list carries one per project id as `project_marks`. */
export type ProjectMark = { image: string; label: string };

export interface Chat {
  agent_id?: string | null;
  id: string;
  group_id: string | null;
  /** Whose chat this is, on a computer more than one person uses. Empty on a
   *  chat from before there were people: that one is the first person's. */
  owner?: string | null;
  title: string;
  provider: Provider;
  model: string;
  effort: string | null;
  perm_mode: string;
  cwd: string;
  provider_session_id: string | null;
  account_id: string | null;
  status: ChatStatus;
  last_preview: string;
  max_turns: number | null;
  max_budget_usd: number | null;
  total_cost_usd: number;
  pinned: number;
  archived: number;
  /** A job's own chat, archived on purpose so it runs out of sight. */
  background?: number;
  created_at: number;
  updated_at: number;
  session_ids?: string;
  /** The product this chat is work on, as that computer filed it from what
   *  its agent first touched — its id on the board, and the name a list draws.
   *  Filed once and never moved by the computer after; `chat.update` with a
   *  `project_id` sets it by hand. Absent from a daemon older than the filing;
   *  `null` when nothing claims the chat. */
  project_id?: string | null;
  project?: string | null;
  /** 1 once a person has put the chat under a product (or Unfiled) by hand. */
  project_set?: number;
  /** What filed it: `'work'`, its agent's tool calls; `'folder'`, only the
   *  folder it was opened in, which no list counts as its product. */
  project_by?: 'work' | 'folder' | null;
  /** What the chat is working on, in a line, and what has been done in it, a
   *  line each — written by the computer as the chat goes. Absent from a
   *  daemon older than the product's Today. */
  task?: string | null;
  done?: string | null;
  /** When each line of `done` first appeared, in seconds. */
  done_times?: number[] | null;
  /** When a turn last ended here, and whether it ended in an error; when
   *  somebody last looked (`chat.seen`, from any screen); and what the chat
   *  left running in the background after its turn ended. Absent from a
   *  daemon older than the list's lights — see `light.ts`. */
  done_at?: number | null;
  done_failed?: number;
  seen_at?: number | null;
  bg?: BgTask[];
}

/** Something a chat is running in the background on its computer: a helper
 *  agent (`local_agent`), a shell (`local_bash`), a workflow. */
export interface BgTask {
  id: string;
  kind: string;
  label: string;
  since: number;
}

export interface Group { id: string; name: string; sort: number; created_at: number }

export interface HostInfo {
  name: string; os: string; os_version: string; daemon_version: string;
  uptime_s: number; active_sessions: number; connected_devices: number;
  /** Every chat in the database, archived or not, and their summed cost. */
  total_chats?: number; total_cost_usd?: number;
  /** A computer from before a tool existed does not name it at all. */
  versions: { claude: string | null; codex: string | null; gemini?: string | null };
  roots: string[];
  /** The folder a new chat opens in when nothing more specific was chosen —
   *  the computer's one answer, the same the phone reads (`newChatCwd`).
   *  Missing on a computer from before it had one. */
  default_cwd?: string;
  /** Whether somebody set that folder in settings; false is the first root. */
  default_cwd_chosen?: boolean;
  /** How long a chat may be quiet before it is archived, in hours (0: never). */
  auto_archive_h?: number;
  /** What the person is called (config.toml `owner_name`), for the empty
   *  chat's greeting. Empty or missing, it greets without a name. */
  owner_name?: string;
  /** Where this computer answers `board.*` from: its own board (`home`), or the
   *  company's on the admin's daemon of a shared Mac (`relay`). Missing on a
   *  daemon from before it said, where nothing forwards. */
  board?: 'home' | 'relay';
  /** The language a client opens in when its person picked none
   *  (config.toml `default_lang`); null, it follows the device. */
  default_lang?: 'en' | 'tr' | null;
  transcription?: boolean;
  /** True when the computer takes `/talk` (docs/TALK.md): the panel dictates
   *  to it over that. Missing on a daemon from before it, false where it is
   *  switched off (`talk = false`). */
  talk?: boolean;
  /** Whether this computer answers `term.*` (`terminal` in its config.toml).
   *  Missing on a daemon from before the switch, which always did. */
  terminal?: boolean;
  /** The commit this computer is actually running. `daemon_version` is a
   *  constant nobody remembers to raise and cannot tell two computers apart;
   *  this can. */
  revision?: Revision | null;
  /** …and this is the same fact said as a version. */
  release?: Release | null;
  /** When this daemon came up, and how many times it ever has. A restart is
   *  the one event a daemon cannot watch itself have — the process that would
   *  report it is the one that ended — so it is counted on the way back in. */
  started_at?: number;
  restarts?: number;
  last_update?: LastUpdate | null;
  update?: { behind: number; ahead: number; auto: boolean; repo: boolean;
             error?: string | null; checked_at?: number | null;
             web?: PanelBuild | null; latest?: string | null };
}

/** What a computer calls itself, derived from tags rather than declared.
 *  `v0.2.0` sits on a release; `v0.2.0+7` is seven commits past one, which is
 *  the normal state of a machine following main and is worth saying rather
 *  than rounding down. Null before the first tag, and on an install with no
 *  git to ask. */
export interface Release {
  version: string | null;
  tag: string | null;
  distance: number | null;
  dirty: boolean;
  commit: string | null;
}

/** The last time this computer actually moved. Read off disk: an update ends
 *  by restarting the daemon, so the process that did it is never the one
 *  reporting it. */
export interface LastUpdate {
  at: number;
  from: string | null;
  to?: string | null;
  version?: string | null;
  subject?: string | null;
  pulled?: boolean;
  web?: boolean;
  /** Dependencies moved to newer releases on the same commit (`name==version`). */
  upgraded?: string[];
  error?: string | null;
}

export interface Revision {
  repo: boolean;
  commit?: string; sha?: string; committed_at?: string; subject?: string;
  branch?: string; dirty?: boolean; dirty_files?: number;
  error?: string;
}

/** The bundle the browser is being served. It is build output and is not in
 *  git, so it can sit weeks behind the daemon serving it with nothing on
 *  screen to say so — which is the only reason this exists. `stale` is
 *  three-valued: null is a bundle nobody can place, not a current one. */
export interface PanelBuild {
  built: boolean;
  stale: boolean | null;
  npm: boolean;
  sha?: string | null;
  built_at?: number | null;
  reason?: string | null;
}

/** Where a computer stands against origin/main, and what is stopping it from
 *  moving onto it. */
export interface UpdateStatus {
  repo: boolean;
  auto: boolean;
  behind: number;
  ahead: number;
  busy: boolean;
  error?: string | null;
  checked_at?: number | null;
  local?: Revision | null;
  remote?: { commit?: string; committed_at?: string; subject?: string } | null;
  web?: PanelBuild | null;
  release?: Release | null;
  /** The newest tag reachable from origin/main — one fetch answers both
   *  "which commit" and "which version". */
  latest?: string | null;
  last_update?: LastUpdate | null;
  blockers?: string[];
}

/** One chat holding work that stopping the daemon would destroy. */
export interface PendingWork { chat_id: string; busy: boolean; queued: number }

/** Who, if anyone, would start the daemon again. Three-valued on purpose:
 *  null is a platform the daemon cannot read, which is not the same as no. */
export interface Supervisor {
  supervised: boolean | null;
  how: string | null;
  detail: string | null;
}

export interface DaemonStatus {
  started_at: number;
  uptime_s: number;
  restarts: number;
  pending: PendingWork[];
  draining: { reason?: string; since?: number; deadline?: number; forced?: boolean } | null;
  last_restart?: { at: number; reason?: string; forced?: boolean; abandoned_chats?: string[] } | null;
  supervisor: Supervisor;
}

export interface Restarting {
  state: 'draining' | 'stopping' | 'cancelled';
  reason?: string | null;
  pending: PendingWork[];
  deadline?: number | null;
  forced?: boolean;
}

export interface RestartResult {
  ok: boolean;
  draining?: boolean;
  pending?: PendingWork[];
  deadline?: number | null;
  reason?: string | null;
  supervisor?: Supervisor;
  already?: boolean;
}

/** What `update.apply` answers with. The daemon and the panel are two jobs
 *  behind one button, and either can fail alone. */
export interface UpdateResult {
  ok: boolean;
  error?: string | null;
  pulled?: boolean;
  restarting?: boolean;
  revision?: Revision | null;
  web?: { rebuilt: boolean; commit?: string | null; error?: string | null };
}

export interface ProviderCatalog {
  models: { id: string; label: string; hint: string; model_id?: string; efforts?: string[]; default_effort?: string }[];
  efforts: string[];
  perm_modes: string[];
  default_perm_mode?: string;
  /** What a picker shows first, ranked by the daemon (docs/PROTOCOL.md):
   *  every model it could place, strongest first, and the newest of each of the
   *  four strongest families. Absent from a daemon older than this panel. */
  ranked?: string[];
  top?: string[];
  /** Older versions, offered only under a picker's More; Claude's dated ids. */
  older_models?: ProviderCatalog['models'];
}
export type Catalog = Record<Provider, ProviderCatalog>;

export interface Project { path: string; name: string; is_git: boolean }

export interface RacEvent<T = any> {
  event: string;
  chat_id: string | null;
  seq: number | null;
  data: T;
  ts: number;
}

export interface HostConfig {
  host: string; port: number; token: string; name: string; device_id?: string;
  /** A computer reached through the gateway of the one at host:port, which
   *  keeps it in its shared machine directory under this id. host, port and
   *  token are then that computer's — the page's own origin and this browser's
   *  token there — and the peer's own credential never reaches the browser. */
  via?: string;
  /** Where such a peer itself answers (`100.76.67.2:8790`): its identity, so
   *  that it is one row however it is reached. */
  addr?: string;
}

/** One row of a computer's shared machine directory (`fleet.list`). */
export interface DirectoryPeer {
  id: string; name: string; host: string; port: number; addr: string; owner?: string | null;
}

export interface ProviderDefaults { model: string; effort: string | null; perm_mode: string; account_id?: string | null }
export interface Defaults {
  provider: Provider; model: string; effort: string; perm_mode: string; cwd: string | null;
  byProvider?: Partial<Record<Provider, ProviderDefaults>>;
  /** Which account the Agents tab reads from and installs into. Agents live in
   *  one account's folder, so this decides which ones exist at all. Left unset
   *  it follows the account new chats use; setting it here does not drag the
   *  chat default along, which is the point of it being its own value. */
  agentAccountId?: string | null;
}

export interface StoreItem {
  id: string;
  kind?: 'bundle';
  skills?: number;
  about?: string;
  label: string;
  glyph: string;
  color: string;
  repo: string;
}

export interface StoreSource {
  id: string;
  label: string;
  repo: string;
  note: string;
  items: StoreItem[];
  error?: string;
}

export interface Agent {
  id: string;
  name: string;
  label: string;
  description: string;
  /** Set when the description is one this app wrote (`hermes`, `creator`): shown in the reader's language. */
  about_id?: string | null;
  color: string;
  glyph: string;
  model: string | null;
  scope: 'project' | 'user' | 'builtin';
  // several agents a tool shipped together; the app shows them as one
  family?: string | null;
  // put here by this app, rather than borrowed from the computer's own set
  installed?: boolean;
  shared?: boolean;
  path: string;
}

/** One window of the plan's usage, as the tool last reported it. */
export interface LimitWindow {
  window: string;
  status: 'allowed' | 'allowed_warning' | 'rejected';
  utilization: number | null;
  resets_at: number | null;
  overage_status?: string | null;
  overage_resets_at?: number | null;
  overage_disabled_reason?: string | null;
  is_using_overage?: boolean;
  /** When the computer heard this. The tool only measures during a turn, so a
   *  reading can be an hour old and still be the newest one there is. */
  at?: number;
}

export interface CliAccount {
  has_key?: boolean;
  id: string;
  provider: Provider;
  label: string;
  logged_in: boolean;
  detail: string;
  is_default: boolean;
  /** The plan the sign-in is on ("max", "pro", "api", …), where the tool says. */
  plan?: string;
  /** A sign-in copied from another computer: signing out here does not sign
   *  that one out. */
  imported?: boolean;
  /** When this sign-in stops working and has to be made again — the moment the
   *  tool's own refresh token runs out, not the hourly token it renews by
   *  itself. Absent on a sign-in that does not end (an API key) and on a
   *  computer whose daemon does not report one, which is not the same as one
   *  that never expires: `lib/machine.ts` says nothing about a sign-in with no
   *  date rather than guessing at one. */
  expires_at?: number | null;
  /** The people of a shared Mac whose own Divan was given this sign-in
   *  (`account.share`). Empty, or absent from an older daemon: nobody's. */
  shared_with?: string[];
}

/** Whom a sign-in can be shared with: everyone with a Divan of their own on
 *  that Mac. Only in the admin's own `account.list`, on the admin's daemon. */
export interface AccountSharing {
  people: string[];
}

export interface AccountList {
  accounts?: CliAccount[];
  sharing?: AccountSharing | null;
}

/** What `account.share` and `account.unshare` answer: the account as it is
 *  now, and why it did not work for anybody it did not. */
export interface ShareResult {
  account?: CliAccount;
  failed?: Record<string, string>;
}

/** One way a tool can be signed in. The computer decides what is on offer;
 *  the app only knows how to describe each id. */
export interface LoginMethod {
  id: string;
  wants_email?: boolean;
  needs_code?: boolean;
  needs_key?: boolean;
  here?: boolean;
}

export interface ToolStatus {
  provider: Provider;
  version: string | null;
  path: string | null;
  login_methods?: LoginMethod[];
}

/** Sent only to the phone that started a login; never stored. */
export interface LoginPrompt {
  account_id: string;
  provider: Provider;
  url: string | null;
  url_host: string | null;
  code: string | null;
  needs_code: boolean;
  expires_at: number;
  /** Signed in, but Google wants the account verified (a phone number) before Gemini
   *  serves it: `url` is that page, and the sign-in ends by itself once it is done. */
  verify?: boolean;
  /** The computer runs the sign-in page itself and wants only the code (or
   *  the link) Claude e-mailed to `email`. */
  mail?: boolean;
  email?: string | null;
  /** Why the last code or link did not work. */
  mail_error?: string | null;
  /** The computer has the authorization code and is finishing. */
  finishing?: boolean;
  /** A captcha the page put up, handed to the phone to solve. */
  captcha_id?: string | null;
}

export interface LoginDone {
  account_id: string;
  ok: boolean;
  error_code?: string | null;
  detail: string;
  error: string | null;
  retryable: boolean;
}

/** How the computer drives several sign-ins of one tool as one. */
export interface PoolSettings {
  enabled: boolean;
  /** The share of a window at which a chat is handed over, for any window
   *  `thresholds` does not name. Deliberately short of 1 so the move happens
   *  before the turn dies. */
  threshold: number;
  /** Per window, because the windows are not alike: the five-hour one refills
   *  several times a day, a weekly one is most of a working week. */
  thresholds: Record<string, number>;
  /** The default for a sign-in that has not been given an answer of its own.
   *  'account' leaves a sign-in with pay-as-you-go on in play past its plan;
   *  'never' treats the plan's limit as the limit whatever billing allows. */
  use_overage: 'account' | 'never';
  /** Per sign-in, overriding the default above. One account spending past its
   *  plan while another never touches it is the ordinary case. */
  overage_by_account: Record<string, 'account' | 'never'>;
  /** The reading-to-reading step to assume before a real one has been
   *  measured. The margin is always at least this wide on a sign-in that must
   *  not spend past its plan; once the computer has watched the account long
   *  enough, a wider measured step takes over. */
  reserve: number;
  /** provider -> account ids, in the order they are tried. */
  order: Record<string, string[]>;
  max_hops: number;
}

/** Where one sign-in stands under the pool. */
export interface PoolAccount {
  account_id: string;
  provider: Provider;
  label: string;
  blocked: boolean;
  /** The window that blocked it, and when it comes back. */
  window: string | null;
  until: number | null;
  utilization: number | null;
  /** The plan is spent and pay-as-you-go is carrying the account. */
  on_overage: boolean;
  /** The tool says paid extra usage is covering sends right now. */
  spending: boolean;
  /** The widest jump seen between two readings of one window here, and the
   *  margin actually held back below the threshold because of it. */
  step: number | null;
  margin: number;
  /** This sign-in is not allowed to spend past its plan. */
  strict: boolean;
  /** Nothing has ever been measured for this sign-in. */
  unknown: boolean;
}

/** What `pool.get` and `pool.set` both answer with. */
export interface PoolView { settings: PoolSettings; accounts: PoolAccount[] }

// ── what a worker is printing ────────────────────────────────────────────────
// A run writes the model's stream-json to a file on the computer that is doing
// the work, and `ustabasi.run` hands out the end of it a page at a time. These
// are the phone's own shapes (`app/src/protocol.ts`): one file, two clients.

export type RunEvent =
  | { k: 'text'; text: string; clipped?: boolean }
  | { k: 'thinking'; text: string; clipped?: boolean }
  | { k: 'tool'; id?: string; name: string; input: Record<string, any>; clipped?: boolean }
  | { k: 'result'; id?: string; text: string; error?: boolean; clipped?: boolean }
  | { k: 'done'; error?: boolean; subtype?: string; duration_ms?: number | null;
      cost?: number | null; output_tokens?: number | null }
  | { k: 'system'; subtype: string }
  | { k: 'other'; type: string };

export interface RunPage {
  available: boolean;
  /** the silence, where there is one: no_queue, no_ticket, never_run, no_log */
  reason: string;
  /** the run directory's own name, never its path */
  run?: string;
  events: RunEvent[];
  /** where to carry on from; null where there is nothing to carry on from */
  cursor: string | null;
  /** this page is not continuous with the last one — start again, do not append */
  reset?: boolean;
  /** the run is still being written */
  live: boolean;
  /** nothing more to read right now */
  caught_up: boolean;
  size?: number;
  /** What this run left for a person to look at: the finished state of a
   *  screen it changed, as a file on that computer. Served over `/files` like
   *  anything else on disk. */
  shots?: { path: string; name: string; at: number; size: number }[];
}

// ── the Divan board ──────────────────────────────────────────────────────────
// The daemon owns how work is arranged; the ustabasi queue stays the thing that
// does the coding. A project is a product and may own several repositories; a
// card sits in one of four columns at a position somebody chose, and what the
// agent on it is doing is a separate field the mirror writes. See
// docs/PROTOCOL.md, "The Divan board" — and `app/src/protocol.ts`, which is the
// same block: the phone and the panel read the same daemon.

export type DivanColumn = 'ice_box' | 'queued' | 'in_progress' | 'review' | 'done';

/** Who does the work. `coding_agent` is ustabasi; `human` is a card nothing
 *  runs on — it waits for a person and says so. */
export type DivanExecutor = 'coding_agent' | 'branch_agent' | 'assistant' | 'human';

/** Reality on a card, written by the mirror and by nothing else. `asking` is a
 *  stopped ticket with a question on it and `blocked` one without; `verified` is
 *  the verifier passing it, which is not the same as somebody being finished
 *  with it — that is the `done` column. */
export type AgentStatus = 'queued' | 'running' | 'asking' | 'blocked' | 'failed'
                        | 'verified' | 'cancelled';

export interface DivanBranch {
  id: string; kind: string; name: string;
  /** Empty until that branch has a source connected. */
  summary: string;
  summary_at: number | null;
  cards: Partial<Record<DivanColumn, number>>;
  open: number;
}

export interface DivanProject {
  /** `name` is what a screen says and `slug` is what two machines match the
   *  same product by. `summary` is what it is *for*. */
  id: string; name: string; slug: string; summary: string;
  /** Where this product's board opens: a Plane page. Empty where the machine
   *  has no Plane, absent on a daemon older than the field. */
  plane?: string;
  /** What sort of thing it is — `app`, `web`, `library`, `client-work`… an open
   *  set. Empty where nobody said. */
  kind?: string;
  /** The day the product began, which is not `created_at`. */
  started_at?: number | null;
  /** Where it is in its life: `idea`, `build`, `beta`, `live`, `growth`. The one
   *  fact about a product no counter on the machine can work out — a repository
   *  with three commits a day can be a dead experiment — so it is written by a
   *  person and empty until somebody says. */
  stage?: string;
  /** A product is not a folder: Quire owns its site and its API. */
  repos: string[];
  sort: number; archived: boolean; created_at: number; updated_at: number;
  /** The one row in that table that is not a product: the holding place for
   *  cards no product has claimed. Never in `snapshot.projects`. */
  hidden?: boolean;
  /** Only admins are told of it on the company board; for everybody else it is
   *  not there. Missing on a daemon from before it. */
  admins_only?: boolean;
  /** On a person's computer of a shared Mac: a read-only copy of the company's
   *  product, which is changed on the admin's computer. */
  company?: boolean;
  branches: DivanBranch[];
  counts: Partial<Record<DivanColumn, number>>;
  running: number;
  /** An agent that stopped to ask, one that was turned down, and every card
   *  whose executor is a person. */
  waiting: number;
  summary_line: string;
  /** What happened to it, dated, oldest first — and what is promised, which is
   *  the same list with a date in the future. Absent from a daemon that
   *  predates it. */
  milestones?: DivanMilestone[];
  /** What it is still waiting on, worst first. Absent from a daemon that
   *  predates it. */
  open_items?: DivanOpenItem[];
}

/** One thing a product is still waiting on, and the thread under it.
 *
 *  Not a card: a card is work an agent can be handed, and most of these cannot
 *  be handed to anything on the computer — a token somebody has to make in a
 *  browser, a registrar sitting on a domain, a decision nobody has taken. */
export interface DivanOpenItem {
  id: string;
  project_id: string;
  title: string;
  /** What is actually needed, in a person's words. */
  body: string;
  state: DivanOpenState;
  /** Whose it is, where that is a person rather than this computer. */
  owner: string;
  /** What it is about: `payments`, `content`. */
  area: string;
  sort: number;
  comments: DivanComment[];
  created_at: number;
  updated_at: number;
  closed_at: number | null;
}

export type DivanOpenState = 'blocked' | 'waiting' | 'todo' | 'done';

export interface DivanComment {
  at: number;
  /** Who said it. The two voices are a person and the assistant, and they are
   *  not the same kind of sentence. */
  who: string;
  text: string;
}

/** One dated thing in a product's life. `kind` is `start`, `live`, `target` or
 *  nothing: the three a page reads by name, and everything else is an event on
 *  the line. `note` is usually where the date was read from — a tag, a commit —
 *  so a line on a timeline can be checked against the thing behind it. */
export interface DivanMilestone {
  id: string;
  at: number;
  title: string;
  note: string;
  kind: string;
}

export interface DivanCard {
  id: string; project_id: string; branch_id: string; branch: string;
  column: DivanColumn; position: number;
  title: string; summary: string;
  executor: DivanExecutor | null;
  /** Which computer the work runs on. Null where nobody said, in which case it
   *  is the machine whose snapshot carried the card. */
  machine: string | null;
  repo: string | null;
  ustabasi_id: number | null;
  agent_status: AgentStatus | null;
  agent_status_at: number | null;
  agent_detail: string;
  created_at: number; updated_at: number; moved_at: number | null;
}

/** The other face of a card: what an agent is told, as long as it needs to be.
 *  It travels only on `divan.card.get` — the board's card list carries the human
 *  face and the marks, which is how the rule that agent text never lands on
 *  `title` or `summary` is kept by the wire and not by a screen. */
export interface DivanAgentFace {
  goal: string;
  done_criteria: string[];
  verify_cmd: string;
  constraints: string[];
  paths: string[];
  notes: string;
}

/** …and the card with both of them, which is the one answer that has both. */
export interface DivanCardFull extends DivanCard {
  agent?: DivanAgentFace;
}

/** `divan.card.get`: one card, the product it is on, and the live half. `ticket`
 *  and `run` are null on a card no coding ticket was filed for. */
export interface DivanCardGet {
  card: DivanCardFull;
  project: DivanProject | null;
  /** That ticket as `ustabasi.list` reports one (`lib/ustabasi.ts`). */
  ticket: Ticket | null;
  /** A page of what the worker has printed. The wall is where a run is read —
   *  this page draws the conversation and not the stream — so nothing here
   *  unpacks it. */
  run: unknown;
  /** What the ticket's runs took and used (`lib/usage.ts`). Null where there
   *  is no run of it on disk, and absent from a daemon that predates it. */
  usage?: TicketUsage | null;
}

/** An agent at work right now, as a line on a dashboard. Only the running ones:
 *  a card that stopped to ask is waiting on a person rather than working. */
export interface DivanAgent {
  card_id: string; project_id: string; project: string; branch: string;
  title: string;
  executor: DivanExecutor | null;
  machine: string;
  status: AgentStatus | null;
  detail: string;
  since: number | null;
  ustabasi_id: number | null;
}

/** What one machine has left to run an agent on. `left` is the share of a
 *  window the roomiest sign-in still has — not a number of turns — and null
 *  while nothing has ever been measured, which is not a full plan. */
export interface DivanQuota {
  enabled: boolean;
  accounts: number;
  blocked: number;
  /** No sign-in left that could take a turn. */
  spent: boolean;
  left: number | null;
  /** When `left` goes back up, or when a spent machine starts work again. */
  resets_at: number | null;
  unknown: boolean;
  /** How much of its week the sign-in the snapshot was asked about has used —
   *  the subscription's own figure, read from the service for this answer.
   *  Absent from an older daemon, null where nothing current is known. */
  weekly?: { account: string; used: number; resets_at: number | null; at: number | null } | null;
}

/** What git says about one repository: when it last moved, and how much landed
 *  in it lately. A repository git would not answer about is left out of the map
 *  rather than reported as zero. */
export interface RepoActivity {
  at: number | null;
  week: number;
  today: number;
}

/** Everything one computer has to say about Divan, in one answer. `at` is when
 *  it was true, which is what a silent machine is aged against. */
export interface DivanSnapshot {
  machine: string;
  /** This computer's own board: its Plane workspace's page, whatever products
   *  it has. Empty where it has no Plane, absent on a daemon older than the
   *  field. */
  plane?: string;
  /** Whether this computer keeps a door for the people of a shared Mac: the
   *  one place a product's audience (`admins_only`) means anything. Absent on a
   *  daemon from before it. */
  door?: boolean;
  os?: string;
  os_version?: string;
  daemon_version?: string;
  at: number;
  projects: DivanProject[];
  /** The **open** board: everything outside `done`. That column grows for ever
   *  and `DivanProject.counts` already says how many are in it, so nothing on a
   *  dashboard is drawn from a card finished last March. */
  cards: DivanCard[];
  /** The work no product has claimed. Whole, `done` included, and in none of
   *  the counts above. Absent on a daemon older than the list. */
  unfiled?: DivanCard[];
  /** Which board to ask for to see them. */
  unfiled_project_id?: string;
  agents: DivanAgent[];
  quota: DivanQuota | null;
  /** Keyed by repository path, not by project. Absent on a daemon older than
   *  the figure. */
  activity?: Record<string, RepoActivity>;
  queue: { available?: boolean; last_tick?: number | null; paused_until?: number | null };
}

/** What a resident agent is doing now (`agent.presence`, docs/RESIDENTS.md). */
export type PresenceState = 'paused' | 'needs_you' | 'thinking' | 'working' | 'failed' | 'news' | 'resting' | 'idle';
export interface Presence {
  agent_id: string;
  state: PresenceState;
  detail: string;
  since: number | null;
  home_chat_id: string | null;
  /** The step it is on, in words ("Reading server.py"), while it works. */
  step?: string;
}

/** One look an agent can be drawn as (`agent.looks`, docs/AGENT-ART.md):
 *  file names the daemon serves at `/agent-art`. */
export interface AgentLook {
  id: string;
  label: string;
  /** Drawn in a pose per state rather than in one picture. */
  posed: boolean;
  /** The face alone, for a line in a list. */
  head: string;
  /** `face` always; `front`, `back`, `walk-front` where a posed look has them. */
  poses: Record<string, string>;
}
export interface AgentLooks { version: string; looks: AgentLook[] }

/** A resident agent, as `resident.list` gives one. */
export interface Resident {
  agent_id: string;
  home_chat_id: string | null;
  provider: string | null;
  account_id: string | null;
  proactivity: 'off' | 'low' | 'normal' | 'high';
  quiet_hours: string | null;
  paused: boolean;
  /** What its routines run on when they name none; null is the tool's default. */
  model?: string | null;
  effort?: string | null;
  /** Deciding on its own routines, in the first run of its life. */
  settling?: boolean;
  routines: number;
  label?: string;
  description?: string;
  about_id?: string | null;
  /** The id of the look it is drawn as (`agent.looks`); absent draws the first. */
  character?: string | null;
  color?: string | null;
  /** The home chat's last line. */
  last?: string;
  presence?: Presence;
}

export interface Routine {
  id: string;
  agent_id: string;
  title: string;
  prompt: string;
  schedule: string;
  kind: 'check' | 'task';
  model: string | null;
  cwd: string | null;
  enabled: boolean;
  next_run_at: number | null;
  last_run_at: number | null;
  last_status: string | null;
  fail_streak: number;
  created_by: string | null;
  /** What holds it at its next time (`paused`, `proactivity_off`, `quiet_hours`), and when it really runs. */
  held?: string | null;
  next_effective?: number | null;
}

export interface RoutineRun {
  id: number;
  routine_id: string;
  status: 'running' | 'quiet' | 'reported' | 'failed' | 'skipped';
  started_at: number | null;
  ended_at: number | null;
  chat_id: string | null;
  note: string | null;
  delivered: number;
  title: string | null;
}

// ── the company board (`board.*`, docs/PROTOCOL.md) ──────────────────────────

export interface BoardPerson { key: string; name: string }

/** Who is asking, as the daemon knows them: what a person may do on the board
 *  hangs on this and nothing else. */
export interface BoardYou extends BoardPerson { admin: boolean }

export interface BoardProject {
  id: string;
  /** The short name in front of every number: `DIV`. */
  key: string;
  name: string; slug: string;
  /** The holding place: work no product has claimed. */
  hidden: boolean;
}

export type BoardPriority = 'urgent' | 'high' | 'medium' | 'low' | 'none';

/** The agent is the coding queue; null is a person's item nobody has yet. */
export type BoardAssignee = { kind: 'agent' } | { kind: 'person'; key: string; name: string } | null;

/** One item as `board.snapshot` lists it. */
export interface BoardItem {
  id: string;
  /** `DIV-12`, and the number in it. */
  ref: string; seq: number;
  project_id: string;
  title: string;
  column: DivanColumn; position: number;
  priority: BoardPriority;
  labels: string[];
  assignee: BoardAssignee;
  created_by: string;
  /** The agent's, null on a person's item. */
  status: AgentStatus | null;
  ticket: number | null;
  asking: boolean;
  waiting_approval: boolean;
  /** A production request's state; null on any other item. */
  request_state: string | null;
  cancelled: boolean;
  created_at: number; updated_at: number; moved_at: number | null;
  /** Planning; absent from a daemon from before it, which is a task in the
   *  backlog. `sprint_id` '' is the backlog; `rank` null is not placed yet. */
  kind?: BoardKind;
  epic_id?: string; parent_id?: string; sprint_id?: string;
  rank?: number | null; start_at?: number | null; due_at?: number | null;
  /** An epic's cards, done and all. */
  progress?: { done: number; total: number };
}

export type BoardKind = 'epic' | 'story' | 'task' | 'bug' | 'subtask';

export interface BoardSprint {
  id: string; project_id: string; seq: number;
  name: string; goal: string;
  state: 'planned' | 'active' | 'closed';
  start_at: number | null; end_at: number | null;
  /** Its cards: now while it runs, as it ended once closed. */
  done: number; doing: number; total: number;
  carried: number | null;
  started_at: number | null; closed_at: number | null;
}

export interface BoardMeetingPoint { id: string; text: string; done: boolean; who: string }
export interface BoardMeetingDecision { id: string; text: string; item_id: string }

export interface BoardMeeting {
  id: string; project_id: string; title: string; at: number | null; sprint_id: string;
  attendees: string[]; points: BoardMeetingPoint[]; decisions: BoardMeetingDecision[];
  created_by: string; created_at: number; updated_at: number;
}

/** What a product is still waiting on, as the Summary lists it. */
export interface BoardOpenItem {
  id: string; project_id: string; title: string; state: 'blocked' | 'waiting' | 'todo'; owner: string;
}

/** `board.snapshot`: the whole board. */
export interface BoardSnapshot {
  rev: number;
  /** The name of the computer the board lives on. */
  home: string;
  you: BoardYou;
  admin: BoardPerson;
  people: BoardPerson[];
  projects: BoardProject[];
  items: BoardItem[];
  /** Absent from a daemon from before planning. */
  sprints?: BoardSprint[];
  meetings?: BoardMeeting[];
  open_items?: BoardOpenItem[];
}

/** …or that nothing on it has changed since the `rev` it was asked with. */
export type BoardAnswer = BoardSnapshot | { rev: number; same: true };

/** One thing that happened to an item: its kind and its values, never a
 *  sentence. `who` is a person's key, empty for the queue and the mirror. A
 *  `step` of the agent's ticket is read off the queue and has no `id`. */
export interface BoardEvent { id: number | null; at: number | null; kind: string; who: string; data: Record<string, any> }

/** A person's request to put their prototype live, in their own words. */
export interface BoardRequest {
  ref: string; person: string; id: string; repo: string; branch: string; title: string;
  what_and_why: string; preview_note: string;
  state: string | null; note: string; ticket: number | null;
  /** The request as it was read, handed back with an approval; absent from an
   *  older daemon. */
  digest?: string;
}

/** `board.item.get`: one item, opened. */
export interface BoardItemDetail {
  item: BoardItem;
  summary: string;
  /** Legacy: an English title older clients wrote for its ticket. Nothing files with it;
   *  a ticket takes the item's own title. */
  ticket_title: string;
  /** The agent's face, null on a person's item. */
  agent: { goal: string; done_criteria: string[] } | null;
  /** What the agent is asking, while it is. */
  question: { text: string; since: number | null } | null;
  request: BoardRequest | null;
  /** Oldest first, the newest hundred. */
  activity: BoardEvent[];
}

/** What `board.item.update` is sent: only what is there is touched. */
export interface BoardChange {
  ticket_title?: string;
  assignee?: { kind: 'agent' } | { kind: 'person'; key?: string };
  priority?: BoardPriority;
  labels?: string[];
  kind?: BoardKind; epic_id?: string; parent_id?: string; sprint_id?: string;
  start_at?: string | number | null; due_at?: string | number | null;
}

/** What `board.item.create` is sent. */
export interface BoardDraft {
  project_id: string;
  title: string;
  summary?: string;
  /** Legacy: older clients sent an English title; nothing files with it. */
  ticket_title?: string;
  assignee?: { kind: 'agent' } | { kind: 'person'; key?: string };
  priority?: BoardPriority;
  labels?: string[];
  column?: DivanColumn;
  kind?: BoardKind; epic_id?: string; sprint_id?: string;
}
