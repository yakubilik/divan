/** The head of a chat that does not exist yet.
 *
 *  New chat on the Chat place is an empty box, and the chat it opens is made
 *  only when the first words are sent (`lib/tell.ts`). Until then there was no
 *  head at all, so nothing said which model, sign-in or folder the chat would
 *  open on, and nothing could be changed without sending something first. This
 *  is the same one model button a chat has under its box (`ChatView`'s
 *  ChatControls), drawn from the computer's new-chat defaults; its list holds
 *  the agent, sign-in, model, effort, mode and folder, each a menu, and a
 *  choice made here is what the chat opens with when it is sent.
 *
 *  Controlled: the picks live with whoever sends, because they go into `tell`.
 */
import { useEffect, useMemo, useState } from 'react';
import { C } from '../lib/theme';
import { Icon, P, mono } from '../ui/kit';
import { useFleet } from '../lib/fleet';
import { defaultAgent, defaultAgentLabel, hostDefaults, usePrefs } from '../lib/prefs';
import { listAgents } from '../lib/actions';
import { toldDefaults, type ToldPicks } from '../lib/tell';
import { modelValue, readModel } from '../lib/compose';
import { fieldChip, fieldRows, type Field } from '../lib/fields';
import { tilde } from '../lib/format';
import { modelEffort } from '../lib/model-settings';
import type { Agent, Chat } from '../lib/protocol';
import { t } from '../lib/i18n';
import { useAnswered } from '../lib/first-pass';
import { ModelMenu } from './ModelGroups';

type Menu = Field | 'agent' | 'all';

