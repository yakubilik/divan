import { chatLimits, modelEffort, modelEfforts } from '../lib/model-settings';
import { useEffect, useMemo, useState } from 'react';
import { C, R } from '../lib/theme';
import { Btn, Dot, Icon, Label, P, Radio, Segment, Spinner, mono } from '../ui/kit';
import { Modal, ModalHead } from './Modal';
import { ProviderMark } from './Sidebar';
import { accountName } from './FieldSheet';
import { tilde } from '../lib/format';
import { useFleet } from '../lib/fleet';
import { defaultAgent, hostDefaults, newChatCwd, providerDefaults, resolveDefaults, usePrefs } from '../lib/prefs';
import { createChat, listAgents } from '../lib/actions';
import type { Agent, Chat, Provider } from '../lib/protocol';
import { t } from '../lib/i18n';

const listBox: React.CSSProperties = {
  background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.card,
  overflow: 'hidden', marginBottom: 20,
};

export function NewChat({ hostKey, initialCwd, groupId, initialAgent, onDone, onClose }: {
  hostKey: string;
  initialCwd?: string;
  /** Started from a group's own + : the chat is filed there. */
  groupId?: string;
  /** An agent's own card started this, so the dialog opens on that agent and on
   *  the account its definition was read from. */
  initialAgent?: { agent: Agent; accountId: string | null } | null;
  onDone: (chat: Chat) => void;
  onClose: () => void;
}) {
  const slot = useFleet((s) => s.hosts[hostKey]);
  const catalog = slot?.catalog ?? null;
  // What this computer's new chats were last left opening with — editable in
  // Settings → New chats, and written back below when this one starts.
  const defaults = usePrefs((s) => hostDefaults(s.defaults, hostKey));
  const setDefaults = usePrefs((s) => s.setDefaults);
  const setProviderDefaults = usePrefs((s) => s.setProviderDefaults);

  const [provider, setProvider] = useState<Provider>(defaults.provider);
  const [model, setModel] = useState<string | null>(null);
  const [effort, setEffort] = useState<string | null>(null);
  const [perm, setPerm] = useState<string | null>(null);
  /** '' is the computer's own sign-in, the way `chat.create` reads "no
   *  account_id". Null is "not decided yet", before the account list arrives. */
  const [account, setAccount] = useState<string | null>(
    initialAgent && defaults.provider === 'claude' ? (initialAgent.accountId ?? '') : null);
  /** Null is a plain chat; anything else is the `agent_id` chat.create carries. */
  const [agentId, setAgentId] = useState<string | null>(initialAgent?.agent.id ?? null);
  /** Whether anyone has picked an agent in this dialog. Until then the one the
   *  last chat used (Hermes the first time) is what the list opens on. */
  const [agentTouched, setAgentTouched] = useState(!!initialAgent);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentsLoading, setAgentsLoading] = useState(false);
  // Where the dialog was opened from wins (a group's or a folder's own +);
  // anywhere else it is the computer's default folder, the one the phone and
  // the command bar open new chats in too (`newChatCwd`).
  const [cwd, setCwd] = useState<string | null>(initialCwd ?? newChatCwd(slot?.info));
  const [query, setQuery] = useState('');
  const [advanced, setAdvanced] = useState(false);
  const [maxTurns, setMaxTurns] = useState('');
  const [budget, setBudget] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pc = catalog?.[provider] ?? null;

  // Every provider brings its own models, efforts and permission words, so the
  // choices below reset when the provider does rather than carrying over
  // something the other side has never heard of. A choice the new catalog still
  // knows is kept: a reconnect hands us a fresh catalog object mid-dialog, and
  // that must not quietly put the model back to the default under the user.
  useEffect(() => {
    const models = pc?.models ?? [];
    const perms = pc?.perm_modes ?? [];
    const d = resolveDefaults(providerDefaults(defaults, provider), pc);
    setModel((m) => (m && models.some((x) => x.id === m) ? m : d.model));
    const chosen = models.some((m) => m.id === model) ? model : d.model;
    setEffort((e) => modelEffort(pc, chosen, e ?? d.effort));
    setPerm((p) => (p && perms.includes(p) ? p : d.perm_mode));
  }, [provider, catalog]);

  const efforts = modelEfforts(pc, model);
  useEffect(() => {
    if (pc?.models.some((m) => m.id === model)) setEffort((e) => modelEffort(pc, model, e));
  }, [pc, model]);

  // Only sign-ins of this tool can run this chat, and only ones that are
  // actually signed in — plus the computer's own, which always counts.
  // …plus the one an agent was read from, lapsed sign-in or not: the definition
  // lives in that account's folder, and a chat opened on any other account is
  // told there is no such agent.
  const accounts = useMemo(
    () => (slot?.accounts ?? []).filter((a) => a.provider === provider
      && (a.logged_in || a.is_default || (!!initialAgent && a.id === initialAgent.accountId))),
    [slot?.accounts, provider, initialAgent?.accountId],
  );

  useEffect(() => {
    // Nothing to check against until the list has arrived; resolving early
    // would settle on the computer's account and never read the default.
    if (!accounts.length) return;
    const known = (id: string) => (id === ''
      ? accounts.some((a) => a.is_default)
      : accounts.some((a) => !a.is_default && a.id === id));
    setAccount((cur) => (cur !== null && known(cur)
      ? cur
      : resolveDefaults(providerDefaults(defaults, provider), pc, accounts).account_id));
  }, [provider, accounts]);

  /** What the chat will actually open on, before the list settles. */
  const accountId = account ?? providerDefaults(defaults, provider).account_id;

  // Which agents exist is a question for that computer: an account's folder
  // holds the ones installed under it, a project's folder holds its own — so
  // the list is asked for again whenever either of those changes.
  useEffect(() => {
    if (slot?.status !== 'online') { setAgents([]); return; }
    let alive = true;
    setAgentsLoading(true);
    setAgents([]);
    listAgents(hostKey, accountId || undefined, cwd ?? undefined, provider)
      .then((r: any) => { if (alive) setAgents(r?.agents ?? []); })
      .catch(() => { if (alive) setAgents([]); })
      .finally(() => { if (alive) setAgentsLoading(false); });
    return () => { alive = false; };
  }, [hostKey, provider, accountId, cwd, slot?.status]);

  /** Only what belongs in a chat: the built-in creator, and what was installed
   *  through the app. A computer's own set is other tools' workers rather than
   *  chat partners, and the Agents screen is where those are reached — but one
   *  handed to this dialog is kept whatever it is, because its own card asked. */
  const agentList = useMemo(() => {
    const list = agents.filter((a) => a.installed);
    const pick = provider === 'claude' ? initialAgent?.agent : undefined;
    return pick && !list.some((a) => a.id === pick.id) ? [pick, ...list] : list;
  }, [agents, initialAgent?.agent, provider]);

  const agent = agentList.find((a) => a.id === agentId) ?? null;

  // The list arrives after the dialog opens, so the remembered agent is applied
  // when it does — and only while nobody has chosen, so a click on "No agent"
  // is never undone by a list that finishes loading a moment later.
  useEffect(() => {
    if (agentTouched || agentsLoading || !agentList.length) return;
    // The one set in Settings or picked last, or Hermes where that agent is not
    // on this account. An explicit "No agent" stays one.
    const hit = defaultAgent(agentList, defaults.lastAgent);
    if (hit) setAgentId(hit.id);
  }, [agentList, agentsLoading, agentTouched]);

  const projects = slot?.projects ?? [];
  const recent = useMemo(() => {
    const seen = new Map<string, number>();
    for (const c of slot?.chats ?? []) {
      if (c.cwd) seen.set(c.cwd, Math.max(seen.get(c.cwd) ?? 0, c.updated_at));
    }
    return [...seen.entries()].sort((a, b) => b[1] - a[1]).slice(0, 4).map(([p]) => p);
  }, [slot?.chats]);

  const filtered = useMemo(() => {
    const q = query.trim().toLocaleLowerCase('tr');
    if (!q) return projects.filter((p) => !recent.includes(p.path));
    return projects.filter((p) =>
      p.name.toLocaleLowerCase('tr').includes(q) || p.path.toLocaleLowerCase('tr').includes(q));
  }, [projects, query, recent]);

  const start = async () => {
    if (!model || busy || agentsLoading) return;
    setBusy(true);
    setError(null);
    try {
      const chat = await createChat(hostKey, {
        provider, model, effort, perm_mode: perm ?? undefined,
        account_id: accountId || undefined,
        // An agent chat is named after the agent: "New chat" says nothing about
        // work that was handed to somebody.
        agent_id: agent ? agent.id : undefined,
        ...(agent ? { title: agent.label } : {}),
        cwd: cwd ?? undefined,
        group_id: groupId,
        ...chatLimits(provider, maxTurns, budget),
      });
      // Starting a chat is where these are chosen, so what was chosen here is
      // what the next one opens with. Settings shows and edits the same values.
      // An agent opened from its own card is not remembered: it belongs to
      // that one chat. One picked here is, so the next chat opens on it.
      // Not the folder: a folder picked here is for this chat, and the default
      // one is the computer's, set in Settings → New chats.
      setDefaults(hostKey, {
        provider,
        ...(agentTouched && !initialAgent ? { lastAgent: agent ? agent.id : null } : {}),
      });
      setProviderDefaults(hostKey, provider, {
        model, effort, perm_mode: perm, account_id: accountId,
      });
      onDone(chat);
    } catch (e: any) {
      setError(e?.message ?? t('newChatCouldNotOpenThe'));
      setBusy(false);
    }
  };

  const folderRow = (path: string, name: string, isGit: boolean) => (
    <button
      key={path} type="button" onClick={() => setCwd(path)}
      style={{
        display: 'flex', alignItems: 'center', gap: 10, width: '100%', height: 40,
        padding: '0 12px', borderRadius: R.btn, cursor: 'pointer', textAlign: 'left',
        background: cwd === path ? C.accentTint : 'transparent',
        border: `1px solid ${cwd === path ? C.accentRing : 'transparent'}`,
      }}
    >
      <Icon path={P.folder} size={14} color={cwd === path ? C.accentSoft : C.mute} />
      <span style={{
        ...mono, flex: 1, fontSize: 13, whiteSpace: 'nowrap',
        overflow: 'hidden', textOverflow: 'ellipsis',
      }}>{tilde(path)}</span>
      {isGit && <Icon path={P.branch} size={12} color={C.faint} />}
      <span style={{ fontSize: 12, color: C.faint }}>{name}</span>
      {cwd === path && <Icon path={P.check} size={14} color={C.ok} />}
    </button>
  );

  return (
    <Modal onClose={onClose} width={680}>
      <ModalHead
        title={agent ? t('newChatChatWith', { v1: agent.label || agent.name }) : t('newChat')}
        subtitle={<span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <Dot color={slot?.status === 'online' ? C.ok : C.faint} live={slot?.status === 'online'} size={5} />
          {t('newChatWillOpenOnIt', { v1: (slot?.info?.name ?? slot?.cfg.name ?? '—') })}
        </span>}
        onClose={onClose}
      />

      <div style={{ overflowY: 'auto', padding: 20 }}>
        <div style={{ display: 'flex', gap: 12, marginBottom: 20 }}>
          {(['claude', 'codex'] as Provider[]).map((p) => {
            const on = provider === p;
            const version = slot?.info?.versions?.[p];
            return (
              <button
                key={p} type="button"
                onClick={() => { setProvider(p); }}
                disabled={!catalog?.[p]}
                style={{
                  flex: 1, display: 'flex', alignItems: 'center', gap: 12, padding: '14px 16px',
                  borderRadius: R.card, cursor: catalog?.[p] ? 'pointer' : 'default',
                  textAlign: 'left',
                  background: on ? C.accentTint : C.bg,
                  border: `1px solid ${on ? C.accentRing : C.border}`,
                  // A tool that is not on that computer goes grey rather than
                  // faint: "not installed" is the one thing this tile has to
                  // say, and at half opacity it said it at 2:1. The colour is
                  // spelled out because a disabled <button> otherwise takes the
                  // browser's own disabled grey, which is in no palette.
                  color: catalog?.[p] ? C.text : C.mute,
                }}
              >
                <ProviderMark provider={p} />
                <span style={{ flex: 1, minWidth: 0 }}>
                  <span style={{ display: 'block', fontSize: 15, fontWeight: 600, textTransform: 'capitalize' }}>{p}</span>
                  <span style={{ display: 'block', fontSize: 12, color: C.mute, marginTop: 2 }}>
                    {version ? `${p === 'claude' ? 'Claude Code' : t('newChatCodexAppServer')} ${version}` : t('newChatNotInstalled')}
                  </span>
                </span>
                {on && <Icon path={P.check} size={16} color={C.ok} />}
              </button>
            );
          })}
        </div>

        {accounts.length > 1 && (
          <>
            <Label>{t('accountOptions')}</Label>
            <div style={listBox}>
              {accounts.map((a, i, arr) => {
                const value = a.is_default ? '' : a.id;
                return (
                  <Radio
                    key={a.id} label={accountName(a)}
                    hint={a.logged_in ? a.detail : t('fieldsNotSignedIn')}
                    on={accountId === value} last={i === arr.length - 1}
                    onPick={() => setAccount(value)}
                  />
                );
              })}
            </div>
          </>
        )}

        {(
          <>
            <Label>{t('chatDetaAgent')}</Label>
            <div style={{ ...listBox, maxHeight: 216, overflowY: 'auto' }}>
              <Radio
                label={t('prefsNoAgent')}
                hint={t('newChatAPlainChatWith')}
                on={!agentId} last={!agentList.length && !agentsLoading}
                onPick={() => { setAgentTouched(true); setAgentId(null); }}
              />
              {agentList.map((a, i, arr) => (
                <Radio
                  key={a.id}
                  label={`${a.glyph ? `${a.glyph}  ` : ''}${a.label || a.name}`}
                  hint={a.description || a.name}
                  right={a.scope === 'project' ? t('newChatProject') : undefined}
                  on={agentId === a.id} last={i === arr.length - 1}
                  onPick={() => { setAgentTouched(true); setAgentId(a.id); }}
                />
              ))}
              {agentsLoading && !agentList.length && (
                <div style={{
                  display: 'flex', alignItems: 'center', gap: 8,
                  padding: '10px 12px', fontSize: 13, color: C.mute,
                }}>
                  <Spinner size={13} />{' '}{t('newChatReadingAgents')}
                </div>
              )}
            </div>
          </>
        )}

        <Label>{t('modelRow')}</Label>
        <div style={listBox}>
          {(pc?.models ?? []).map((m, i, arr) => (
            <Radio
              key={m.id} label={m.label || m.id} hint={m.hint} right={m.id}
              on={model === m.id} last={i === arr.length - 1}
              onPick={() => setModel(m.id)}
            />
          ))}
          {!pc?.models.length && (
            <div style={{ padding: 16, fontSize: 13, color: C.mute }}>
              {t('newChatCouldNotFetchThe')}
            </div>
          )}
        </div>

        <div style={{ display: 'flex', gap: 16, marginBottom: 12 }}>
          <div style={{ flex: 1 }}>
            <Label>{t('effortRow')}</Label>
            {efforts.length
              ? <Segment value={effort} options={efforts} onChange={setEffort} />
              : <div style={{ fontSize: 13, color: C.mute }}>{t('newChatThisModelHasNo')}</div>}
          </div>
          <div style={{ flex: 1 }}>
            <Label>{t('permRow')}</Label>
            <Segment
              value={perm} options={pc?.perm_modes ?? []} onChange={setPerm}
              tone={(v) => (v === 'bypass' ? 'warn' : 'plain')}
            />
          </div>
        </div>

        {perm === 'bypass' && (
          <div style={{
            display: 'flex', gap: 8, alignItems: 'flex-start', padding: '10px 12px',
            borderRadius: R.btn, background: C.warnBg,
            border: `1px solid ${C.warnLine}`, marginBottom: 20,
          }}>
            <Icon path={P.warn} size={14} color={C.warn} />
            <span style={{ fontSize: 12, lineHeight: '18px', color: C.warn }}>
              {t('newChatBypassSkipsThePermission')}
            </span>
          </div>
        )}

        <Label>{t('newChatProjectFolder')}</Label>
        <div style={{
          display: 'flex', alignItems: 'center', gap: 8, height: 34, padding: '0 10px',
          background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.input, marginBottom: 8,
        }}>
          <Icon path={P.search} size={14} color={C.mute} />
          <input
            name="new-chat-folder" aria-label={t('newChatSearchFolders')}
            value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('fieldSheSearchFolders')}
            style={{ flex: 1, background: 'transparent', border: 'none', outline: 'none', fontSize: 13, color: C.text }}
          />
          <span style={{ fontSize: 11, color: C.faint }}>
            {query ? filtered.length : projects.length}{' '}{t('newChatFolders')}
          </span>
        </div>
        <div style={{ maxHeight: 176, overflowY: 'auto', marginBottom: 16 }}>
          {!query && recent.length > 0 && (
            <>
              <div style={{ fontSize: 11, color: C.mute, padding: '4px 12px' }}>{t('newChatRecent')}</div>
              {recent.map((p) => folderRow(p, p.split(/[/\\]/).pop() ?? '', false))}
              <div style={{ height: 8 }} />
            </>
          )}
          {filtered.map((p) => folderRow(p.path, p.name, p.is_git))}
          {!projects.length && (
            <div style={{ padding: 12, fontSize: 13, color: C.mute }}>{t('newChatTheFolderListIs')}</div>
          )}
        </div>

        {provider === 'claude' && <><button
          type="button" onClick={() => setAdvanced((a) => !a)}
          style={{
            display: 'flex', alignItems: 'center', gap: 6, background: 'transparent',
            border: 'none', cursor: 'pointer', padding: '4px 0', marginBottom: advanced ? 8 : 0,
          }}
        >
          <Icon path={advanced ? P.chevronDown : P.chevronRight} size={13} color={C.mute} />
          <span style={{ fontSize: 13, color: C.text2 }}>{t('newChatAdvanced')}</span>
          <span style={{ fontSize: 12, color: C.faint, marginLeft: 8 }}>{t('newChatCapsApplyToEach')}</span>
        </button>
        {advanced && (
          <div style={{ display: 'flex', gap: 12 }}>
            {[
              { label: 'max_turns', value: maxTurns, set: setMaxTurns, ph: t('unlimited') },
              { label: 'max_budget_usd', value: budget, set: setBudget, ph: t('unlimited') },
            ].map((f) => (
              <div key={f.label} style={{
                flex: 1, display: 'flex', alignItems: 'center', gap: 8, height: 38, padding: '0 12px',
                background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.input,
              }}>
                <span style={{ ...mono, fontSize: 13, color: C.mute, flex: 1 }}>{f.label}</span>
                <input
                  name={f.label}
                  value={f.value} onChange={(e) => f.set(e.target.value.replace(/[^0-9.]/g, ''))}
                  placeholder={f.ph} inputMode="decimal"
                  style={{
                    ...mono, width: 78, textAlign: 'right', background: 'transparent',
                    border: 'none', outline: 'none', fontSize: 13, color: C.text,
                  }}
                />
              </div>
            ))}
          </div>
        )}
        </>}
      </div>

      <div style={{
        display: 'flex', alignItems: 'center', gap: 12, padding: '12px 20px',
        borderTop: `1px solid ${C.border}`, flexShrink: 0,
      }}>
        <span style={{
          ...mono, fontSize: 12, color: error ? C.danger : C.mute, flex: 1, minWidth: 0,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>
          {error ?? [
            provider, agent ? agent.name : null, model, effort, perm,
            accountId ? accounts.find((a) => a.id === accountId)?.label : null,
            cwd ? tilde(cwd) : null,
          ].filter(Boolean).join(' · ')}
        </span>
        <Btn onClick={onClose}>{t('cancel')}</Btn>
        <Btn kind="primary" onClick={start} disabled={!model || busy}>
          {busy ? t('newChatOpening') : t('startChat')}
        </Btn>
      </div>
    </Modal>
  );
}
