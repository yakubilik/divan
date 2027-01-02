/** Settings: three sections — General, Computers, Accounts (settings redesign,
 *  8 Dec 2026).
 *
 *  General is what a new chat opens with beside what is this browser's (theme,
 *  language, dictation). Computers is one card a computer: the one the panel
 *  manages carries its default folder, how long a quiet chat waits before it is
 *  archived, the folders an agent may open, the tools installed on it and the
 *  devices paired with it, over one mono line of what it is; every card has its
 *  Screen and Use this machine. Accounts is the sign-ins by tool, with the pool
 *  and moving a sign-in under `more`, and what is left of the plan beside the
 *  title. The seven sections this page had before (Computers, Accounts, New
 *  chat defaults, Tools, Appearance, Security, About) fold into these, and
 *  their ids still open the one that holds them (`sectionOf`).
 *
 *  TODO(daemon): the reference draws "Faster at home" (a direct Wi-Fi link) on
 *  a computer's card; the protocol has no such setting, so it is left off
 *  rather than faked.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { SIZE, T, toneColours, useTheme, type Tone } from '../lib/theme';
import { P, Spinner, mono } from '../ui/kit';
import {
  Button, Card, Choice, Row, Select, SidePanel,
  StatusDot, Tag, type PanelItem,
} from '../ui/divan';
import { Modal, ModalHead } from '../components/Modal';
import { LoginSheet } from './LoginSheet';
import {
  accountName, Aside, Column, Columns, Confirm, err, Field, Group, Mark, PageHead, Quiet, Setting,
} from './PrefsParts';
import { PhonePairDialog } from '../components/PhonePair';
import { ProviderMark } from '../components/Sidebar';
import { Pool } from './Pool';
import { hostAddr, hostDetail, hostName, removeWords, removedWords, useFleet, type HostSlot } from '../lib/fleet';
import { defaultAgent, hostDefaults, newChatCwd, providerDefaults, resolveDefaults, usePrefs } from '../lib/prefs';
import { installTool, listAgents, pairComputer, parsePairing, setDefaultCwd, toolStatus } from '../lib/actions';
import { modelEfforts, modelRows } from '../lib/model-settings';
import {
  availability, cloudSpeechAllowed, setCloudSpeechAllowed, dictateEngine, dictateLang, install, langChoices, langName,
  setDictateEngine, setDictateLang, support, type Availability, type EnginePref,
} from '../lib/dictate';
import { LANG_LABEL, LANG_PREFS, langPref, setLangPref, t } from '../lib/i18n';
import { talkLang } from '../lib/talk';
import { useLang } from '../lib/use-lang';
import { tilde, until, uptime } from '../lib/format';
import {
  PROVIDERS, TOOL_NAMES,
  type Agent, type CliAccount, type HostConfig, type LoginMethod, type Provider, type ShareResult,
  type ToolStatus,
} from '../lib/protocol';
import { signInState, signInWords } from '../lib/machine';
import { left as leftWords, sharedWith } from '../lib/account-display';

export type SectionId = 'general' | 'computers' | 'accounts' | 'computer';

const SECTIONS: { id: SectionId; label: string }[] = [
  { id: 'general', get label() { return t('prefsGeneral'); } },
  { id: 'computers', get label() { return t('shellComputers'); } },
  { id: 'accounts', get label() { return t('accounts'); } },
];

/** Where each of the seven old sections went: a kept link to one of them opens
 *  the section that holds its content now. */
const FOLDED: Record<string, SectionId> = {
  defaults: 'general', appearance: 'general',
  hosts: 'computers', tools: 'computers', security: 'computers', about: 'computers',
};

/** The section an address names, old ids included; General where it names none. */
export function sectionOf(id?: string | null): SectionId {
  if (id === 'general' || id === 'computers' || id === 'accounts') return id;
  return FOLDED[id ?? ''] ?? 'general';
}

/* ── General ──────────────────────────────────────────────────────────── */

/** What the New chat dialog opens with. The tool, agent, account, model,
 *  effort and permissions are this panel's own (`usePrefs`); the folder is the
 *  computer's and is on its card under Computers. */
