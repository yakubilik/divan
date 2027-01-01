// Mirrors docs/PROTOCOL.md

export type Provider = 'claude' | 'codex' | 'gemini';
/** Every tool, in the order the daemon lists them. */
export const PROVIDERS: Provider[] = ['claude', 'codex', 'gemini'];
export const TOOL_NAMES: Record<Provider, string> = { claude: 'Claude', codex: 'Codex', gemini: 'Gemini' };
export type ChatStatus = 'idle' | 'running' | 'awaiting_approval';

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
  /** The product this chat is filed under, by that computer's id for it. */
  project_id?: string | null;
  /** That product's name, handed out beside its id so a list can draw it.
   *  Absent from a daemon older than the filing. */
  project?: string | null;
  /** 1 once a person has put the chat under a product (or Daily) by hand. */
  project_set?: number;
  /** What filed it: `'work'`, its agent's tool calls; `'folder'`, only the
   *  folder it was opened in, which no list counts as its product. */
  project_by?: 'work' | 'folder' | null;
  /** 1 to keep this chat on the sign-in named above even while the account
   *  pool is on. Off by default: the pool is a mode, and a chat is in it
   *  unless somebody says otherwise. */
  pool_pinned?: number;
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
export interface BgTask { id: string; kind: string; label: string; since: number }

export interface Group { id: string; name: string; sort: number; created_at: number }

export interface HostInfo {
  name: string; os: string; os_version: string; daemon_version: string;
  uptime_s: number; active_sessions: number; connected_devices: number;
  versions: { claude: string | null; codex: string | null; gemini?: string | null };
  roots: string[];
  /** The folder a new chat opens in when nothing more specific was chosen —
   *  the computer's one answer, the same the panel reads (`freshCwd`).
   *  Missing on a computer from before it had one. */
  default_cwd?: string;
  /** Whether somebody set that folder in settings; false is the first root. */
  default_cwd_chosen?: boolean;
  transcription?: boolean;
  /** True when the computer answers calls (`/talk`, docs/TALK.md): the call
   *  buttons are drawn. Missing on a computer from before the realtime call,
   *  false where it is switched off (`talk = false`). */
  talk?: boolean;
  /** Hours a chat may be quiet before the computer archives it; 0 is off.
   *  Missing on a computer from before auto-archive. */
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
  /** The commit this computer is actually running. `daemon_version` is a
   *  constant and cannot tell two computers apart; this can. */
  revision?: Revision | null;
  update?: { behind: number; ahead: number; auto: boolean; repo: boolean;
             error?: string | null; checked_at?: number | null };
}

export interface Revision {
  repo: boolean;
  commit?: string; sha?: string; committed_at?: string; subject?: string;
  branch?: string; dirty?: boolean; dirty_files?: number;
  error?: string;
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
  blockers?: string[];
}

export interface ProviderCatalog {
  /** `efforts` is per model — they differ, and a model with an empty list takes
   *  no effort setting at all. Absent from a daemon older than this app, which
   *  is why the provider-level list below is still read. */
  models: { id: string; label: string; hint: string; model_id?: string; efforts?: string[]; default_effort?: string }[];
  efforts: string[];
  perm_modes: string[];
  default_perm_mode?: string;
  /** What a picker shows first, ranked by the daemon (docs/PROTOCOL.md):
   *  every model it could place, strongest first, and the newest of each of the
   *  four strongest families. Absent from a daemon older than this app. */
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
  /** The computer's local-network address, learned from `host.status` once
   *  paired. With explicit LAN consent, dialled before `host` (ws.ts `openLan`). */
  lan?: string | null;
  /** Explicit consent to an unencrypted LAN shortcut; absent in older pairings. */
  lanTrusted?: boolean;
  /** Set for a computer paired through the link door (docs/LINK.md): the pin
   *  of its certificate and where the door is found. Such a computer is never
   *  dialled at `host`, which is only what the list shows; the link module
   *  opens a port on this phone that leads to it (src/reach.ts). */
  link?: { fp: string; addrs: string[]; relay?: string | null; tunnel?: string | null } | null;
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
  /** The agent the last new chat opened with, so the next one opens on it.
   *  Unset means never chosen (Hermes, where there is one); null is an
   *  explicit "No agent", which stays one. The panel keeps the same value. */
  lastAgent?: string | null;
}

/** What a ticket came back with (`ustabasi.report`): the worker's summary, the
 *  verdict, and the documents it named, read and key-masked by the daemon. */
export interface TicketReport {
  id: number; title: string; status: string;
  summary: string; verdict: string; verdict_summary: string;
  files: { path: string; name: string; size: number; cut: boolean; text: string }[];
}

