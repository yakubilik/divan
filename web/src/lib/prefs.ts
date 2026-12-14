import { modelEffort, modelRows } from './model-settings';
import { create } from 'zustand';
import type { BoardFilter, BoardOrder, BoardProperty, BoardState } from './board';
import type { BoardTab, Zoom } from './plan';
import type { BoardKind, BoardPriority, CliAccount, Provider, ProviderCatalog } from './protocol';
import { t } from './i18n';

/** What a new chat opens with, per tool. Null means "whatever that computer
 *  offers first": a stored model, effort or permission word is only ever a
 *  preference, and a catalog that no longer lists it wins. */
export interface ProviderDefaults {
  model: string | null;
  effort: string | null;
  perm_mode: string | null;
  /** '' is a real answer — the computer's own sign-in, which `chat.create`
   *  takes as no account id at all. */
  account_id: string;
}

/** Defaults belong to a computer, not to this browser: models, accounts and
 *  folders are all things only that daemon can name. Keyed by `hostKey`. */
export interface Defaults {
  provider: Provider;
  /** No longer read for new chats: the folder they open in is the computer's
   *  (`newChatCwd`). A value left from before is handed to the computer once
   *  (`localCwdToAdopt`) and then cleared. */
  cwd: string | null;
  byProvider: Partial<Record<Provider, ProviderDefaults>>;
  /** Which sign-in the Agents screen reads from. Its own setting, because an
   *  agent lives in one account's folder and that decides which ones exist at
   *  all — the computer's own folder is usually the emptiest of the lot.
   *  `undefined` means never chosen; `''` is a real answer, the computer's own.
   *  Remembered per host, like everything else here: a choice that resets
   *  every time the screen is opened is not a choice. */
  agentAccountId?: string;
  /** The agent a new chat opens with: chosen in Settings › New chat defaults,
   *  or the one somebody last picked in the New chat dialog. `undefined` is
   *  never picked — a chat then opens on Hermes — and `null` is a real
   *  answer, "No agent", which must not be turned back into Hermes. Only a
   *  click writes it: a computer or account that simply has no such agent
   *  must not leave "No agent" behind as if it had been chosen. */
  lastAgent?: string | null;
}

const KEY = 'rac.defaults';

/** Shared constants, not fresh objects: components read these straight out of
 *  a zustand selector, where a new object every render is a re-render loop. */
export const NO_DEFAULTS: Defaults = { provider: 'claude', cwd: null, byProvider: {} };
export const NO_PROVIDER_DEFAULTS: ProviderDefaults = {
  model: null, effort: null, perm_mode: null, account_id: '',
};

function load<V>(key: string): Record<string, V> {
  try {
    const raw = localStorage.getItem(key);
    const d = raw ? JSON.parse(raw) : null;
    return d && typeof d === 'object' && !Array.isArray(d) ? d : {};
  } catch { return {}; }
}

/** How somebody reads one computer's board (`screens/Board.tsx`): which product,
 *  in columns or as a list, and what Filters and Display were set to. */
export interface BoardPrefs {
  project: string | null;
  layout: 'kanban' | 'list';
  filter: BoardFilter;
  order: BoardOrder;
  /** What a card leaves out. */
  hidden: BoardProperty[];
  /** The product's tab, the sprint the Board tab shows ('' is the active one,
   *  `*` every item), the roadmap's scale, and the meeting open. */
  tab: BoardTab;
  sprint: string;
  zoom: Zoom;
  meeting: string | null;
  /** How many columns the board had when this was written (`COLUMNS`); stored
   *  only, and absent from what `boardPrefs` returns. */
  columns?: number;
}

const BOARD_KEY = 'rac.board';

/** Before In review was a column of its own, a filter on In progress held what
 *  was being checked too. A filter stored then is read with In review added to
 *  it, once: `setBoard` writes a board down with this number, and from then on
 *  what is stored is what the person chose, so that unticking In review sticks. */
const COLUMNS = 5;

/** What is stored for a board, read back whole: a field an older panel never
 *  wrote, or one it wrote differently, is the board as it opens. */
export function boardPrefs(d: Partial<BoardPrefs> | undefined): BoardPrefs {
  const words = <V extends string>(v: unknown): V[] => (
    Array.isArray(v) ? v.filter((x): x is V => typeof x === 'string') : []);
  const f: Partial<BoardFilter> = d?.filter ?? {};
  const state = words<BoardState>(f.state);
  return {
    project: typeof d?.project === 'string' ? d.project : null,
    layout: d?.layout === 'list' ? 'list' : 'kanban',
    filter: {
      state: d?.columns === COLUMNS || !state.includes('in_progress') || state.includes('review') ? state : [...state, 'review'],
      assignee: words(f.assignee),
      priority: words<BoardPriority>(f.priority), labels: words(f.labels), kind: words<BoardKind>(f.kind),
    },
    order: d?.order === 'priority' || d?.order === 'updated' ? d.order : 'manual',
    hidden: words<BoardProperty>(d?.hidden),
    tab: (['summary', 'backlog', 'board', 'sprints', 'roadmap', 'meetings'] as const).find((x) => x === d?.tab) ?? 'board',
    sprint: typeof d?.sprint === 'string' ? d.sprint : '',
    zoom: d?.zoom === 'weeks' ? 'weeks' : 'months',
    meeting: typeof d?.meeting === 'string' ? d.meeting : null,
  };
}

