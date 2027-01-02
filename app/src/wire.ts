/** Wire types for the Divan daemon (`docs/PROTOCOL.md`).
 *
 *  Kept byte for byte identical in `app/src/wire.ts` and `web/src/lib/wire.ts`,
 *  re-exported by both `protocol.ts` files and held equal by a check. Where an
 *  older daemon or one client omits a field, that field is optional. */

export type Provider = 'claude' | 'codex' | 'gemini';
/** Every tool, in the order the daemon lists them. */
export const PROVIDERS: Provider[] = ['claude', 'codex', 'gemini'];
/** A tool's name as a person reads it. */
export const TOOL_NAMES: Record<Provider, string> = { claude: 'Claude', codex: 'Codex', gemini: 'Gemini' };
export type ChatStatus = 'idle' | 'running' | 'awaiting_approval';

/** The glyph and colour a chat that runs as an agent wears instead of its
 *  tool's icon; `chat.list` carries one per agent id as `agent_marks`. */
export type AgentMark = { glyph: string; color: string; label: string; image?: string };

/** The picture of the product a chat is filed under, worn instead of its
 *  tool's icon; `chat.list` carries one per project id as `project_marks`. */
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
  /** The product this chat is filed under, by that computer's id for it, and
   *  the name handed out beside it. Absent from an older daemon. */
  project_id?: string | null;
  project?: string | null;
  /** 1 once a person has put the chat under a product (or Daily) by hand. */
  project_set?: number;
  /** What filed it: `'work'`, its agent's tool calls; `'folder'`, only the
   *  folder it was opened in, which no list counts as its product. */
  project_by?: 'work' | 'folder' | null;
  /** 1 to keep this chat on `account_id` even while the account pool is on. */
  pool_pinned?: number;
  /** One-line work summary and completed lines (`done_times` per line). */
  task?: string | null;
  done?: string | null;
  done_times?: number[] | null;
  /** When a turn last ended here, whether it failed, when somebody last looked
   *  (`chat.seen`), and what the chat left running in the background. */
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
  /** Every chat in the database, archived or not, and their summed cost. */
  total_chats?: number; total_cost_usd?: number;
  versions: { claude: string | null; codex: string | null; gemini?: string | null };
  roots: string[];
  /** The folder a new chat opens in when nothing more specific was chosen. */
  default_cwd?: string;
  /** Whether somebody set that folder in settings; false is the first root. */
  default_cwd_chosen?: boolean;
  /** Hours a chat may be quiet before it is archived; 0 is off. */
  auto_archive_h?: number;
  /** What the person is called (`config.toml` `owner_name`). */
  owner_name?: string;
  /** Where this computer answers `board.*` from: its own board or a relay. */
  board?: 'home' | 'relay';
  /** The language a client opens in when its person picked none. */
  default_lang?: 'en' | 'tr' | null;
  transcription?: boolean;
  /** True when the computer answers `/talk` (`docs/TALK.md`). */
  talk?: boolean;
  /** Whether this computer answers `term.*` (`terminal` in `config.toml`). */
  terminal?: boolean;
  /** The commit and derived release version this computer is running. */
  revision?: Revision | null;
  release?: Release | null;
  started_at?: number;
  restarts?: number;
  last_update?: LastUpdate | null;
  update?: {
    behind: number; ahead: number; auto: boolean; repo: boolean;
    error?: string | null; checked_at?: number | null;
    web?: PanelBuild | null; latest?: string | null;
  };
}

export interface Release {
  version: string | null;
  tag: string | null;
  distance: number | null;
  dirty: boolean;
  commit: string | null;
}

export interface LastUpdate {
  at: number;
  from: string | null;
  to?: string | null;
  version?: string | null;
  subject?: string | null;
  pulled?: boolean;
  web?: boolean;
  upgraded?: string[];
  error?: string | null;
}

export interface Revision {
  repo: boolean;
  commit?: string; sha?: string; committed_at?: string; subject?: string;
  branch?: string; dirty?: boolean; dirty_files?: number;
  error?: string;
}