function NewChatGroup({ hostKey, slot }: { hostKey: string; slot: HostSlot }) {
  const { refreshAccounts } = useFleet();
  const defaults = usePrefs((s) => hostDefaults(s.defaults, hostKey));
  const setDefaults = usePrefs((s) => s.setDefaults);
  const setProviderDefaults = usePrefs((s) => s.setProviderDefaults);
  const online = slot.status === 'online';

  // account.list shells out to the CLIs, so it is asked for once and only
  // re-asked when something needs it.
  useEffect(() => {
    if (online && (!slot.accounts.length || slot.accountsError) && !slot.loading.accounts) {
      refreshAccounts(hostKey).catch(() => {});
    }
  }, [hostKey, online, slot.lastOnline]);

  const provider = defaults.provider;
  const pc = slot.catalog?.[provider] ?? null;
  const accounts = useMemo(
    () => slot.accounts.filter((a) => a.provider === provider && (a.logged_in || a.is_default)),
    [slot.accounts, provider],
  );
  // What New chat would open with right now, stored answers and all.
  const now = resolveDefaults(providerDefaults(defaults, provider), pc, accounts);
  const installed = PROVIDERS.filter((p) => slot.catalog?.[p]);
  const models = modelRows(pc);
  const efforts = modelEfforts(pc, now.model);
  const absent = online ? t('preferenNoneOnThisComputer') : t('preferenTheComputerIsOffline');
  // Which agents exist is a question for that computer and that sign-in, so the
  // list is read again when either changes. Only what was installed through
  // the app: the same list the New chat dialog offers.
  const [agents, setAgents] = useState<Agent[] | null>(null);
  useEffect(() => {
    if (!online) { setAgents(null); return undefined; }
    let alive = true;
    setAgents(null);
    listAgents(hostKey, now.account_id || null, undefined, provider)
      .then((r: any) => { if (alive) setAgents(((r?.agents ?? []) as Agent[]).filter((a) => a.installed)); })
      .catch(() => { if (alive) setAgents([]); });
    return () => { alive = false; };
  }, [hostKey, provider, now.account_id, online]);
  const agent = defaultAgent(agents ?? [], defaults.lastAgent);

  return (
    <Group label={t('prefsNewChatsStartWith')} foot={t('prefsChipsNote')}>
      {/* A choice only where there is more than one tool to choose between. */}
      {installed.length > 1 && (
        <Setting first title={t('toolRow')}>
          <Choice
            label={t('toolRow')} value={provider}
            options={installed.map((x) => ({ key: x, label: TOOL_NAMES[x] ?? x }))}
            onChange={(x) => setDefaults(hostKey, { provider: x })}
          />
        </Setting>
      )}
      <Setting first={installed.length <= 1} title={t('accountOptions')} meta={accounts.length ? null : absent}>
        {!!accounts.length && (
          <Select
            label={t('accountOptions')} value={now.account_id ?? ''} width={200}
            options={accounts.map((a) => ({ key: a.is_default ? '' : a.id, label: accountName(a) }))}
            onChange={(v) => setProviderDefaults(hostKey, provider, { account_id: v })}
          />
        )}
      </Setting>
      <Setting title={t('modelRow')} meta={models.length ? null : absent}>
        {!!models.length && (
          <Select
            label={t('modelRow')} value={now.model ?? ''} width={200}
            options={models.map((m) => ({ key: m.id, label: m.label || m.id }))}
            onChange={(v) => setProviderDefaults(hostKey, provider, { model: v })}
          />
        )}
      </Setting>
      {!!efforts.length && (
        <Setting title={t('effortRow')}>
          <Select
            label={t('effortRow')} value={now.effort ?? ''} width={200}
            options={efforts.map((e) => ({ key: e, label: e }))}
            onChange={(e) => setProviderDefaults(hostKey, provider, { effort: e })}
          />
        </Setting>
      )}
      {pc?.default_perm_mode ? (
        // The computer decides this one, and a control that changed a word
        // nothing reads would be a lie: the mode is picked per chat.
        <Setting title={t('preferenPermissions')} meta={pc.default_perm_mode}
          tone={now.perm_mode === 'bypass' ? 'amber' : undefined} />
      ) : !!pc?.perm_modes?.length && (
        <Setting title={t('preferenPermissions')}>
          <Choice
            label={t('permRow')} value={now.perm_mode ?? ''}
            options={pc.perm_modes.map((m) => ({ key: m, label: m }))}
            onChange={(m) => setProviderDefaults(hostKey, provider, { perm_mode: m })}
          />
        </Setting>
      )}
      <Setting title={t('chatDetaAgent')} meta={agents ? null : online ? t('preferenReading') : absent}>
        {!!agents && (
          <Select
            label={t('chatDetaAgent')} value={agent?.id ?? ''} width={200}
            options={[...agents.map((a) => ({ key: a.id, label: a.label || a.name })),
                      { key: '', label: t('prefsNoAgent') }]}
            // "No agent" is a real answer and is kept as one (`null`), so it
            // is not turned back into Hermes the next time.
            onChange={(v) => setDefaults(hostKey, { lastAgent: v || null })}
          />
        )}
      </Setting>
    </Group>
  );
}

/** Dictation is this browser's, like the theme: the microphone is its, the
 *  speech model is its, and the language somebody speaks is not a fact about
 *  any of the computers in the list. Where it runs is the row the reference
 *  draws; the language, the consent to the browser's cloud service and the
 *  honest state of the engines (`lib/dictate.ts`) follow it, because they are
 *  not interchangeable and which one hears you is worth being told before you
 *  talk. */
function DictationRows() {
  const [cloud, setCloud] = useState(cloudSpeechAllowed);
  const [lang, setLang] = useState(dictateLang);
  const [engine, setEngine] = useState(dictateEngine);
  const [state, setState] = useState<Availability | null>(null);
  const [busy, setBusy] = useState(false);
  const canWhisper = useFleet((s) => Object.values(s.hosts).some((h) => h.info?.transcription));
  const talks = useFleet((s) => Object.values(s.hosts).some((h) => h.info?.transcription && h.info.talk));
  const s = support();

  const read = useCallback(() => {
    availability(lang, canWhisper, engine).then(setState);
  }, [lang, canWhisper, engine]);
  useEffect(read, [read]);

  const pick = (tag: string) => {
    setDictateLang(tag);
    setLang(tag);
  };
  const pickEngine = (e: EnginePref) => {
    setDictateEngine(e);
    setEngine(e);
  };

  const line = !s.secure
    ? t('preferenAMicrophoneNeedsA')
    : state === 'local'
      ? t('preferenIsOnThisComputer', { langName: langName(lang) })
      : state === 'downloadable'
        ? t('preferenThisBrowserCanFetch', { langName: langName(lang) })
        : state === 'cloud'
          ? t('preferenThisBrowserHasNo', { langName: langName(lang) })
          : state === 'whisper'
            ? t(talks && talkLang(lang) ? 'preferenTheComputerHearsYou' : 'preferenWhisperRunsOnThe')
            : t('preferenNothingHereCanTurn');

  return (
    <>
      {/* A choice only where there are two things to choose between. */}
      {s.secure && canWhisper && s.capture && s.speech && (
        <Setting title={t('prefsDictation')}>
          <Select
            label={t('preferenDictationRunsOn')} value={engine} width={200}
            options={[{ key: 'computer' as const, label: t('prefsOnTheComputer') },
                      { key: 'browser' as const, label: t('prefsInThisBrowser') }]}
            onChange={pickEngine}
          />
        </Setting>
      )}
      <Setting title={t('preferenDictationLanguage')}>
        <Select
          label={t('preferenDictationLanguage')} value={lang} width={200}
          options={langChoices(lang).map((tag) => ({ key: tag, label: `${langName(tag)} · ${tag}` }))}
          onChange={pick}
        />
      </Setting>
      {/* The panel's own on/off rather than a bare checkbox: it is the size of
          a fingertip on a phone, as every other answer on this page is. */}
      <Setting title={t('cloudSpeechAllow')} note={t('cloudSpeechConsent')}>
        <Choice
          label={t('cloudSpeechAllow')} value={cloud ? 'on' : 'off'}
          options={[{ key: 'off' as const, label: t('wordOff') }, { key: 'on' as const, label: t('chatPaneOn') }]}
          onChange={(v) => { setCloudSpeechAllowed(v === 'on'); setCloud(cloudSpeechAllowed()); }}
        />
      </Setting>
      <div className="dv-setting" style={{ borderTop: `1px solid ${T.line}` }}>
        <span className="dv-setting-what" style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3 }}>{line}</span>
        {state === 'downloadable' && (
          <Button
            small label={busy ? t('preferenFetching') : t('preferenFetchTheModel', { langName: langName(lang) })}
            disabled={busy}
            onClick={() => {
              setBusy(true);
              install(lang).finally(() => { setBusy(false); read(); });
            }}
          />
        )}
      </div>
    </>
  );
}

