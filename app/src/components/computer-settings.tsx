import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { useStore, useT } from '../store';
import { client } from '../ws';
import { ARCHIVE_CHOICES, archiveLabel } from '../archive';
import { t, type Key } from '../i18n';
import type { UpdateStatus } from '../protocol';
import { ListRow, RowButton, Switch } from './divan';
import { useTokens } from '../theme';
import { alert, measure, openMenu } from './overlay';
import { tilde } from './pickers';
import { freshCwd } from '../fresh-chat';

/** Why this computer cannot follow main, in the reader's words. A blocker is
 *  shown instead of a dead button: the reason it cannot update is the useful
 *  part, and "uncommitted changes here" is something only the person reading
 *  it can resolve. */
const BLOCKER: Record<string, Key> = {
  'not a git checkout': 'updNoRepo', 'already up to date': 'updClean',
  'uncommitted changes': 'updDirty', 'unpushed commits': 'updAhead',
  'a turn is running': 'updBusy',
};

function uptime(s: number): string {
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  const u = (n: number, k: Key) => `${n}${t(k)}`;
  return d > 0 ? `${u(d, 'unitDay')} ${u(h, 'unitHour')}` : `${u(h, 'unitHour')} ${u(m, 'unitMin')}`;
}

/** What belongs to the computer this phone is holding, inside its card on the
 *  Computers tab: where new chats open, when quiet ones are archived, whether
 *  the phone may take the direct LAN shortcut to it, whether its Divan is up
 *  to date, and what it is. All but the shortcut is kept on the computer
 *  (config.toml), so the phone and the web panel agree; the shortcut is this
 *  phone's own trust in its network. */
export function ComputerSettings({ onRemove }: { onRemove?: (id: string, name: string) => void }) {
  const T = useT();
  const tok = useTokens();
  const conn = useStore((s) => s.conn);
  const hostInfo = useStore((s) => s.hostInfo);
  const updateStatus = useStore((s) => s.updateStatus);
  const checkUpdate = useStore((s) => s.checkUpdate);
  const applyUpdate = useStore((s) => s.applyUpdate);
  const refreshHost = useStore((s) => s.refreshHost);
  const online = conn === 'online';
  // The computer in front: when it changes, its folders and its archive are read again.
  const held = useStore((s) => s.host?.id);
  const heldName = useStore((s) => s.host?.name) ?? '';
  const pairing = useStore((s) => s.hosts?.find((h) => h.id === s.host?.id));
  const [updBusy, setUpdBusy] = useState(false);
  useEffect(() => { if (online) { void refreshHost().catch(() => {}); const t = setInterval(() => void refreshHost().catch(() => {}), 30000); return () => clearInterval(t); } }, [online, refreshHost]);
  // Ask the computer where it stands the moment this is open. `refresh` makes
  // it talk to GitHub, which is why it happens here and not on a timer.
  useEffect(() => { if (online) void checkUpdate(true).catch(() => {}); }, [online, checkUpdate]);
  const err = (e: any) => alert(T('error'), e.message);
  const pickFrom = async (ref: React.RefObject<View | null>, items: { value: string; label: string }[],
                          now: string | null, onPick: (v: string) => void) => {
    const anchor = await measure(ref);
    openMenu({ anchor, align: 'right', items: items.map((o) => ({ label: o.label, checked: o.value === now, onPress: () => onPick(o.value) })) });
  };

  // Where new chats open: the computer's answer, so the web panel's New chat
  // opens there too. The first root, then every folder it lists.
  const projects = useStore((s) => s.projects);
  const loadProjects = useStore((s) => s.loadProjects);
  const setDefaultCwd = useStore((s) => s.setDefaultCwd);
  useEffect(() => { if (online) void loadProjects().catch(() => {}); }, [online, held, loadProjects]);
  const folderRef = React.useRef<View>(null);
  const folderNow = hostInfo?.default_cwd_chosen ? freshCwd(hostInfo) : '';
  const firstRoot = hostInfo?.roots?.[0];
  const folderChoices = [
    { value: '', label: firstRoot ? `${T('stFirstRoot')} · ${tilde(firstRoot)}` : T('stFirstRoot') },
    ...(projects ?? []).map((p) => ({ value: p.path, label: tilde(p.path) })),
  ];

  // How long a chat may be quiet before the computer archives it.
  const [archiveH, setArchiveH] = useState<number | null>(hostInfo?.auto_archive_h ?? null);
  useEffect(() => { if (hostInfo?.auto_archive_h != null) setArchiveH(hostInfo.auto_archive_h); }, [hostInfo?.auto_archive_h]);
  const archiveRef = React.useRef<View>(null);
  useEffect(() => {
    if (!online) return;
    client.call<{ hours: number }>('chat.autoarchive', {}).then((r) => setArchiveH(r.hours)).catch(() => {});
  }, [online, held]);
  const setArchive = (hours: number) => {
    client.call<{ hours: number }>('chat.autoarchive', { hours }).then((r) => setArchiveH(r.hours)).catch(err);
  };
  const archiveChoices = [...new Set([...ARCHIVE_CHOICES, ...(archiveH == null ? [] : [archiveH])])]
    .sort((a, b) => a - b).map((h) => ({ value: String(h), label: archiveLabel(h, T) }));

  if (!hostInfo) return null;
  return (
    <View>
      <View ref={folderRef} collapsable={false}>
        <ListRow title={T('stDefaultFolder')}
          meta={freshCwd(hostInfo) ? tilde(freshCwd(hostInfo)!) : '–'}
          onPress={online ? () => void pickFrom(folderRef, folderChoices, folderNow ?? '',
            (v) => void setDefaultCwd(v || null).catch(err)) : undefined} />
      </View>
      <View ref={archiveRef} collapsable={false}>
        <ListRow title={T('autoArchive')}
          meta={archiveH == null ? '–' : archiveLabel(archiveH, T)} monoMeta={false}
          onPress={online ? () => void pickFrom(archiveRef, archiveChoices, archiveH == null ? null : String(archiveH),
            (v) => setArchive(Number(v))) : undefined} />
      </View>
      {/* A link pairing always uses pinned TLS, so it has no shortcut to trust.
          Turning it on is asked first: it drops transport encryption. */}
      {!!pairing && !pairing.link && (
        <ListRow chevron={false} title={T('lanShortcut')} note={T('lanShortcutNote')}
          right={<Switch label={T('lanShortcut')} value={pairing.lanTrusted === true} onChange={(on) => {
            const save = () => { void useStore.getState().setLanTrusted(pairing.id, on).catch(err); };
            if (!on) { save(); return; }
            alert(T('lanTrustTitle', { name: pairing.name }), T('lanTrustBody'), [
              { text: T('cancel'), style: 'cancel' }, { text: T('lanTrustConfirm'), onPress: save },
            ]);
          }} />} />
      )}
      {!!updateStatus?.repo && (
        <Software status={updateStatus} busy={updBusy} onUpdate={async () => {
          setUpdBusy(true);
          const r = await applyUpdate();
          setUpdBusy(false);
          if (!r.ok && r.error) alert(T('software'), T('updFailed', { e: r.error }));
        }} />
      )}
      <ListRow chevron={false} title={T('stAbout')}
        note={[T('stAboutNote', { os: `${hostInfo.os} ${hostInfo.os_version}`, v: hostInfo.daemon_version,
                                   up: uptime(hostInfo.uptime_s), n: String(hostInfo.active_sessions) }),
               ...hostInfo.roots.map(tilde)].join('\n')}
        noteMono noteLines={1 + hostInfo.roots.length} />
      {/* The card's long-press removes it too; this is the same thing said in
          words, for the computer in hand. */}
      {!!onRemove && !!held && (
        <View style={{ flexDirection: 'row', paddingTop: 10, borderTopWidth: 1, borderTopColor: tok.line }}>
          <RowButton face="danger" label={T('revokeDevice')} onPress={() => onRemove(held, heldName)} />
        </View>
      )}
    </View>
  );
}