/** One thing the queue sent (`ustabasi.notifications`). */
export interface QueueNotice {
  id: number; ticket: number | null; ts: number; kind: string;
  headline: string; body: string; title: string; status: string; project: string | null;
  /** The chat this notification was put in, where it is read and answered;
   *  null for one that opens no chat, and absent from an older daemon. */
  chat?: string | null;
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

/** A limits report: every window the tool measured this turn. The window named
 *  at the top level is the one it singled out, and is repeated inside the list;
 *  it is kept here only for apps written before the list existed. */
export interface LimitsEvent extends LimitWindow {
  account_id?: string;
  provider?: Provider;
  windows?: LimitWindow[];
  /** Whether `windows` is the whole plan or only the window the tool singled
   *  out. A one-window list cannot be told from a complete list of one, so the
   *  daemon says which it is — and a window missing from a complete report is
   *  a window the plan no longer has, not one to keep showing. */
  windows_complete?: boolean;
}

export interface CliAccount {
  has_key?: boolean;
  id: string;
  provider: Provider;
  label: string;
  logged_in: boolean;
  detail: string;
  /** The tier this sign-in is on — "max", "pro", "api", … Empty when the tool
   *  does not say; the app falls back to the provider's name. */
  plan?: string;
  is_default: boolean;
  /** The people of a shared Mac whose own daemons were given this sign-in
   *  (`account.share`). */
  shared_with?: string[];
}

/** Said with `account.list` only to the admin, on the admin's daemon of a
 *  shared Mac: who `account.share` gives a sign-in to by default. */
export interface AccountSharing {
  people: string[];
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
  /** The computer runs the sign-in page itself and wants only what the
   *  e-mail holds: its code, or its link. */
  mail?: boolean;
  email?: string | null;
  /** Why the last code or link did not work. */
  mail_error?: string | null;
  /** The computer has the authorization code and is finishing. */
  finishing?: boolean;
  /** A captcha the page put up, for this phone to solve (app/captcha.tsx). */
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

// ── the ustabasi ticket queue ────────────────────────────────────────────────
// A ticket queue that runs on the computer without anybody watching: a worker,
// a check and an independent verifier, for hours. The daemon reads that queue's
// own database (`ustabasi.list`) and can answer one of its tickets through its
// own CLI (`ustabasi.note`). Nothing here is this app's state — it is a
// snapshot of somebody else's program, and most computers have none.

export type TicketStatus = 'queued' | 'running' | 'done' | 'blocked' | 'failed' | 'cancelled';

/** One line of the verifier's answer: the criterion as *it* worded it, and
 *  whether the work met it. Positional — the verifier answers the card's
 *  criteria in order but writes its own wording for each. */
export interface TicketCriterion { criterion: string; status: string; detail?: string }

/** One step the ticket has been through: a hand-over to a worker, a check, or a
 *  verifier. Read out of the queue's events table, which is the only record of
 *  how a ticket reached the round it is in — a worker restarted twice by a usage
 *  limit is three steps, not one.
 *
 *  Absent keys are absent rather than null. The one step with no `ended_at` is
 *  the one running right now. */
export interface TicketStep {
  stage: string;
  round: number;
  at: number;
  ended_at?: number;
  /** why it ended; missing on the step that has not */
  outcome?: 'ok' | 'rejected' | 'blocked' | 'failed' | 'cancelled' | 'stopped';
  pid?: number;
  model?: string;
  account?: string;
  /** one line of why, on a step that did not simply finish */
  note?: string;
}
export interface TicketVerdict { verdict?: string; findings?: TicketCriterion[] }
export interface TicketNote { ts: number; from: string; text: string }

export interface Ticket {
  id: number;
  title: string;
  status: TicketStatus;
  stage: string;
  round: number;
  repo: string;
  branch: string | null;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  finished_at: number | null;
  goal: string;
  done_criteria: string[];
  /** What the worker stopped to ask, when it stopped. Empty otherwise — and on
   *  a finished ticket this is its closing report instead. */
  escalation: string;
  /** The question in plain words, when the queue kept it apart from the
   *  escalation; the escalation is then the technical record behind it. Empty
   *  (or absent, from an older daemon) means the escalation is the question. */
  ask?: string;
  verdict: TicketVerdict | null;
  /** The last few only; `note_count` is how many there are in all. */
  notes: TicketNote[];
  note_count: number;
  last_event: { ts: number; kind: string; msg: string } | null;
  /** the project this is work on, by name: a ticket in quire/app is quire */
  project: string | null;
  /** when the round it is in began, which the queue's tickets table does not hold */
  round_started_at: number | null;
  /** what the worker has committed on the branch; null when there is nothing to say */
  git: { commits: number; subject: string } | null;
  /** every step it has been through, oldest first */
  steps: TicketStep[];
}

// ── a run's own log ──────────────────────────────────────────────────────────
// What the agent on a ticket is printing, as `ustabasi.run` hands it out: one
// record per block of the model's stream-json, a page at a time. The noise
// travels too — a hook firing is forty bytes — because what is worth drawing is
// this end's decision, not that one's. See src/transcript.ts.

export type RunEvent =
  | { k: 'text'; text: string; clipped?: boolean }
  | { k: 'thinking'; text: string; clipped?: boolean }
  | { k: 'tool'; id?: string; name: string; input: Record<string, any>; clipped?: boolean }
  | { k: 'result'; id?: string; text: string; error?: boolean; clipped?: boolean }
  | { k: 'done'; error?: boolean; subtype?: string; duration_ms?: number | null; cost?: number | null; output_tokens?: number | null }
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
}

export interface UstabasiSnapshot {
  /** False on a computer that has the daemon but no queue, which is most of
   *  them. Not an error, and not the same as a daemon too old to be asked. */
  available: boolean;
  tickets: Ticket[];
  queue: { last_tick?: number | null; paused_until?: number | null };
}

// ── the Divan board ──────────────────────────────────────────────────────────
// The daemon owns how work is arranged; the ustabasi queue above stays the thing
// that does the coding. A project is a product and may own several repositories;
// a card sits in one of four columns at a position somebody chose, and what the
// agent on it is doing is a separate field the mirror writes. See
// docs/PROTOCOL.md, "The Divan board".

export type DivanColumn = 'ice_box' | 'queued' | 'in_progress' | 'done';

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
  /** Empty until that branch has a source connected: a branch with nothing to
   *  say says nothing rather than a number nobody measured. */
  summary: string;
  summary_at: number | null;
  cards: Partial<Record<DivanColumn, number>>;
  open: number;
}

