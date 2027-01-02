/** What a model picker lists: one group per tool, its icon and name over the
 *  newest model of each of its strongest families, strongest first, and a More
 *  row that opens the rest of that tool's models in the same order.
 *
 *  Every tool's every model in one list was a wall the owner had to read down
 *  (8 Dec 2026). The order is the daemon's (`modelGroups`), the same one the
 *  phone draws, so the two never disagree about which models come first. Each
 *  picker passes its own row, so a menu keeps its menu rows and a sheet its
 *  radios; this draws only what is common to them: the heads and More. */
import { useState, type CSSProperties, type ReactNode } from 'react';
import { modelValue, readModel } from '../lib/compose';
import { modelGroups, type ModelGroup } from '../lib/model-settings';
import { PROVIDERS, TOOL_NAMES, type Catalog, type CliAccount, type Provider } from '../lib/protocol';
import { T } from '../lib/theme';
import { mono } from '../ui/kit';
import { ProviderMark } from './ProviderMark';
import { t } from '../lib/i18n';

export type GroupModel = ModelGroup['shown'][number];

export function ModelGroups({ catalog, chosen, only, accounts, row }: {
  catalog: Partial<Catalog> | null | undefined;
  /** The model in use: kept in sight even where it is not one of the first. */
  chosen: { provider: Provider; model: string | null } | null;
  /** One tool only, for a chat that stays on its own. */
  only?: Provider;
  /** The computer's sign-ins: a tool none of them is signed in to is not offered. */
  accounts?: readonly CliAccount[];
  row: (provider: Provider, model: GroupModel) => ReactNode;
}) {
  const [open, setOpen] = useState<Provider[]>([]);
  return (
    <>
      {modelGroups(catalog, chosen, open, only, accounts).map((g, i) => (
        <div key={g.provider} role="group" aria-label={TOOL_NAMES[g.provider] ?? g.provider} data-model-group={g.provider}
          style={{ display: 'flex', flexDirection: 'column', borderTop: i ? `1px solid ${T.line}` : undefined,
                   marginTop: i ? 4 : 0, paddingTop: i ? 4 : 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 10px 4px',
                        fontSize: 12, fontWeight: 600, color: T.ink2 }}>
            <ProviderMark provider={g.provider} size={18} />
            <span>{TOOL_NAMES[g.provider] ?? g.provider}</span>
          </div>
          {g.shown.map((m) => row(g.provider, m))}
          {g.more > 0 && (
            <button type="button" data-model-more={g.provider}
              aria-label={`${t('modelsMore')}: ${TOOL_NAMES[g.provider] ?? g.provider}`}
              onClick={() => setOpen((o) => [...o, g.provider])}
              style={{ appearance: 'none', border: 0, background: 'transparent', font: 'inherit', fontSize: 13,
                       color: T.ink3, textAlign: 'left', width: '100%', minHeight: 34, padding: '7px 10px',
                       display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer' }}>
              <span style={{ flex: 1 }}>{t('modelsMore')}</span>
              <span style={{ ...mono, fontSize: 11 }}>+{g.more}</span>
            </button>
          )}
        </div>
      ))}
    </>
  );
}

/** …as the menu under the Composer's Model chip and a new chat's head, where
 *  a pick names its tool too: `provider/model` (`lib/compose.ts`). */
export function ModelMenu({ catalog, accounts, value, onPick, empty, style }: {
  catalog: Partial<Catalog> | null | undefined;
  accounts: readonly CliAccount[] | undefined;
  value: string | undefined;
  onPick: (value: string) => void;
  empty: string;
  style?: CSSProperties;
}) {
  const offered = PROVIDERS.some((p) => catalog?.[p]?.models.length);
  return (
    <div role="menu" aria-label={t('draftHeaModels')} className="dv-menu" data-model-menu=""
      style={{ maxHeight: 'min(640px, 72vh)', ...style }}>
      {offered ? (
        <ModelGroups catalog={catalog} accounts={accounts} chosen={readModel(value)} row={(provider, m) => {
          const v = modelValue(provider, m.id);
          return (
            <button key={v} type="button" role="menuitemradio" aria-checked={v === value} onClick={() => onPick(v)}>
              <span>{m.label || m.id}</span>
            </button>
          );
        }} />
      ) : <p className="dv-meta" style={{ margin: 0, padding: '8px 10px' }}>{empty}</p>}
    </div>
  );
}