interface PrefsState {
  defaults: Record<string, Defaults>;
  /** By computer, as it was stored: read it through `boardPrefs`. */
  boards: Record<string, Partial<BoardPrefs>>;
  setBoard: (key: string, patch: Partial<BoardPrefs>) => void;
  setDefaults: (key: string, patch: Partial<Defaults>) => void;
  setProviderDefaults: (key: string, provider: Provider, patch: Partial<ProviderDefaults>) => void;
}

export const usePrefs = create<PrefsState>((set, get) => ({
  defaults: load(KEY),
  boards: load(BOARD_KEY),

  setBoard: (key, patch) => {
    const was = get().boards[key];
    const own = !was || was.columns === COLUMNS ? was : { ...was, filter: boardPrefs(was).filter };
    const boards = { ...get().boards, [key]: { ...own, ...patch, columns: COLUMNS } };
    set({ boards });
    try { localStorage.setItem(BOARD_KEY, JSON.stringify(boards)); } catch { /* private mode */ }
  },

  setDefaults: (key, patch) => {
    const defaults = {
      ...get().defaults,
      [key]: { ...NO_DEFAULTS, ...(get().defaults[key] ?? {}), ...patch },
    };
    set({ defaults });
    try { localStorage.setItem(KEY, JSON.stringify(defaults)); } catch { /* private mode */ }
  },

  setProviderDefaults: (key, provider, patch) => {
    const host = get().defaults[key] ?? NO_DEFAULTS;
    const current = host.byProvider[provider] ?? NO_PROVIDER_DEFAULTS;
    get().setDefaults(key, {
      byProvider: { ...host.byProvider, [provider]: { ...current, ...patch } },
    });
  },
}));

/** The defaults stored for one computer — `NO_DEFAULTS` until it has any. */
export function hostDefaults(defaults: Record<string, Defaults>, key: string): Defaults {
  return defaults[key] ?? NO_DEFAULTS;
}

export function providerDefaults(d: Defaults, provider: Provider): ProviderDefaults {
  return d.byProvider[provider] ?? NO_PROVIDER_DEFAULTS;
}

/** The agent a new chat opens with, out of the ones that computer has under
 *  that sign-in: the one chosen, Hermes where none was — or where the chosen
 *  one is not there — and nobody where "No agent" was the answer. The command
 *  bar, the empty chat's head, the New chat dialog and Settings all ask here,
 *  or Settings would be describing a chat nobody is about to open. */
export function defaultAgent<A extends { id: string; name: string }>(
  agents: A[], chosen: string | null | undefined,
): A | null {
  if (chosen === null) return null;
  const named = (w: string) => agents.find((a) => a.id === w || a.name === w);
  return (chosen ? named(chosen) : undefined) ?? named('hermes') ?? null;
}

/** …and what its chip says before that list has been read. */
export function defaultAgentLabel<A extends { id: string; name: string; label?: string }>(
  agents: A[] | null, chosen: string | null | undefined, none = t('prefsNoAgent'),
): string {
  if (chosen === null) return none;
  if (!agents) return !chosen || chosen.split(':').pop() === 'hermes' ? 'Hermes' : '…';
  const a = defaultAgent(agents, chosen);
  return a ? (a.label || a.name) : none;
}

/** What a new chat would actually open with, for one tool on one computer: the
 *  stored default where the catalog still lists it, the tool's own first answer
 *  where it does not. New chat and Settings resolve it the same way, or
 *  Settings would be describing a chat nobody is about to open. */
export function resolveDefaults(
  pd: ProviderDefaults, pc: ProviderCatalog | null, accounts: CliAccount[] = [],
) {
  const models = modelRows(pc);
  const perms = pc?.perm_modes ?? [];
  const pick = (stored: string | null, known: string[], fallback: string | null) =>
    (stored && known.includes(stored) ? stored : fallback);
  const model = pick(pd.model, models.map((m) => m.id), models[0]?.id ?? null);
  return {
    model,
    effort: modelEffort(pc, model, pd.effort),
    // The computer's declared default first — `bypass`, for both tools — and
    // the stored word only for a daemon old enough to declare none. A stored
    // word that won had turned one `ask` into every chat after it.
    perm_mode: pc?.default_perm_mode && perms.includes(pc.default_perm_mode)
      ? pc.default_perm_mode : pick(pd.perm_mode, perms, perms[0] ?? null),
    // An account this computer no longer has falls back to its own sign-in,
    // never to whichever other account happens to be there.
    account_id: accounts.some((a) => !a.is_default && a.id === pd.account_id) ? pd.account_id : '',
  };
}

/** The folder a new chat opens in on this computer when nothing more specific
 *  was chosen — no product page, no folder picked. The computer decides it
 *  (`host.info.default_cwd`, set from either client's settings) and the phone
 *  reads the same field, so "New chat" opens in one place from both. A daemon
 *  too old to say gets its first root, which is what it would use itself. */
export function newChatCwd(
  info: { default_cwd?: string | null; roots?: string[] } | null | undefined,
): string | null {
  return info?.default_cwd || info?.roots?.[0] || null;
}

/** The folder this browser used to remember for new chats, to hand to the
 *  computer once: while the default lived here, this was where the panel's
 *  new chats opened, and it is what that computer's default should become.
 *  Only where the computer can take one and nobody has set one there yet; null
 *  when there is nothing to hand over. */
export function localCwdToAdopt(
  info: { default_cwd?: string | null; default_cwd_chosen?: boolean } | null | undefined,
  local: string | null | undefined,
): string | null {
  if (!local || !info || info.default_cwd === undefined || info.default_cwd_chosen) return null;
  return local;
}