/** One thing a product is still waiting on, and the thread under it (the
 *  project page's Still open). Not a card: most of these cannot be handed to
 *  anything on the computer. */
export interface DivanOpenItem {
  id: string;
  project_id: string;
  title: string;
  body: string;
  state: 'blocked' | 'waiting' | 'todo' | 'done';
  /** Whose it is, where that is a person rather than this computer. */
  owner: string;
  area: string;
  sort: number;
  comments: { at: number; who: string; text: string }[];
  created_at: number;
  updated_at: number;
  closed_at: number | null;
}

export interface DivanProject {
  /** `name` is what a screen says and `slug` is what two machines match the same
   *  product by, so they are not always the same word: a product called
   *  Atlas can be matched as `backend-v2`. `summary` is what it is *for*. */
  id: string; name: string; slug: string; summary: string;
  /** Where this product's board opens: a Plane page, put in a web view. Empty
   *  where the machine has no Plane, absent on a daemon older than the field. */
  plane?: string;
  /** What sort of thing it is — `app`, `web`, `library`, `client-work`,
   *  `research`… an open set, as the branch kinds are. Empty where nobody said,
   *  which is every product that predates the field. */
  kind?: string;
  /** The day the product began, which is not `created_at` — that is the moment
   *  its row was written. Null where nobody said. */
  started_at?: number | null;
  /** Where it is in its life: `idea`, `build`, `beta`, `live`, `growth`. The one
   *  fact about a product no counter on a machine can work out — a repository
   *  with three commits a day can be a dead experiment — so it is written by a
   *  person, and it is empty until somebody says. */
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
  /** The dashboard's real number: an agent that stopped to ask, one that was
   *  turned down, and every card whose executor is a person. */
  waiting: number;
  summary_line: string;
  /** What it is still waiting on. Absent on a daemon older than the list. */
  open_items?: DivanOpenItem[];
  /** What has happened to it, dated, oldest first — and what is promised, which
   *  is the same list with a date in the future. Absent from a daemon that
   *  predates it. */
  milestones?: DivanMilestone[];
}

/** One dated thing in a product's life. `kind` is `start`, `live`, `target` or
 *  nothing: the three a screen reads by name, and everything else is an event on
 *  the line. `note` is usually where the date was read from — a commit, a tag —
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
 *  in it lately. The figure that says whether a product is alive at all, which
 *  the board cannot — an empty board with nine commits this week is busy.
 *
 *  `week` is the commits of the last seven days and `today` those since
 *  midnight on the machine that answered. A repository git would not answer
 *  about is left out of the map rather than reported as zero. */
export interface RepoActivity {
  at: number | null;
  week: number;
  today: number;
}