/** System (this browser's language), English or Turkish. Kept in this
 *  browser; the words of a language other than English are the computer's
 *  pack (lib/i18n.ts). */
function LanguageRow() {
  useLang();
  return (
    <Setting title={t('language')}>
      <Select
        label={t('language')} value={langPref()} width={200}
        options={LANG_PREFS.map((key) => ({ key, label: t(LANG_LABEL[key]) }))}
        onChange={(v) => setLangPref(v)}
      />
    </Setting>
  );
}

/** What is this browser's rather than any computer's: the theme, the
 *  language, dictation. */
export function AppearanceSection() {
  const { choice, set } = useTheme();
  return (
    <Group label={t('preferenThisBrowser')}>
      <Setting first title={t('preferenTheme')}>
        <Choice
          label={t('preferenTheme')} value={choice}
          options={[{ key: 'system' as const, label: t('themeSystem') },
                    { key: 'light' as const, label: t('themeLight') },
                    { key: 'dark' as const, label: t('themeDark') }]}
          onChange={(v) => set(v)}
        />
      </Setting>
      <LanguageRow />
      <DictationRows />
    </Group>
  );
}

function GeneralSection({ hostKey, slot }: { hostKey: string | null; slot: HostSlot | null }) {
  return (
    <>
      <PageHead title={t('prefsGeneral')} />
      <Columns>
        <Column>
          {slot && hostKey ? <NewChatGroup hostKey={hostKey} slot={slot} />
            : <Aside>{t('preferenNoComputerPairedYet')}</Aside>}
        </Column>
        <Column><AppearanceSection /></Column>
      </Columns>
    </>
  );
}

/* ── Computers ────────────────────────────────────────────────────────── */

/** A computer's own address; one reached through another's gateway says so. */
function addrText(cfg: HostConfig): string {
  const a = hostAddr(cfg);
  return `${a.host}:${a.port}` + (cfg.via ? ` · ${t('throughHost', { host: cfg.host })}` : '');
}

/** The one mono line a computer is summed up in: its system, its daemon, how
 *  long it has been up and what is running on it. */
function factsLine(slot: HostSlot): string {
  const info = slot.info;
  if (slot.status !== 'online' || !info) return hostDetail(slot);
  return [
    `${info.os} ${info.os_version}`.trim(),
    t('prefsDaemon', { version: info.daemon_version }),
    t('prefsUp', { time: uptime(info.uptime_s) }),
    info.active_sessions ? t('prefsRunning', { n: info.active_sessions }) : t('prefsIdle'),
  ].join(' · ');
}

/** The choices for how long a chat may be quiet before the computer archives
 *  it, the same ones the phone offers. */
const ARCHIVE_HOURS = [0, 6, 12, 24, 48, 72, 168];

function archiveLabel(h: number): string {
  if (h <= 0) return t('prefsArchiveNever');
  if (h === 24) return t('prefsArchiveDay');
  return h % 24 === 0 ? t('prefsArchiveDays', { n: h / 24 }) : t('prefsArchiveHours', { n: h });
}

/** What the computer the panel manages keeps: where a new chat opens, when a
 *  quiet chat is archived, the folders an agent may open, the tools on it (and
 *  the one button that installs a missing one), and the devices paired. */