export interface PanelBuild {
  built: boolean;
  stale: boolean | null;
  npm: boolean;
  sha?: string | null;
  built_at?: number | null;
  reason?: string | null;
}

export interface UpdateStatus {
  repo: boolean;
  auto: boolean;
  behind: number;
  ahead: number;
  busy: boolean;
  error?: string | null;
  checked_at?: number | null;
  local?: Revision | null;
  running?: Revision | null;
  restart_pending?: boolean;
  remote?: { commit?: string; committed_at?: string; subject?: string } | null;
  web?: PanelBuild | null;
  release?: Release | null;
  latest?: string | null;
  last_update?: LastUpdate | null;
  blockers?: string[];
}

export interface PendingWork { chat_id: string; busy: boolean; queued: number }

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
  ranked?: string[];
  top?: string[];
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
  /** Local-network address and explicit consent to use it on the phone. */
  lan?: string | null;
  lanTrusted?: boolean;
  /** Link-door pairing details (`docs/LINK.md`). */
  link?: { fp: string; addrs: string[]; relay?: string | null; tunnel?: string | null } | null;
  /** Shared machine directory peer reached through a gateway (`fleet.list`). */
  via?: string;
  addr?: string;
}

export interface DirectoryPeer {
  id: string; name: string; host: string; port: number; addr: string; owner?: string | null;
}

export interface ProviderDefaults { model: string; effort: string | null; perm_mode: string; account_id?: string | null }
export interface Defaults {
  provider: Provider; model: string; effort: string; perm_mode: string; cwd: string | null;
  byProvider?: Partial<Record<Provider, ProviderDefaults>>;
  agentAccountId?: string | null;
  lastAgent?: string | null;
}

export interface TicketReport {
  id: number; title: string; status: string;
  summary: string; verdict: string; verdict_summary: string;
  files: { path: string; name: string; size: number; cut: boolean; text: string }[];
}

export interface QueueNotice {
  id: number; ticket: number | null; ts: number; kind: string;
  headline: string; body: string; title: string; status: string; project: string | null;
  chat?: string | null;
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
  about_id?: string | null;
  color: string;
  glyph: string;
  model: string | null;
  scope: 'project' | 'user' | 'builtin';
  family?: string | null;
  installed?: boolean;
  shared?: boolean;
  path: string;
}

export interface LimitWindow {
  window: string;
  status: 'allowed' | 'allowed_warning' | 'rejected';
  utilization: number | null;
  resets_at: number | null;
  overage_status?: string | null;
  overage_resets_at?: number | null;
  overage_disabled_reason?: string | null;
  is_using_overage?: boolean;
  at?: number;
}

export interface LimitsEvent extends LimitWindow {
  account_id?: string;
  provider?: Provider;
  windows?: LimitWindow[];
  windows_complete?: boolean;
}

export interface PoolSettings {
  enabled: boolean;
  threshold: number;
  thresholds: Record<string, number>;
  use_overage: 'account' | 'never';
  overage_by_account: Record<string, 'account' | 'never'>;
  reserve: number;
  order: Record<string, string[]>;
  max_hops: number;
}

export interface PoolAccount {
  account_id: string;
  provider: Provider;
  label: string;
  blocked: boolean;
  window: string | null;
  until: number | null;
  utilization: number | null;
  on_overage: boolean;
  spending: boolean;
  step: number | null;
  margin: number;
  strict: boolean;
  unknown: boolean;
}

export interface PoolView { settings: PoolSettings; accounts: PoolAccount[] }

export interface CliAccount {
  has_key?: boolean;
  id: string;
  provider: Provider;
  label: string;
  logged_in: boolean;
  detail: string;
  is_default: boolean;
  plan?: string;
  imported?: boolean;
  expires_at?: number | null;
  shared_with?: string[];
}

export interface AccountSharing {
  people: string[];
}

export interface AccountList {
  accounts?: CliAccount[];
  sharing?: AccountSharing | null;
}