/** One pull request open on a repository, as the code host has it.
 *
 *  `checks` is the whole rollup reduced to a word — the phone draws `× 2 checks`
 *  and has no use for forty check names — and `null` where the pull request has
 *  no checks at all, which is not the same as passing: a repository with no CI
 *  must not be drawn with a green tick. `failing` is how many are failing, and
 *  is zero in every other case. */
export interface RepoPull {
  number: number;
  title: string;
  /** The branch it is from. */
  branch: string;
  draft: boolean;
  checks: 'passing' | 'failing' | 'pending' | null;
  failing: number;
  /** When it last moved. Null where the host's stamp could not be read. */
  at: number | null;
}

/** …and what one repository's pull requests are, as one answer.
 *
 *  The distinction this type exists for: **an empty `open` is an answer** —
 *  nothing is open on that repository — and a repository with no entry in the
 *  map at all is the absence of one, because nobody could be asked. The daemon
 *  only asks about a checkout whose `origin` is on GitHub, only through a `gh`
 *  that is installed and signed in, and a phone must be able to tell "nothing to
 *  review" from "no source connected". */
export interface RepoPulls {
  /** When this was read. */
  at: number;
  open: RepoPull[];
}

/** Everything one computer has to say about Divan. One request per machine, on
 *  connect, on foreground and on a slow timer; `at` is when it was true, which
 *  is what a silent machine is aged against. */
export interface DivanSnapshot {
  machine: string;
  /** Whether this computer keeps a door for the people of a shared Mac: the one
   *  place a product's audience (`admins_only`) means anything. Absent on a
   *  daemon from before it. */
  door?: boolean;
  os?: string;
  os_version?: string;
  daemon_version?: string;
  at: number;
  projects: DivanProject[];
  cards: DivanCard[];
  /** The work no product has claimed: cards the daemon's mirror could put on no
   *  board, because no product owns the folder their ticket names. Whole, `done`
   *  included — nobody has ever looked at them — and in none of the counts
   *  above, because a strange folder is not a product. A card leaves this list
   *  as soon as somebody creates the product that owns its path. Absent on a
   *  daemon older than the list. */
  unfiled?: DivanCard[];
  /** Which board to ask for to see them. */
  unfiled_project_id?: string;
  agents: DivanAgent[];
  quota: DivanQuota | null;
  /** Keyed by repository path, not by project: one product's figure is the
   *  union of its repositories, and two machines holding the same checkout must
   *  not have their commits counted twice. Absent on a daemon older than the
   *  figure. */
  activity?: Record<string, RepoActivity>;
  /** …and what the code host says about those same repositories, keyed the same
   *  way and for the same reason. Absent per path where nobody could be asked,
   *  and absent whole on a daemon older than the reading. */
  pulls?: Record<string, RepoPulls>;
  queue: { available?: boolean; last_tick?: number | null; paused_until?: number | null };
}

/** The second face of a card: the brief the agent works from.
 *
 *  It travels apart from the card (`divan.card.get`, never the snapshot): a
 *  board of forty cards has no use for forty sets of constraints, and the rule
 *  that agent text stays off the human face is easiest to keep when the two are
 *  not in one object. Every field is what somebody — or Divan — wrote for the
 *  machine, and none of it belongs on a page a person reads.
 *
 *  `verify_cmd` is one command per line, which is how the queue takes it. */
export interface DivanBrief {
  goal: string;
  done_criteria: string[];
  verify_cmd: string;
  constraints: string[];
  paths: string[];
  notes: string;
}

/** One card, opened: both faces, and what the run on it is doing right now.
 *
 *  `ticket` and `run` are the coding executor's half and are null where the card
 *  has no ticket in the queue — a card nobody has started, or one whose work is
 *  a person's. `run` is a page of the worker's own stream and carries the cursor
 *  the next page is asked for with (`RunPage`). */
export interface DivanCardDetail {
  card: DivanCard & { agent?: DivanBrief };
  project: DivanProject | null;
  ticket: Ticket | null;
  run: RunPage | null;
}

// ── the company board (docs/PROTOCOL.md, "The company board") ────────────────
// `board.*`: one board everybody who shares the computer reads, the agent's
// items and every person's together.

/** Where an item sits. `review` is a ticket being checked, which the four
 *  columns a person reads draw inside In progress. */
export type BoardColumn = DivanColumn | 'review';
export type BoardPriority = 'urgent' | 'high' | 'medium' | 'low' | 'none';
export interface BoardPerson { key: string; name: string }
/** The caller, as the daemon sees them. */
export interface BoardYou extends BoardPerson { admin: boolean }
export type BoardAssignee = { kind: 'agent' } | { kind: 'person'; key: string; name: string } | null;