function ComputerDetail({ hostKey, slot, tools, npm, onTools }: {
  hostKey: string; slot: HostSlot; tools: ToolStatus[]; npm: boolean | null; onTools: () => void;
}) {
  const call = useFleet((s) => s.call);
  const online = slot.status === 'online';
  const info = slot.info;
  const [problem, setProblem] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);

  // The folder is the computer's answer: what it says now, and whether somebody
  // chose it or it is simply the first root.
  const folder = newChatCwd(info);
  const chosen = !!info?.default_cwd_chosen;
  const firstRoot = info?.roots?.[0] ?? null;
  const folders = [
    { key: '', label: firstRoot ? t('preferenTheFirstRoot', { tilde: tilde(firstRoot) }) : t('preferenTheComputerSFirst') },
    ...slot.projects.map((pr) => ({ key: pr.path, label: tilde(pr.path) })),
  ];
  if (chosen && folder && !folders.some((f) => f.key === folder)) folders.push({ key: folder, label: tilde(folder) });

  // How long a chat may be quiet before it is archived: asked of the computer,
  // which keeps it in its config.
  const [archiveH, setArchiveH] = useState<number | null>(info?.auto_archive_h ?? null);
  useEffect(() => {
    if (!online) return undefined;
    let alive = true;
    call<{ hours: number }>(hostKey, 'chat.autoarchive', {})
      .then((r) => { if (alive && typeof r?.hours === 'number') setArchiveH(r.hours); })
      .catch(() => {});
    return () => { alive = false; };
  }, [hostKey, online, slot.lastOnline]);
  const archives = [...new Set([...ARCHIVE_HOURS, ...(archiveH == null ? [] : [archiveH])])].sort((a, b) => a - b);

  // Which tool is not on the computer: its own tool report where that has been
  // read, otherwise the versions it reports with its info. A daemon from before
  // a tool does not name it: that one cannot run there yet, and is not offered.
  const versions = info?.versions as Record<string, string | null> | undefined;
  const have = PROVIDERS.filter((p) => {
    const tool = tools.find((x) => x.provider === p);
    return tool ? !!tool.version : !!versions?.[p];
  });
  const missing = PROVIDERS.filter((p) => {
    const tool = tools.find((x) => x.provider === p);
    return tool ? !tool.version : !!versions && versions[p] === null;
  });
  const [installing, setInstalling] = useState<Provider | null>(null);
  const [phone, setPhone] = useState(false);
  const roots = info?.roots ?? [];

  return (
    <>
      <div style={{ borderTop: `1px solid ${T.line}` }}>
        <Columns>
          <Column>
            <Setting first title={t('prefsDefaultFolder')}>
              <Select
                label={t('prefsDefaultFolder')} value={chosen && folder ? folder : ''} disabled={!online} width={220}
                options={folders}
                onChange={(v) => { setProblem(null); setDefaultCwd(hostKey, v || null).catch((e) => setProblem(err(e))); }}
              />
            </Setting>
            <Setting title={t('prefsInstalled')}
              note={npm === false ? t('preferenWithoutItATool') : undefined}>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                {have.map((p) => <Tag key={p} label={TOOL_NAMES[p] ?? p} />)}
                {missing.map((p) => (
                  <Button key={p} small face="outline"
                    label={installing === p ? t('installing') : `${t('install')} ${TOOL_NAMES[p] ?? p}`}
                    disabled={!!installing || !online}
                    onClick={() => {
                      setInstalling(p);
                      setSaid(null);
                      setProblem(null);
                      installTool(hostKey, p)
                        .then((r: any) => setSaid(r?.already ? t('preferenWasAlreadyThere', { p })
                          : t('toolInstalled', { p, version: r?.version ?? '' }).trim()))
                        .catch((e) => setProblem(err(e)))
                        .finally(() => { setInstalling(null); onTools(); });
                    }} />
                ))}
                {!have.length && !missing.length && <span style={{ fontSize: 13, color: T.ink3 }}>{t('machineNotReported')}</span>}
              </span>
            </Setting>
          </Column>
          <Column>
            <Setting first title={t('prefsArchiveIdle')} meta={archiveH == null ? t('machineNotReported') : null}>
              {archiveH != null && <Select
                label={t('prefsArchiveIdle')} value={String(archiveH)} disabled={!online} width={160}
                options={archives.map((h) => ({ key: String(h), label: archiveLabel(h) }))}
                onChange={(v) => {
                  setProblem(null);
                  call<{ hours: number }>(hostKey, 'chat.autoarchive', { hours: Number(v) })
                    .then((r) => setArchiveH(r?.hours ?? Number(v)))
                    .catch((e) => setProblem(err(e)));
                }}
              />}
            </Setting>
            <Setting title={t('prefsAgentsMayOpen')}
              meta={roots.length ? (
                <span style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 2 }}>
                  {roots.map((r) => <span key={r}>{tilde(r)}</span>)}
                </span>
              ) : t('machineNotReported')} />
            <Setting title={t('prefsPairedDevices')} meta={info ? String(info.connected_devices) : t('machineNotReported')}>
              <Button small face="outline" label={t('phonePairButton')} disabled={!online} onClick={() => setPhone(true)} />
            </Setting>
          </Column>
        </Columns>
      </div>
      {(problem || said) && (
        <div style={{ padding: '0 20px 10px', fontSize: 12.5, color: problem ? T.red : T.ink2 }}>{problem ?? said}</div>
      )}
      <div style={{ ...mono, fontSize: 12, color: T.ink3, padding: '12px 20px 16px', borderTop: `1px solid ${T.line}` }}>
        {factsLine(slot)}
      </div>
      {phone && <PhonePairDialog hostKey={hostKey} onClose={() => setPhone(false)} />}
    </>
  );
}

/** One computer's own settings card, for the focused computer under Machine ›
 *  Settings: its Screen and Folders links over `ComputerDetail`, with no
 *  multi-computer list and no pairing box. */
function ComputerSection({ hostKey, slot, tools, npm, onTools, onScreen, onFolders }: {
  hostKey: string;
  slot: HostSlot;
  tools: ToolStatus[];
  npm: boolean | null;
  onTools: () => void;
  onScreen?: (hostKey: string) => void;
  onFolders?: (hostKey: string) => void;
}) {
  const removeHost = useFleet((s) => s.removeHost);
  const [confirming, setConfirming] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [removal, setRemoval] = useState<string | null>(null);
  const name = hostName(slot);
  const online = slot.status === 'online';
  useEffect(() => { setConfirming(false); setRemoving(false); setRemoval(null); }, [hostKey]);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}>
      <Mark>{t('shellThisComputer')}</Mark>
      {removal && <div role="status" style={{ fontSize: 13, color: T.ink2 }}>{removal}</div>}
      <Card inset={false} style={{ flex: 'none' }}>
        <div data-computer={hostKey} className="dv-setting" style={{ padding: '16px 20px' }}>
          <span className="dv-setting-what" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <StatusDot state={online ? 'running' : slot.status === 'connecting' ? 'asking' : 'stuck'}
              hollow={!online} />
            <span style={{ minWidth: 0 }}>
              <span title={addrText(slot.cfg)} style={{ display: 'block', fontSize: 15, fontWeight: 600 }}>{name}</span>
            </span>
          </span>
          <span style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <Quiet label={t('remove')} disabled={removing} onClick={() => setConfirming(true)} />
            {!!onScreen && (
              <Button small face="outline" icon={P.monitor} label={t('shellScreen')} onClick={() => onScreen(hostKey)} />
            )}
            {!!onFolders && (
              <Button small face="outline" icon={P.folder} label={t('shellFolders')} onClick={() => onFolders(hostKey)} />
            )}
          </span>
        </div>
        <ComputerDetail key={hostKey} hostKey={hostKey} slot={slot} tools={tools} npm={npm} onTools={onTools} />
      </Card>
      {confirming && (
        <Confirm
          title={`${t('removeHost')}: ${name}?`}
          body={removeWords(slot)}
          action={t('remove')}
          onConfirm={() => {
            setRemoving(true);
            setRemoval(t('removingHost'));
            void removeHost(hostKey).then(
              (result) => setRemoval(removedWords(result)),
              () => setRemoval(t('removeHostFailed')),
            ).finally(() => setRemoving(false));
          }}
          onClose={() => setConfirming(false)}
        />
      )}
    </div>
  );
}