export interface ShareResult {
  account?: CliAccount;
  failed?: Record<string, string>;
}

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

export interface LoginPrompt {
  account_id: string;
  provider: Provider;
  url: string | null;
  url_host: string | null;
  code: string | null;
  needs_code: boolean;
  expires_at: number;
  verify?: boolean;
  mail?: boolean;
  email?: string | null;
  mail_error?: string | null;
  finishing?: boolean;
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

// ── the ustabasi ticket queue & run telemetry ────────────────────────────────

export type TicketStatus = 'queued' | 'running' | 'done' | 'blocked' | 'failed' | 'cancelled';

export interface TicketCriterion { criterion: string; status: string; detail?: string }

export interface TicketStep {
  stage: string;
  round: number;
  at: number;
  ended_at?: number | null;
  outcome?: string | null;
  pid?: number;
  model?: string | null;
  account?: string | null;
  engine?: string | null;
  note?: string;
}

export interface TicketVerdict { verdict?: string; findings?: TicketCriterion[] }
export interface TicketNote { ts: number; from: string; text: string }
export interface TicketEvent { ts: number; kind: string; msg: string }

export interface Ticket {
  id: number;
  title: string;
  status: TicketStatus;
  stage: string;
  round: number;
  repo: string;
  project: string | null;
  branch: string | null;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  round_started_at: number | null;
  finished_at: number | null;
  git: { commits: number; subject: string } | null;
  goal: string;
  done_criteria: string[];
  verify_cmd?: string;
  escalation: string;
  ask?: string;
  held?: boolean;
  verdict: TicketVerdict | null;
  notes: TicketNote[];
  note_count: number;
  last_event: TicketEvent | null;
  merged?: string | null;
  priority?: number | null;
  steps?: TicketStep[];
  merges?: boolean;
  comparison?: boolean;
}

export interface UstabasiSnapshot {
  available: boolean;
  tickets: Ticket[];
  queue: { last_tick?: number | null; paused_until?: number | null };
}

export interface UsageTokens {
  input: number;
  output: number;
  cache_read: number;
  cache_write: number;
}

export interface UsageRun {
  run: string;
  stage: string;
  round: number;
  started_at: number;
  ended_at: number | null;
  live: boolean;
  model: boolean;
  engine?: string | null;
  model_name?: string | null;
  tokens: UsageTokens | null;
  cost_usd: number | null;
}

export interface TicketUsage {
  runs: UsageRun[];
  active_seconds: number;
  tokens: UsageTokens | null;
  cost_usd: number | null;
  cost_basis: 'estimate' | 'api' | 'mixed' | null;
  unreported: number;
}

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
  reason: string;
  run?: string;
  events: RunEvent[];
  cursor: string | null;
  reset?: boolean;
  live: boolean;
  caught_up: boolean;
  size?: number;
  shots?: { path: string; name: string; at: number; size: number }[];
}

// ── the Divan board ──────────────────────────────────────────────────────────

export type DivanColumn = 'ice_box' | 'queued' | 'in_progress' | 'review' | 'done';

export type DivanExecutor = 'coding_agent' | 'branch_agent' | 'assistant' | 'human';

export type AgentStatus = 'queued' | 'running' | 'asking' | 'blocked' | 'failed'
                        | 'verified' | 'cancelled';

export interface DivanBranch {
  id: string; kind: string; name: string;
  summary: string;
  summary_at: number | null;
  cards: Partial<Record<DivanColumn, number>>;
  open: number;
}

export type DivanOpenState = 'blocked' | 'waiting' | 'todo' | 'done';

export interface DivanComment {
  at: number;
  who: string;
  text: string;
}

export interface DivanOpenItem {
  id: string;
  project_id: string;
  title: string;
  body: string;
  state: DivanOpenState;
  owner: string;
  area: string;
  sort: number;
  comments: DivanComment[];
  created_at: number;
  updated_at: number;
  closed_at: number | null;
}

export interface DivanMilestone {
  id: string;
  at: number;
  title: string;
  note: string;
  kind: string;
}