export interface BoardItem {
  id: string;
  /** `NAV-62`: the product's key and the item's number in it. */
  ref: string | null; seq: number | null;
  project_id: string; title: string;
  column: BoardColumn; position: number;
  priority: BoardPriority; labels: string[];
  assignee: BoardAssignee; created_by: string;
  /** What the agent on it is doing; null on a person's item. */
  status: AgentStatus | null; ticket: number | null;
  asking: boolean; waiting_approval: boolean;
  /** A production request's state; null on any other item. */
  request_state: 'new' | 'approved' | 'rejected' | 'queued' | 'done' | null;
  cancelled: boolean;
  created_at: number; updated_at: number; moved_at: number | null;
  /** Planning; absent from a daemon from before it: a task in the backlog. */
  kind?: BoardKind; epic_id?: string; parent_id?: string; sprint_id?: string; rank?: number | null;
}

export type BoardKind = 'epic' | 'story' | 'task' | 'bug' | 'subtask';

/** A product's sprint, as `board.snapshot` lists it. */
export interface BoardSprint {
  id: string; project_id: string; seq: number; name: string; goal: string;
  state: 'planned' | 'active' | 'closed';
  start_at: number | null; end_at: number | null; done: number; total: number;
}

export interface BoardProject { id: string; key: string; name: string; slug: string; hidden: boolean }

export interface BoardSnapshot {
  rev: number;
  /** The computer the board lives on, which is not the one asked where that
   *  one relays. */
  home: string;
  you: BoardYou; admin: BoardPerson; people: BoardPerson[];
  projects: BoardProject[]; items: BoardItem[];
  /** Absent from a daemon from before planning. */
  sprints?: BoardSprint[];
}

/** The answer to a poll that changed nothing. */
export interface BoardSame { rev: number; same: true }

/** One thing that happened to an item. `data` is values, never a sentence. */
export interface BoardEvent { id: number | null; at: number | null; kind: string; who: string; data: Record<string, any> }

/** A person's request to put their prototype live, in their own words. */
export interface BoardRequest {
  ref: string; person: string; id: string; repo: string; branch: string; title: string;
  what_and_why: string; preview_note: string;
  state: BoardItem['request_state']; note: string; ticket: number | null;
  /** The request as it was read: an approval that carries it is refused when
   *  the request has changed since. Empty from a computer that does not say. */
  digest?: string;
}

export interface BoardItemDetail {
  item: BoardItem;
  summary: string;
  /** Legacy: an English title older builds wrote for its ticket. Nothing files with
   *  it; a ticket takes the item's own title. */
  ticket_title: string;
  agent: { goal: string; done_criteria: string[] } | null;
  question: { text: string; since: number | null } | null;
  request: BoardRequest | null;
  activity: BoardEvent[];
}

// ── resident agents (docs/RESIDENTS.md) ─────────────────────────────────────
// The web's `web/src/lib/protocol.ts` types of the same names, for the same
// requests: `resident.list`, `agent.presence`, `routine.list`, `agent.looks`.

/** What a resident agent is doing now, worst news first. */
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

export interface Resident {
  agent_id: string;
  home_chat_id: string | null;
  provider: string | null;
  account_id: string | null;
  /** What its routine runs start on, unless a routine names its own. */
  model?: string | null;
  effort?: string | null;
  proactivity: 'off' | 'low' | 'normal' | 'high';
  /** `"22:00-08:00"`, or null. */
  quiet_hours: string | null;
  paused: boolean;
  /** Deciding on its own routines, in the first run of its life. */
  settling?: boolean;
  /** How many routines are switched on. */
  routines: number;
  label?: string;
  description?: string;
  about_id?: string | null;
  /** The id of the look it is drawn as (`agent.looks`). */
  character?: string | null;
  /** The home chat's last line. */
  last?: string;
  presence?: Presence;
}

export interface Routine {
  id: string;
  agent_id: string;
  title: string;
  schedule: string;
  kind: 'check' | 'task';
  enabled: boolean;
  next_run_at: number | null;
  last_run_at: number | null;
  last_status: string | null;
  fail_streak: number;
  created_by: string | null;
  /** What holds it at its next time, and when it really runs. */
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

/** One look an agent can be drawn as: file names `/agent-art` serves. */
export interface AgentLook {
  id: string;
  label: string;
  posed: boolean;
  head: string;
  /** `face` always; `front`, `back`, `walk-front` where a posed look has them. */
  poses: Record<string, string>;
}
export interface AgentLooks { version: string; looks: AgentLook[] }