function ComputersSection({ tools, npm, onTools, onScreen }: {
  tools: ToolStatus[]; npm: boolean | null; onTools: () => void;
  /** Open that computer's screen. */
  onScreen?: (hostKey: string) => void;
}) {
  const { hosts, order, focus, setFocus, removeHost } = useFleet();
  const [text, setText] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [doomed, setDoomed] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removal, setRemoval] = useState<string | null>(null);

  const add = () => {
    const cfg = parsePairing(text);
    if (!cfg) { setProblem(t('preferenThatDoesNotLook')); return; }
    setProblem(null);
    pairComputer(text).then(() => setText(''), (e: any) => setProblem(e?.message || t('machinesThatComputerCouldNot')));
  };

  return (
    <>
      <PageHead title={t('shellComputers')} />
      {removal && <div role="status" style={{ fontSize: 13, color: T.ink2 }}>{removal}</div>}

      {order.map((k) => {
        const slot = hosts[k];
        if (!slot) return null;
        const here = k === focus;
        const name = hostName(slot);
        return (
          <Card key={k} inset={false} style={{ flex: 'none' }}>
            <div data-computer={k} className="dv-setting" style={{ padding: '16px 20px' }}>
              <span className="dv-setting-what" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <StatusDot state={slot.status === 'online' ? 'running' : slot.status === 'connecting' ? 'asking' : 'quiet'}
                  hollow={slot.status !== 'online'} />
                <span style={{ minWidth: 0 }}>
                  <span title={addrText(slot.cfg)} style={{ display: 'block', fontSize: 15, fontWeight: 600 }}>{name}</span>
                  {!here && (
                    <span style={{ ...mono, display: 'block', fontSize: 12, color: T.ink3, marginTop: 2 }}>{factsLine(slot)}</span>
                  )}
                </span>
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <Quiet label={t('remove')} disabled={removing} onClick={() => setDoomed(k)} />
                {here ? <Tag label={t('prefsThisOne')} />
                  : <Button small label={t('prefsUseThisMachine')} onClick={() => setFocus(k)} />}
                <Button small face="outline" label={t('shellScreen')} onClick={() => onScreen?.(k)} />
              </span>
            </div>
            {here && <ComputerDetail hostKey={k} slot={slot} tools={tools} npm={npm} onTools={onTools} />}
          </Card>
        );
      })}

      <Group label={t('pairAddTitle')} foot={problem
        ? <span style={{ color: T.red }}>{problem}</span> : t('preferenRunDivanPairOn')}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '14px 18px' }}>
          <Field
            value={text} lines={3}
            onChange={(v) => { setText(v); setProblem(null); }}
            placeholder={t('preferenDivanPairHostPort')}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button label={t('preferenAdd')} onClick={add} disabled={!text.trim()} />
          </div>
        </div>
      </Group>

      {doomed && (
        <Confirm
          title={`${t('removeHost')}: ${hosts[doomed] ? hostName(hosts[doomed]) : doomed}?`}
          body={removeWords(hosts[doomed])}
          action={t('remove')}
          onConfirm={() => {
            setRemoving(true);
            setRemoval(t('removingHost'));
            void removeHost(doomed).then(
              (result) => setRemoval(removedWords(result)),
              () => setRemoval(t('removeHostFailed')),
            ).finally(() => setRemoving(false));
          }}
          onClose={() => setDoomed(null)}
        />
      )}
    </>
  );
}

/* ── Accounts ─────────────────────────────────────────────────────────── */

/** One sign-in: who it is and its state, then what can be done to it — one
 *  button that stands out (the one the row is waiting for) and the rest as
 *  quiet words beside it. Laid out by the stylesheet (`.dv-acct`) so that what
 *  can be done drops under the name on a phone. */
function AccountRow({ slot, account, now, first, busy, onLogin, onLogout, onRename, onDelete, onShare, onUnshare }: {
  slot: HostSlot;
  /** The moment the panel is drawn at, in seconds. */
  now: number;
  account: CliAccount;
  first?: boolean;
  /** A share or unshare of this account is under way. */
  busy?: boolean;
  onLogin: () => void;
  onLogout: () => void;
  onRename: () => void;
  onDelete: () => void;
  onShare: () => void;
  onUnshare: () => void;
}) {
  // A sign-in that is about to stop working, or has, says so on its own row
  // and offers the one thing that helps — signing in again.
  const state = signInState(account, now);
  const ending = state === 'expiring' || state === 'expired';
  const tone: Tone = state === 'expired' ? 'red' : ending ? 'amber' : account.logged_in ? 'run' : 'ink3';
  // Who else has it is said to anybody; giving it or taking it back is the
  // admin's, and only the admin's list says whom to (`accountSharing`).
  const shared = sharedWith(account.shared_with, slot.accountSharing?.people);
  const sharing = slot.accountSharing;
  // Google's refresh token survives being copied, so any Gemini sign-in can
  // go; a Claude one only as a token (the daemon says so if it is not).
  const canShare = !!sharing && (account.provider === 'claude' || account.provider === 'gemini')
    && !account.is_default && account.logged_in;
  const said = ending ? signInWords(account, now, leftWords) : account.logged_in ? t('preferenSignedIn') : t('machineSignedOut');
  return (
    <div className={ending ? 'dv-acct dv-tinted' : 'dv-acct'}
      style={{ background: ending ? toneColours(tone).bg : undefined, borderTop: first ? undefined : `1px solid ${T.line}` }}>
      <span className="dv-acct-who">
        <ProviderMark provider={account.provider} dim={!account.logged_in} />
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, fontSize: 14, fontWeight: 600 }}>
            <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {accountName(account)}
            </span>
            {account.is_default && <Tag label={t('prefsDefault')} />}
            {account.has_key && <Tag label={t('preferenApiKey')} />}
            {!!shared && <Tag label={shared} />}
          </span>
          <span style={{
            display: 'block', fontSize: 12, color: T.ink3, marginTop: 2,
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>
            {account.logged_in && account.detail ? `${account.detail} · ` : ''}
            <span style={{ color: toneColours(tone).fg }}>{said}</span>
          </span>
        </span>
      </span>
      <span className="dv-acct-acts">
        {canShare && <Quiet label={t('accountShare')} onClick={onShare} disabled={busy} />}
        {!!sharing && !!account.shared_with?.length && (
          <Quiet label={t('accountUnshare')} onClick={onUnshare} disabled={busy} />
        )}
        {!account.is_default && <Quiet label={t('rename')} onClick={onRename} />}
        {account.logged_in && <Quiet label={t('signOut')} onClick={onLogout} />}
        {!account.is_default && <Quiet label={t('delete')} onClick={onDelete} />}
        {ending && <Button small label={t('machineRenew')} onClick={onLogin} />}
        {!account.logged_in && <Button small label={t('signIn')} onClick={onLogin} />}
      </span>
    </div>
  );
}