export interface DivanProject {
  id: string; name: string; slug: string; summary: string;
  plane?: string;
  kind?: string;
  started_at?: number | null;
  stage?: string;
  repos: string[];
  sort: number; archived: boolean; created_at: number; updated_at: number;
  hidden?: boolean;
  admins_only?: boolean;
  company?: boolean;
  branches: DivanBranch[];
  counts: Partial<Record<DivanColumn, number>>;
  running: number;
  waiting: number;
  summary_line: string;
  milestones?: DivanMilestone[];
  open_items?: DivanOpenItem[];
}

export interface DivanCard {
  id: string; project_id: string; branch_id: string; branch: string;
  column: DivanColumn; position: number;
  title: string; summary: string;
  executor: DivanExecutor | null;
  machine: string | null;
  repo: string | null;
  ustabasi_id: number | null;
  agent_status: AgentStatus | null;
  agent_status_at: number | null;
  agent_detail: string;
  created_at: number; updated_at: number; moved_at: number | null;
}

export interface DivanAgentFace {
  goal: string;
  done_criteria: string[];
  verify_cmd: string;
  constraints: string[];
  paths: string[];
  notes: string;
}

export type DivanBrief = DivanAgentFace;

export interface DivanCardFull extends DivanCard {
  agent?: DivanAgentFace;
}

export interface DivanCardDetail {
  card: DivanCardFull;
  project: DivanProject | null;
  ticket: Ticket | null;
  run: RunPage | null;
  usage?: TicketUsage | null;
}

export interface DivanCardGet {
  card: DivanCardFull;
  project: DivanProject | null;
  ticket: Ticket | null;
  run: unknown;
  usage?: TicketUsage | null;
}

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

export interface DivanQuota {
  enabled: boolean;
  accounts: number;
  blocked: number;
  spent: boolean;
  left: number | null;
  resets_at: number | null;
  unknown: boolean;
  weekly?: { account: string; used: number; resets_at: number | null; at: number | null } | null;
}

export interface RepoActivity {
  at: number | null;
  week: number;
  today: number;
}

export interface DivanSnapshot {
  machine: string;
  plane?: string;
  door?: boolean;
  os?: string;
  os_version?: string;
  daemon_version?: string;
  at: number;
  projects: DivanProject[];
  cards: DivanCard[];
  unfiled?: DivanCard[];
  unfiled_project_id?: string;
  agents: DivanAgent[];
  quota: DivanQuota | null;
  activity?: Record<string, RepoActivity>;
  queue: { available?: boolean; last_tick?: number | null; paused_until?: number | null };
}

// ── resident agents (`docs/RESIDENTS.md`) ────────────────────────────────────

export type PresenceState = 'paused' | 'needs_you' | 'thinking' | 'working' | 'failed' | 'news' | 'resting' | 'idle';

export interface Presence {
  agent_id: string;
  state: PresenceState;
  detail: string;
  since: number | null;
  home_chat_id: string | null;
  step?: string;
}

export interface AgentLook {
  id: string;
  label: string;
  posed: boolean;
  head: string;
  poses: Record<string, string>;
}
export interface AgentLooks { version: string; looks: AgentLook[] }

export interface Resident {
  agent_id: string;
  home_chat_id: string | null;
  provider: string | null;
  account_id: string | null;
  proactivity: 'off' | 'low' | 'normal' | 'high';
  quiet_hours: string | null;
  paused: boolean;
  model?: string | null;
  effort?: string | null;
  settling?: boolean;
  routines: number;
  label?: string;
  description?: string;
  about_id?: string | null;
  character?: string | null;
  color?: string | null;
  last?: string;
  presence?: Presence;
}

