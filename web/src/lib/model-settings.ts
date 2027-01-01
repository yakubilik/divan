import { PROVIDERS, type CliAccount, type Provider, type ProviderCatalog } from './protocol';

/** Every model a chat can be on: the list every client reads, and the older
 *  versions only a picker's More offers (`older_models`). */
export function modelRows(cat: ProviderCatalog | null | undefined): ProviderCatalog['models'] {
  return [...(cat?.models ?? []), ...(cat?.older_models ?? [])];
}

export function modelEfforts(cat: ProviderCatalog | null | undefined, model: string | null): string[] {
  return modelRows(cat).find((m) => m.id === model || m.model_id === model)?.efforts ?? cat?.efforts ?? [];
}

export function modelEffort(cat: ProviderCatalog | null | undefined, model: string | null,
                            selected: string | null | undefined): string | null {
  if (!cat) return selected ?? null;
  const efforts = modelEfforts(cat, model);
  if (selected && efforts.includes(selected)) return selected;
  const fallback = modelRows(cat).find((m) => m.id === model || m.model_id === model)?.default_effort;
  return fallback && efforts.includes(fallback) ? fallback
    : efforts.includes('high') ? 'high' : efforts[0] ?? null;
}

export function chatLimits(provider: string, turns: string, budget: string) {
  if (provider !== 'claude') return {};
  let max_turns: number | null = null;
  if (turns.trim()) {
    max_turns = Number(turns.trim());
    if (!Number.isInteger(max_turns) || max_turns <= 0) {
      throw new Error('Limits must be positive finite numbers; turns must be an integer.');
    }
  }
  let max_budget_usd: number | null = null;
  if (budget.trim()) {
    const raw = budget.trim().replace(/^\$/, '').trim().replace(',', '.');
    max_budget_usd = raw ? Number(raw) : NaN;
    if (!Number.isFinite(max_budget_usd) || max_budget_usd <= 0) {
      throw new Error('Limits must be positive finite numbers; turns must be an integer.');
    }
  }
  return { max_turns, max_budget_usd };
}

type Model = ProviderCatalog['models'][number];

/** One tool's models as a picker draws them: the tool's icon and name over its
 *  rows, then a More row while there are rows it does not show yet. */
export interface ModelGroup {
  provider: Provider;
  /** The newest model of each of the tool's strongest families, strongest
   *  first, and the chosen model where it is not one of them; once More is
   *  open, every model, the ranked ones in their order and the rest after. */
  shown: Model[];
  /** How many models More would add; none draws no More row. */
  more: number;
}

/** Every tool's models as groups, in the order the daemon ranked them
 *  (`ranked`, `top`): the panel and the phone draw the same groups from the
 *  same catalog. `open` are the tools whose More was pressed; `only` draws one
 *  tool, for a chat that stays on its own. A daemon that ranked nothing is
 *  shown from its first four. Given the computer's `accounts`, a tool none of
 *  them is signed in to is left out: picking its model cannot work (owner,
 *  8 Dec 2026: Codex's models were offered on a Mac with no Codex sign-in). */
export function modelGroups(catalog: Partial<Record<Provider, ProviderCatalog>> | null | undefined,
                            chosen: { provider: Provider; model: string | null } | null,
                            open: readonly Provider[] = [], only?: Provider,
                            accounts?: readonly CliAccount[]): ModelGroup[] {
  const out: ModelGroup[] = [];
  for (const provider of only ? [only] : PROVIDERS) {
    const pc = catalog?.[provider];
    if (!pc?.models.length) continue;
    const rows = modelRows(pc);
    const byId = (ids: string[] | undefined) =>
      (ids ?? []).map((id) => rows.find((m) => m.id === id)).filter((m): m is Model => !!m);
    const ranked = byId(pc.ranked);
    const all = [...ranked, ...rows.filter((m) => !ranked.includes(m))];
    let top = byId(pc.top);
    if (!top.length) top = pc.models.slice(0, 4);
    const mine = chosen?.provider === provider
      ? rows.find((m) => m.id === chosen.model || m.model_id === chosen.model) : undefined;
    if (mine && !top.includes(mine)) top = [...top, mine];
    const shown = open.includes(provider) ? all : top;
    out.push({ provider, shown, more: all.length - shown.length });
  }
  const offered = signedInTools(out.map((g) => g.provider), accounts, chosen?.provider);
  return out.filter((g) => offered.includes(g.provider));
}

/** Which of `tools` a picker offers, given the computer's `accounts`: the ones
 *  a sign-in is signed in to. The tool in use (`chosen`) stays, so a choice
 *  never vanishes from its own picker. Where no tool is signed in, or the
 *  sign-ins are not read yet, every tool stays: an empty picker would say less
 *  than a full one. The model pickers (`modelGroups`) and New chat's tool cards
 *  share it, so the two never disagree on what a tool needs to be offered. */
export function signedInTools(tools: readonly Provider[], accounts: readonly CliAccount[] | undefined,
                              chosen?: Provider | null): Provider[] {
  const usable = (p: Provider) => !!accounts?.some((a) => a.provider === p && a.logged_in);
  const any = tools.some(usable);
  return tools.filter((p) => !any || usable(p) || p === chosen);
}