/** What is left of the plan, as one line: the sign-in new chats use first,
 *  its fullest window. The bars are a page of their own (Quota). */
export function planLine(slot: HostSlot, now = Date.now() / 1000): string | null {
  const order = [...slot.accounts].sort((a, b) => Number(b.is_default) - Number(a.is_default)
    || PROVIDERS.indexOf(a.provider) - PROVIDERS.indexOf(b.provider));
  for (const a of order) {
    const w = (slot.limits[a.id] ?? [])
      .filter((x) => typeof x.utilization === 'number' && (x.resets_at == null || x.resets_at > now))
      .sort((x, y) => (y.utilization ?? 0) - (x.utilization ?? 0))[0];
    if (!w) continue;
    const used = Math.max(0, Math.min(1, w.utilization ?? 0));
    const left = t('prefsPlanLeft', { tool: TOOL_NAMES[a.provider] ?? a.provider, left: `${Math.round((1 - used) * 100)}%` });
    return w.resets_at ? `${left} · ${t('prefsResetsIn', { until: until(w.resets_at) })}` : left;
  }
  return null;
}

function AccountsSection({ hostKey, slot, tools, now = Date.now() / 1000 }: {
  hostKey: string; slot: HostSlot; tools: ToolStatus[];
  now?: number;
}) {
  const { call, refreshAccounts } = useFleet();
  const [problem, setProblem] = useState<string | null>(null);
  const [login, setLogin] = useState<CliAccount | null>(null);
  /** The account whose sheet was opened by adding it. */
  const [added, setAdded] = useState<string | null>(null);
  /** Whether that sign-in went through. One that did not leaves no account
   *  behind: adding was only ever the first half of signing in. */
  const signed = useRef(false);
  const [renaming, setRenaming] = useState<CliAccount | null>(null);
  const [renameText, setRenameText] = useState('');
  const [doomed, setDoomed] = useState<CliAccount | null>(null);
  const [signingOut, setSigningOut] = useState<CliAccount | null>(null);
  /** The account whose sharing is being confirmed, and the one whose share
   *  or unshare is under way: each person's Divan checks the token for real,
   *  which takes a few seconds. */
  const [toShare, setToShare] = useState<CliAccount | null>(null);
  const [sharingId, setSharingId] = useState<string | null>(null);
  /** The tool an account is being added to, while its name is asked for. */
  const [adding, setAdding] = useState<Provider | null>(null);
  const [newLabel, setNewLabel] = useState('');
  const [creating, setCreating] = useState(false);
  const [addProblem, setAddProblem] = useState<string | null>(null);
  const [more, setMore] = useState<'pool' | 'move' | null>(null);
  const online = slot.status === 'online';

  // A failed read is kept on the slot (`accountsError`) and said below; this
  // page's own `problem` is for the buttons on it.
  const reload = useCallback(() => {
    refreshAccounts(hostKey).catch(() => {});
  }, [hostKey]);

  // Asked again on every reconnect, not only when `online` flips: a socket
  // that drops and comes back between two renders is seen as online twice,
  // with a newer `lastOnline`.
  useEffect(() => { if (online) reload(); }, [hostKey, online, slot.lastOnline]);
  useEffect(() => { setProblem(null); }, [hostKey]);
  const readError = slot.accountsError && !slot.loading.accounts ? slot.accountsError : null;

  const run = async (fn: () => Promise<any>) => {
    setProblem(null);
    try { await fn(); reload(); }
    catch (e) { setProblem(err(e)); }
  };

  /** Share a sign-in with everyone on that Mac, or take it back. Each person's
   *  Divan is asked on its own, so some may have worked and some not: those
   *  that did not are said, with why. */
  const share = (a: CliAccount, type: 'account.share' | 'account.unshare') => {
    setSharingId(a.id);
    void run(async () => {
      const r = await call<ShareResult>(hostKey, type, { account_id: a.id });
      const failed = Object.entries(r?.failed ?? {});
      if (failed.length) {
        setProblem(t('accountShareFailed', { list: failed.map(([who, why]) => `${who} (${why})`).join(', ') }));
      }
    }).finally(() => setSharingId(null));
  };

  const byProvider = useMemo(() => {
    const out = Object.fromEntries(PROVIDERS.map((p) => [p, [] as CliAccount[]])) as Record<Provider, CliAccount[]>;
    for (const a of slot.accounts) out[a.provider]?.push(a);
    return out;
  }, [slot.accounts]);

  const methodsFor = (p: Provider): LoginMethod[] =>
    tools.find((t) => t.provider === p)?.login_methods ?? [];

  // A tool that is not on the computer has no accounts to add; it is installed
  // from its card under Computers.
  const versions = slot.info?.versions as Record<string, string | null> | undefined;
  const isMissing = (p: Provider) => {
    const tool = tools.find((x) => x.provider === p);
    return tool ? !tool.version : !!versions && versions[p] === null;
  };
  const shown = PROVIDERS.filter((p) => byProvider[p].length || !isMissing(p));

  /** Adding an account is only ever the first half of signing one in, so the
   *  sign-in starts on it the moment it exists — the page to open is the first
   *  thing the sheet shows. */
  const add = async () => {
    const label = newLabel.trim();
    if (!adding || !label || creating || !online) return;
    setCreating(true);
    setAddProblem(null);
    try {
      const made: any = await call(hostKey, 'account.create', { provider: adding, label });
      setNewLabel('');
      setAdding(null);
      reload();
      if (made?.id) { signed.current = false; setAdded(made.id); setLogin(made as CliAccount); }
    } catch (e) {
      // Said under the field it is about, not at the top of the page.
      setAddProblem(err(e));
    } finally {
      setCreating(false);
    }
  };

  const group = (p: Provider) => (
    <Group key={p} label={p}>
      {byProvider[p].map((a, i) => (
        <AccountRow
          key={a.id} slot={slot} account={a} now={now} first={i === 0} busy={sharingId === a.id}
          onLogin={() => setLogin(a)}
          onLogout={() => setSigningOut(a)}
          onRename={() => { setRenaming(a); setRenameText(a.label); }}
          onDelete={() => setDoomed(a)}
          onShare={() => setToShare(a)}
          onUnshare={() => share(a, 'account.unshare')}
        />
      ))}
      <Row
        first={!byProvider[p].length} icon={P.plus}
        title={<span style={{ color: T.ink2 }}>{t('prefsAddAccount', { tool: TOOL_NAMES[p] ?? p })}</span>}
        onClick={online ? () => { setAdding(p); setAddProblem(null); } : undefined}
      />
    </Group>
  );
  const plan = planLine(slot, now);

  return (
    <>
      <PageHead
        title={t('accounts')}
        right={
          <>
            {slot.loading.accounts && <Spinner size={13} color={T.ink3} />}
            {!!plan && <span data-plan style={{ fontSize: 13.5, color: T.ink2 }}>{plan}</span>}
          </>
        }
      />

      {problem && <Aside tone="warn">{problem}</Aside>}
      {online && readError && (
        <Aside tone="warn">{t('preferenTheAccountsCouldNot', { readError })}</Aside>
      )}
      {!online && <Aside>{t('preferenThisComputerIsOffline')}</Aside>}
      {online && !slot.accounts.length && !slot.loading.accounts && !slot.accountsError && (
        <Aside>{t('preferenNoAccountsOnThis')}</Aside>
      )}

      <Columns>
        <Column>{shown.slice(0, 1).map(group)}</Column>
        <Column>
          {shown.slice(1).map(group)}
          <Group label={t('machineMore')}>
            <Row first title={t('prefsAccountPool')} note={t('prefsAccountPoolNote')} chevron
              onClick={() => setMore('pool')} />
            <Row title={t('moveSignIn')} chevron onClick={() => setMore('move')} />
          </Group>
        </Column>
      </Columns>

      {more === 'pool' && (
        <Modal onClose={() => setMore(null)} width={560}>
          <ModalHead title={t('prefsAccountPool')} onClose={() => setMore(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '16px 20px 20px', overflowY: 'auto' }}>
            <Pool hostKey={hostKey} slot={slot} />
          </div>
        </Modal>
      )}

      {more === 'move' && (
        <Modal onClose={() => setMore(null)} width={440}>
          <ModalHead title={t('moveSignIn')} onClose={() => setMore(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '16px 20px 18px' }}>
            <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>{t('prefsMoveBody')}</div>
            <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
              <Button label={t('divanClose')} onClick={() => setMore(null)} />
            </div>
          </div>
        </Modal>
      )}

      {adding && (
        <Modal onClose={() => setAdding(null)} width={440}>
          <ModalHead title={t('prefsAddAccount', { tool: TOOL_NAMES[adding] ?? adding })} onClose={() => setAdding(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '16px 20px 18px' }}>
            <Field value={newLabel} onChange={(v) => { setNewLabel(v); setAddProblem(null); }}
              autoFocus placeholder={t('accountNameHint')} onEnter={add} />
            <div style={{ fontSize: 12.5, lineHeight: 1.45, color: addProblem ? T.red : T.ink3 }}>
              {addProblem ?? t('preferenNameANewAccount')}
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button face="outline" label={t('cancel')} onClick={() => setAdding(null)} />
              <Button label={creating ? t('creatingAccount') : t('preferenAdd')}
                disabled={!online || creating || !newLabel.trim()} onClick={add} />
            </div>
          </div>
        </Modal>
      )}

      {login && (
        <LoginSheet
          hostKey={hostKey} account={login} methods={methodsFor(login.provider)}
          auto={added === login.id}
          taken={slot.accounts
            .filter((a) => a.id !== login.id && a.provider === login.provider && a.logged_in)
            .map((a) => ({ detail: a.detail, name: accountName(a) }))}
          onClose={() => {
            const unborn = added === login.id && !signed.current;
            setLogin(null);
            setAdded(null);
            // The end of a sign-in reaches only the socket that started it, so
            // a reconnect in between loses it: the computer is asked again.
            const id = login.id;
            if (!unborn) { reload(); return; }
            call<{ accounts?: CliAccount[] }>(hostKey, 'account.list', {})
              .then((r) => (r?.accounts ?? []).some((a) => a.id === id && !a.logged_in)
                ? call(hostKey, 'account.delete', { account_id: id }) : undefined)
              .catch(() => {})
              .finally(reload);
          }}
          onFinished={() => { signed.current = true; reload(); }}
        />
      )}

      {renaming && (
        <Modal onClose={() => setRenaming(null)} width={440}>
          <ModalHead title={t('accountName')} subtitle={<span style={mono}>{renaming.id}</span>}
            onClose={() => setRenaming(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '16px 20px 18px' }}>
            <Field value={renameText} onChange={setRenameText} autoFocus placeholder={t('accountName')} />
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button face="outline" label={t('cancel')} onClick={() => setRenaming(null)} />
              <Button
                label={t('save')} disabled={!renameText.trim()}
                onClick={() => {
                  const a = renaming;
                  setRenaming(null);
                  run(() => call(hostKey, 'account.rename', { account_id: a.id, label: renameText.trim() }));
                }}
              />
            </div>
          </div>
        </Modal>
      )}

      {signingOut && (
        <Confirm
          title={t('signOutAccount')}
          body={t('preferenTheSignInIs', { label: signingOut.label })}
          action={t('signOut')}
          onConfirm={() => {
            const a = signingOut;
            run(() => call(hostKey, 'account.logout', { account_id: a.id }));
          }}
          onClose={() => setSigningOut(null)}
        />
      )}

      {/* A Google sign-in carries the account's Cloud access, and a copy cannot be taken back from here. */}
      {toShare && (
        <Confirm
          title={t('accountShareTitle', { name: accountName(toShare) })}
          body={t(toShare.provider === 'gemini' ? 'accountShareGeminiBody' : 'accountShareBody',
                  { names: (slot.accountSharing?.people ?? []).join(', ') })}
          action={t('accountShare')}
          onConfirm={() => share(toShare, 'account.share')}
          onClose={() => setToShare(null)}
        />
      )}

      {doomed && (
        <Confirm
          title={t('preferenDeleteThisAccount')}
          body={t('preferenTheAccountAndIts', { label: doomed.label })}
          action={t('delete')}
          onConfirm={() => {
            const a = doomed;
            run(() => call(hostKey, 'account.delete', { account_id: a.id }));
          }}
          onClose={() => setDoomed(null)}
        />
      )}
    </>
  );
}