export interface Routine {
  id: string;
  agent_id: string;
  title: string;
  prompt?: string;
  schedule: string;
  kind: 'check' | 'task';
  model?: string | null;
  cwd?: string | null;
  enabled: boolean;
  next_run_at: number | null;
  last_run_at: number | null;
  last_status: string | null;
  fail_streak: number;
  created_by: string | null;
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

// ── the company board (`board.*`, `docs/PROTOCOL.md`) ────────────────────────

export interface BoardPerson { key: string; name: string }
export interface BoardYou extends BoardPerson { admin: boolean }
export interface BoardProject { id: string; key: string; name: string; slug: string; hidden: boolean }
export type BoardPriority = 'urgent' | 'high' | 'medium' | 'low' | 'none';
export type BoardAssignee = { kind: 'agent' } | { kind: 'person'; key: string; name: string } | null;
export type BoardKind = 'epic' | 'story' | 'task' | 'bug' | 'subtask';

export interface BoardItem {
  id: string;
  ref: string;
  seq: number;
  project_id: string;
  title: string;
  column: DivanColumn;
  position: number;
  priority: BoardPriority;
  labels: string[];
  assignee: BoardAssignee;
  created_by: string;
  status: AgentStatus | null;
  ticket: number | null;
  asking: boolean;
  waiting_approval: boolean;
  request_state: string | null;
  cancelled: boolean;
  created_at: number;
  updated_at: number;
  moved_at: number | null;
  kind?: BoardKind;
  epic_id?: string;
  parent_id?: string;
  sprint_id?: string;
  rank?: number | null;
  start_at?: number | null;
  due_at?: number | null;
  progress?: { done: number; total: number };
}

export interface BoardSprint {
  id: string;
  project_id: string;
  seq: number;
  name: string;
  goal: string;
  state: 'planned' | 'active' | 'closed';
  start_at: number | null;
  end_at: number | null;
  done: number;
  doing?: number;
  total: number;
  carried?: number | null;
  started_at?: number | null;
  closed_at?: number | null;
}

export interface BoardMeetingPoint { id: string; text: string; done: boolean; who: string }
export interface BoardMeetingDecision { id: string; text: string; item_id: string }

export interface BoardMeeting {
  id: string; project_id: string; title: string; at: number | null; sprint_id: string;
  attendees: string[]; points: BoardMeetingPoint[]; decisions: BoardMeetingDecision[];
  created_by: string; created_at: number; updated_at: number;
}

export interface BoardOpenItem {
  id: string; project_id: string; title: string; state: 'blocked' | 'waiting' | 'todo'; owner: string;
}

export interface BoardSnapshot {
  rev: number;
  home: string;
  you: BoardYou;
  admin: BoardPerson;
  people: BoardPerson[];
  projects: BoardProject[];
  items: BoardItem[];
  sprints?: BoardSprint[];
  meetings?: BoardMeeting[];
  open_items?: BoardOpenItem[];
}

export interface BoardSame { rev: number; same: true }
export type BoardAnswer = BoardSnapshot | BoardSame;

export interface BoardEvent { id: number | null; at: number | null; kind: string; who: string; data: Record<string, any> }

export interface BoardRequest {
  ref: string; person: string; id: string; repo: string; branch: string; title: string;
  what_and_why: string; preview_note: string;
  state: string | null; note: string; ticket: number | null;
  digest?: string;
}

export interface BoardItemDetail {
  item: BoardItem;
  summary: string;
  ticket_title: string;
  agent: { goal: string; done_criteria: string[] } | null;
  question: { text: string; since: number | null } | null;
  request: BoardRequest | null;
  activity: BoardEvent[];
}

export interface BoardChange {
  ticket_title?: string;
  assignee?: { kind: 'agent' } | { kind: 'person'; key?: string };
  priority?: BoardPriority;
  labels?: string[];
  kind?: BoardKind; epic_id?: string; parent_id?: string; sprint_id?: string;
  start_at?: string | number | null; due_at?: string | number | null;
}

export interface BoardDraft {
  project_id: string;
  title: string;
  summary?: string;
  ticket_title?: string;
  assignee?: { kind: 'agent' } | { kind: 'person'; key?: string };
  priority?: BoardPriority;
  labels?: string[];
  column?: DivanColumn;
  kind?: BoardKind; epic_id?: string; sprint_id?: string;
}
