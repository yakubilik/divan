/** Paired computers preferences: focused machine settings, tool installs and pairing. */
import { useEffect, useState } from 'react';
import { T } from '../lib/theme';
import { P, mono } from '../ui/kit';
import { Button, Card, Select, StatusDot, Tag } from '../ui/divan';
import { PhonePairDialog } from '../components/PhonePair';
import { hostAddr, hostDetail, hostName, removeWords, removedWords, useFleet, type HostSlot } from '../lib/fleet';
import { newChatCwd } from '../lib/prefs';
import { installTool, pairComputer, parsePairing, setDefaultCwd } from '../lib/actions';
import { t } from '../lib/i18n';
import { tilde, uptime } from '../lib/format';
import { PROVIDERS, TOOL_NAMES, type HostConfig, type Provider, type ToolStatus } from '../lib/protocol';
import { Column, Columns, Confirm, err, Field, Group, Mark, PageHead, Quiet, Setting } from './PrefsParts';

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
export function ComputerSection({ hostKey, slot, tools, npm, onTools, onScreen, onFolders }: {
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

export function ComputersSection({ tools, npm, onTools, onScreen }: {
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