/* ── screen ───────────────────────────────────────────────────────────── */

/** `section` is which of the three this page opens on; an old section's id
 *  opens the one that holds it now (`sectionOf`). */
export function Preferences({ section: opening, onSection, only, now, onScreen, onFolders }: {
  /** The moment the page is drawn at, in seconds: when a sign-in ends is
   *  measured from it. */
  now?: number;
  section?: string | null;
  /** These sections and nothing else, one under the other, with no side menu:
   *  how the tabs of the Machine place draw a section as a page of their own. */
  only?: SectionId[];
  /** Given, the section is the panel's — in the address, so Back and a reload
   *  come back to it — and `section` is the one on screen. */
  onSection?: (section: SectionId) => void;
  /** Open a computer's screen (its card's Screen). */
  onScreen?: (hostKey: string) => void;
  /** Open a computer's folders (its card's Folders). */
  onFolders?: (hostKey: string) => void;
}) {
  const { hosts, order, focus } = useFleet();
  const section = sectionOf(opening);
  const setSection = (s: SectionId) => onSection?.(s);
  const held = (focus && hosts[focus]) ? focus : order[0] ?? null;
  const slot = held ? hosts[held] ?? null : null;
  const online = slot?.status === 'online';
  const needsTools = only ? only.some((x) => x !== 'general') : section !== 'general';

  const [tools, setTools] = useState<ToolStatus[]>([]);
  const [npm, setNpm] = useState<boolean | null>(null);
  const heldRef = useRef(held);
  heldRef.current = held;

  // tool.status re-probes the CLIs, so it is asked for once per computer and
  // again after one has been installed from here — never for General alone.
  const loadTools = useCallback(async () => {
    if (!held || !online) return;
    const target = held;
    try {
      const r: any = await toolStatus(target);
      if (heldRef.current !== target) return;
      setTools(r?.tools ?? []);
      setNpm(typeof r?.npm === 'boolean' ? r.npm : null);
    } catch { /* the versions in host.info stand in */ }
  }, [held, online]);

  useEffect(() => { setTools([]); setNpm(null); }, [held]);
  useEffect(() => { if (online && needsTools) loadTools(); }, [loadTools, online, needsTools]);

  const draw = (x: SectionId) => {
    if (x === 'general') return <GeneralSection key={x} hostKey={held} slot={slot} />;
    if (x === 'computers') {
      return <ComputersSection key={x} tools={tools} npm={npm} onTools={loadTools} onScreen={onScreen} />;
    }
    if (x === 'computer') {
      if (!slot || !held) return <Aside key={x}>{t('preferenNoComputerPairedYet')}</Aside>;
      return (
        <ComputerSection key={`${x}:${held}`} hostKey={held} slot={slot} tools={tools} npm={npm} onTools={loadTools}
          onScreen={onScreen} onFolders={onFolders} />
      );
    }
    if (!slot || !held) return <Aside key={x}>{t('preferenNoComputerPairedYet')}</Aside>;
    return <AccountsSection key={`${x}:${held}`} hostKey={held} slot={slot} tools={tools} now={now} />;
  };

  if (only) return <>{only.map(draw)}</>;

  const items: PanelItem[] = SECTIONS.map((x) => ({ key: x.id, label: x.label }));
  return (
    <div className="dv-prefs" style={{
      flex: 1, minWidth: 0, height: '100%', display: 'flex', alignItems: 'stretch',
      overflow: 'hidden', background: T.bg,
    }}>
      <div className="dv-prefs-side" style={{
        flex: 'none', width: SIZE.sidePanel, padding: '28px 12px 28px 20px', overflowY: 'auto',
        borderRight: `1px solid ${T.line}`, boxSizing: 'border-box',
      }}>
        <SidePanel
          title={<span style={{ fontSize: 14, fontWeight: 500, color: T.ink3 }}>{t('settings')}</span>}
          items={items} value={section} onChange={(k) => setSection(k as SectionId)}
          style={{ width: '100%' }}
        />
      </div>

      <div className="dv-prefs-main" style={{ flex: 1, minWidth: 0, overflowY: 'auto', padding: '28px 32px 40px' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0, maxWidth: 1000 }}>
          {draw(section)}
        </div>
      </div>
    </div>
  );
}
