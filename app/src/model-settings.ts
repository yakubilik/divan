import type { ProviderCatalog } from './protocol';

export function modelEfforts(cat: ProviderCatalog | null | undefined, model: string | null): string[] {
  return cat?.models.find((m) => m.id === model || m.model_id === model)?.efforts ?? cat?.efforts ?? [];
}

export function modelEffort(cat: ProviderCatalog | null | undefined, model: string | null,
                            selected: string | null | undefined): string | null {
  if (!cat) return selected ?? null;
  const efforts = modelEfforts(cat, model);
  if (selected && efforts.includes(selected)) return selected;
  const fallback = cat?.models.find((m) => m.id === model || m.model_id === model)?.default_effort;
  return fallback && efforts.includes(fallback) ? fallback
    : efforts.includes('high') ? 'high' : efforts[0] ?? null;
}

export function chatLimits(provider: string, turns: string, budget: string) {
  return provider === 'claude' ? {
    max_turns: turns.trim() ? Number(turns) : null,
    max_budget_usd: budget.trim() ? Number(budget.replace('$', '')) : null,
  } : {};
}