export function DraftHead({ hostKey, picks, onPicks }: {
  hostKey: string;
  picks: ToldPicks;
  onPicks: (next: ToldPicks) => void;
}) {
  const slot = useFleet((s) => s.hosts[hostKey] ?? null);
  const prefs = usePrefs((s) => s.defaults);
  const [menu, setMenu] = useState<Menu | null>(null);
  const [query, setQuery] = useState('');
  const [agents, setAgents] = useState<Agent[] | null>(null);

  const base = useMemo(() => (slot ? toldDefaults(slot, prefs, hostKey, picks.provider) : null),
    [slot, prefs, hostKey, picks.provider]);

  const draft = base ? {
    provider: base.provider,
    model: picks.model ?? base.model ?? '',
    effort: modelEffort(slot?.catalog?.[base.provider], picks.model ?? base.model, picks.effort ?? base.effort),
    perm_mode: picks.perm_mode ?? base.perm_mode ?? '',
    cwd: picks.cwd ?? base.cwd ?? '',
    account_id: picks.account_id ?? base.account_id ?? '',
  } as Pick<Chat, 'provider' | 'cwd' | 'model' | 'effort' | 'perm_mode' | 'account_id'> : null;

  // The sign-ins are a slow question; the head needs them to name the account.
  useEffect(() => {
    if (slot?.status === 'online' && !slot.accounts.length && !slot.loading?.accounts) {
      useFleet.getState().refreshAccounts(hostKey).catch(() => {});
    }
  }, [hostKey, slot?.status]);

  // The figure beside each sign-in is asked for when the list is opened, and
  // the sign-ins when the Model menu is: a tool signed in since they were read
  // (on another device, or in a terminal) is offered when the answer lands,
  // and the menu already drawn stays until then.
  useEffect(() => {
    if (slot?.status !== 'online') return;
    if (menu === 'account_id') useFleet.getState().refreshLimits(hostKey).catch(() => {});
    if (menu === 'model') useFleet.getState().refreshAccounts(hostKey).catch(() => {});
  }, [menu, hostKey]);

  // Which agents exist depends on the sign-in, the folder and the tool.
  useEffect(() => {
    if (!draft || slot?.status !== 'online') { setAgents(null); return; }
    let alive = true;
    setAgents(null);
    listAgents(hostKey, draft.account_id || null, draft.cwd || undefined, draft.provider)
      .then((r: any) => { if (alive) setAgents((r?.agents ?? []).filter((a: Agent) => a.installed)); })
      .catch(() => { if (alive) setAgents([]); });
    return () => { alive = false; };
  }, [hostKey, draft?.account_id, draft?.cwd, draft?.provider, slot?.status]);

  // A menu closes on a press anywhere else, and on Escape.
  useEffect(() => {
    if (!menu) return;
    const away = (e: MouseEvent) => {
      if (!(e.target as HTMLElement | null)?.closest?.('[data-draft-menu]')) setMenu(null);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenu(null); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [menu]);

  // The button is drawn once what it and its list name is in — the models,
  // the sign-ins and their limits, and the agents those offer — and all at
  // once: drawn as each arrived, it grew and slid along under the person
  // reading it. Its line under the box is kept from the start, so nothing
  // around it moves.
  const named = useAnswered(['info', 'accounts', 'limits'], [hostKey],
    agents !== null || slot?.status !== 'online');

  if (!slot) return null;
  const name = slot.info?.name ?? slot.cfg?.name ?? hostKey;
  if (!draft || !named) {
    // Keyed apart from the button, so the button comes in as a node of its
    // own rather than this one grown leftwards into it.
    return <span key="pending" data-draft-head="" aria-busy="true" style={{ display: 'inline-flex', height: 26 }} />;
  }

  const src = {
    chat: draft, catalog: slot.catalog, projects: slot.projects ?? [], accounts: slot.accounts ?? [],
    limits: slot.limits, query, now: Date.now() / 1000,
  };
  // The agent a chat opens with when the chip is left alone: the one chosen
  // in Settings › New chat defaults, Hermes where none was.
  const usual = hostDefaults(prefs, hostKey).lastAgent;
  const hermes = defaultAgent(agents ?? [], usual);
  const agentLabel = picks.agent === undefined
    ? defaultAgentLabel(agents, usual, t('draftHeaNoAgent'))
    : picks.agent === null ? t('draftHeaNoAgent')
      : (agents?.find((a) => a.id === picks.agent)?.label ?? picks.agent);
  const set = (patch: ToldPicks) => { onPicks({ ...picks, ...patch }); setMenu(null); setQuery(''); };
  const toggle = (m: Menu) => { setMenu(menu === m ? null : m); setQuery(''); };
  const changed = Object.keys(picks).length > 0;

  const rowsFor = (field: Field) => fieldRows(field, src).map((r) => ({
    value: r.value, label: r.label, note: r.right,
  }));

  const pickModel = (value: string) => {
    const m = readModel(value);
    if (!m) return;
    // Another tool has its own sign-ins, efforts and permission modes: what was
    // picked for the old one does not carry over.
    if (m.provider !== draft.provider) {
      set({ provider: m.provider, model: m.model, account_id: undefined, effort: undefined,
        perm_mode: undefined, agent: undefined });
    } else set({ model: m.model });
  };

  // The list: one row per setting, each opening the options it always had.
  const rows: { m: Menu; label: string; value: string; title: string; warn?: boolean; monoValue?: boolean }[] = [
    { m: 'agent', label: t('chatDetaAgent'), value: agentLabel, title: t('chatDetaAgent') },
    { m: 'account_id', label: t('accountOptions'), value: fieldChip('account_id', src), title: t('draftHeaAccountThisChatWill') },
    { m: 'model', label: t('modelRow'), value: fieldChip('model', src) || t('draftHeaModel'), title: t('modelRow') },
    ...(draft.effort ? [{ m: 'effort' as Menu, label: t('effortRow'), value: draft.effort, title: t('effortRow') }] : []),
    { m: 'perm_mode', label: t('permRow'), value: draft.perm_mode, title: t('permRow'), warn: draft.perm_mode === 'bypass' },
    { m: 'cwd', label: t('draftHeaFolder'), value: draft.cwd ? fieldChip('cwd', src) : t('draftHeaFolder'), title: draft.cwd, monoValue: true },
  ];
  const options: Record<Exclude<Menu, 'all' | 'model'>, Parameters<typeof Options>[0]> = {
    agent: { label: t('agentsTab'), value: picks.agent === undefined ? (hermes?.id ?? '') : (picks.agent ?? ''),
      options: [...(agents ?? []).map((a) => ({ value: a.id, label: a.label || a.name })), { value: '', label: t('prefsNoAgent') }],
      empty: agents === null ? t('draftHeaReadingTheAgents') : t('draftHeaNoAgentInstalled'), onPick: (v) => set({ agent: v || null }) },
    account_id: { label: t('accounts'), value: draft.account_id ?? '', options: rowsFor('account_id'),
      empty: t('draftHeaNoSignInReported'), onPick: (v) => set({ account_id: v }) },
    effort: { label: t('effortRow'), value: draft.effort ?? '', options: rowsFor('effort'),
      empty: t('draftHeaNoEffortLevels'), onPick: (v) => set({ effort: v }) },
    perm_mode: { label: t('permRow'), value: draft.perm_mode, options: rowsFor('perm_mode'),
      empty: t('draftHeaNoPermissionModes'), onPick: (v) => set({ perm_mode: v }) },
    cwd: { label: t('shellFolders'), value: draft.cwd, options: rowsFor('cwd'),
      empty: query ? t('draftHeaNoFolderMatches') : t('draftHeaNoFoldersReportedYet'), onPick: (v) => set({ cwd: v }),
      search: { value: query, onChange: setQuery }, note: draft.cwd ? tilde(draft.cwd) : undefined },
  };

  // One button that says the model, as a chat's own row under its box does
  // (ChatView's ChatControls); everything else is in the list it opens.
  return (
    <span data-draft-menu="" data-draft-head=""
      style={{ position: 'relative', display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
      {changed && (
        <button type="button" onClick={() => { onPicks({}); setMenu(null); }}
          style={{ background: 'none', border: 'none', padding: 0, cursor: 'pointer', color: C.accent, fontSize: 12, whiteSpace: 'nowrap' }}>
          {t('draftHeaBackToDefaults')}
        </button>
      )}
      <button type="button" className="dv-chatsetting" data-chat-setting="model"
        title={t('draftHeaTheChatOpensWith', { name })}
        aria-expanded={menu !== null} onClick={() => { setMenu(menu ? null : 'all'); setQuery(''); }}
        style={{
          display: 'inline-flex', alignItems: 'center', gap: 3, height: 26, padding: '0 7px', margin: 0,
          borderRadius: 6, border: 'none', cursor: 'pointer', whiteSpace: 'nowrap',
          fontSize: 12.5, fontWeight: 600, color: C.text,
        }}>
        <span>{fieldChip('model', src) || t('draftHeaModel')}</span>
        <Icon path={P.chevronDown} size={12} color={C.mute} />
      </button>
      {menu === 'all' && (
        <div className="dv-menu" data-draft-settings="" style={{ top: 'auto', bottom: 'calc(100% + 8px)', left: 'auto', right: 0, minWidth: 280, zIndex: 40 }}>
          {rows.map((r) => (
            <button key={r.m} type="button" title={r.title} data-draft-field={r.m} onClick={() => toggle(r.m)}>
              <span style={{ color: C.mute }}>{r.label}</span>
              <span style={{ ...(r.monoValue ? mono : null), fontWeight: 600, color: r.warn ? C.warn : C.text,
                maxWidth: 170, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.value}</span>
            </button>
          ))}
        </div>
      )}
      {menu === 'model' ? (
        <ModelMenu catalog={slot.catalog} accounts={slot.accounts} value={modelValue(draft.provider, draft.model)}
          empty={t('draftHeaThisComputerHasNot')} onPick={pickModel} style={MENU_UP} />
      ) : menu !== null && menu !== 'all' && <Options {...options[menu]} />}
    </span>
  );
}

/** Where a setting's choices open: over the button, the box being under it. */
const MENU_UP: React.CSSProperties = {
  top: 'auto', bottom: 'calc(100% + 8px)', left: 'auto', right: 0, minWidth: 260,
  maxWidth: 'min(420px, calc(100vw - 32px))', zIndex: 40,
};

/** One setting's choices, over the button: the list of what it can be. */
function Options({ label, options, value, onPick, empty, search, note }: {
  label: string;
  options: { value: string; label: string; note?: string }[];
  value: string; onPick: (v: string) => void; empty: string;
  search?: { value: string; onChange: (v: string) => void };
  note?: string;
}) {
  return (
    <div role="menu" aria-label={label} className="dv-menu" style={MENU_UP}>
      {!!search && (
        <input autoFocus value={search.value} onChange={(e) => search.onChange(e.target.value)}
          placeholder={t('newChatSearchFolders')} aria-label={t('newChatSearchFolders')}
          style={{
            margin: '2px 2px 6px', height: 30, padding: '0 8px', borderRadius: 6, outline: 'none',
            background: C.surface2, border: `1px solid ${C.border}`, color: C.text, font: 'inherit', fontSize: 13,
          }} />
      )}
      {!!note && <p className="dv-meta" style={{ margin: 0, padding: '2px 10px 6px', ...mono }}>{note}</p>}
      {options.length ? options.map((o) => (
        <button key={o.value || '-'} type="button" role="menuitemradio" aria-checked={o.value === value}
          onClick={() => onPick(o.value)}>
          <span>{o.label}</span>
          {!!o.note && <span className="dv-meta">{o.note}</span>}
        </button>
      )) : <p className="dv-meta" style={{ margin: 0, padding: '8px 10px' }}>{empty}</p>}
    </div>
  );
}