/** Where this computer's checkout stands against main, and the one button that
 *  moves it: one row, and a second only when something is in the way or
 *  waiting. */
function Software({ status, busy, onUpdate }: { status: UpdateStatus; busy: boolean; onUpdate: () => void }) {
  const T = useT();
  const behind = status.behind ?? 0;
  // "already up to date" cannot be a blocker here — we are behind.
  const blocking = (status.blockers ?? []).filter((b) => b !== 'already up to date');
  const local = `${status.local?.commit ?? '–'}${status.local?.branch ? ` · ${status.local.branch}` : ''}`
    + ` · ${T(status.auto ? 'autoOn' : 'autoOff')}`;
  const why = blocking.map((b) => (BLOCKER[b] ? T(BLOCKER[b]) : b)).join(' · ');
  // What went wrong last, an update that would not install included: said
  // beside Update now, which stays, since asking again is an attempt.
  const trouble = !blocking.length && status.error ? status.error : null;
  return (
    <>
      <ListRow chevron={false} title={T('software')} note={local} noteMono
        meta={behind > 0 ? T('behindN', { n: String(behind) }) : T('upToDate')}
        tone={behind > 0 ? 'amber' : 'run'}
        right={behind > 0 && !blocking.length
          ? <RowButton face="ink" label={busy ? T('updating') : T('updateNow')} busy={busy} onPress={onUpdate} />
          : undefined} />
      {behind > 0 && (blocking.length > 0 || !!trouble || !!status.remote?.subject) && (
        <ListRow chevron={false} icon={blocking.length ? 'block' : 'download'}
          title={T(blocking.length ? 'sgBlocked' : 'sgWaiting')}
          note={blocking.length ? T('cantUpdate', { why })
            : trouble ?? T('latest', { s: status.remote?.subject ?? '' })}
          noteLines={3} />
      )}
    </>
  );
}
