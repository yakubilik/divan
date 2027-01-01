/** Admin: what is under this installation rather than in front of it — the
 *  update, the logs, the keys, the folders an agent may open and what it has all
 *  cost.
 *
 *  Web15 W17 is a list of cards, each one a thing, a grey line saying what it
 *  is, a word for where it stands and one button. That shape is here exactly;
 *  what the rows are is the difference.
 *
 *  TODO(daemon): four of the frame's rows have nothing behind them and are left
 *  off rather than faked — nightly backups to a cloud (there is no cloud and no
 *  backup request), agent logs kept ninety days and offered as a download (the
 *  wall has them, the daemon has no export), data retention as a setting, and a
 *  monthly agent budget in euros. `Remove a project` is left off for the same
 *  reason: `divan.project.delete` does not exist. What is here instead is every
 *  administrative fact this panel can actually answer, and each row's button
 *  opens the page that does that job.
 */
import { useEffect, useState } from 'react';
import { cost } from '../lib/format';
import { adminLines, signIns, signInsWanting, type AdminSource } from '../lib/machine';
import { sources } from '../lib/account-display';
import { useFleet } from '../lib/fleet';
import type { HostInfo } from '../lib/protocol';
import { updateWaiting, type View } from '../lib/shell';
import { T } from '../lib/theme';
import { Button, Card, EmptyState, Row, SectionHeader, Tag } from '../ui/divan';
import { glyph } from '../ui/kit';
import { t } from '../lib/i18n';

export function Admin({ now, onView }: { now: number; onView: (view: View, part?: string | null) => void }) {
  const hosts = useFleet((s) => s.hosts);
  const order = useFleet((s) => s.order);
  const focus = useFleet((s) => s.focus);
  const call = useFleet((s) => s.call);
  const key = (focus && hosts[focus]) ? focus : (order.length ? order[0] : null);
  const slot = key ? hosts[key] : null;
  const loadedChats = slot?.chats.length ?? 0;
  const loadedSpend = slot?.chats.reduce((n, c) => n + (c.total_cost_usd || 0), 0) ?? 0;
  const [freshTotals, setFreshTotals] = useState<{ key: string; chats: number; spend: number } | null>(null);

  useEffect(() => {
    if (!key || slot?.status !== 'online' || typeof call !== 'function') return;
    let alive = true;
    call<HostInfo>(key, 'host.info', {})
      .then((info) => {
        if (!alive) return;
        if (typeof info?.total_chats === 'number' && typeof info?.total_cost_usd === 'number') {
          setFreshTotals({ key, chats: info.total_chats, spend: info.total_cost_usd });
        } else {
          setFreshTotals(null);
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [key, slot?.status, loadedChats, loadedSpend, call]);

  if (!slot || !key) {
    return (
      <EmptyState
        title={t('adminNothingToAdministerYet')}
        body={t('adminAdminIsAboutA')}
        actions={<Button label={t('shellMachines')} onClick={() => onView('machines')} />}
      />
    );
  }

  // Nothing on this page asks for `account.list` — the place around it does,
  // on the way in (`screens/Machine.tsx`) — so an empty list here is a computer
  // that has not answered yet, and this row says that rather than `0`.
  const list = sources(hosts, [key]);
  const rows = signIns(list, now, () => '', () => '');
  const read = list.some((s) => s.accounts.length > 0);
  const totals = freshTotals?.key === key
    ? freshTotals
    : (typeof slot.info?.total_chats === 'number' && typeof slot.info?.total_cost_usd === 'number'
      ? { chats: slot.info.total_chats, spend: slot.info.total_cost_usd }
      : null);
  const source: AdminSource = {
    machine: slot.info?.name || slot.cfg.name,
    online: slot.status === 'online',
    behind: slot.info?.update?.behind ?? 0,
    webStale: slot.info?.update?.web?.stale === true,
    update: updateWaiting(slot.info?.update),
    version: slot.info?.release?.version || slot.info?.daemon_version || '',
    roots: slot.info?.roots?.length ?? 0,
    signIns: read ? rows.length : null,
    wantingSignIns: signInsWanting(rows),
    chats: totals ? totals.chats : loadedChats,
    spend: totals ? totals.spend : loadedSpend,
    partial: !totals && !!slot.archiveMore,
    folders: slot.projects.length,
  };

  return (
    <>
      <SectionHeader
        kind="page" title={t('shellAdmin')} note={t('adminTheUpdateTheLogs')}
        right={source.machine}
      />

      <Card inset={false} style={{ padding: '4px 0' }}>
        {adminLines(source, cost).map((line, i) => (
          <Row
            key={line.key} first={i === 0}
            icon={glyph(ICON[line.key] ?? 'layout')}
            title={line.title} note={line.note}
            right={
              <span style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <Tag label={line.says} tone={line.tone} />
                <Button small face="outline" label={line.action}
                  onClick={() => onView(line.goes as View, line.part)} />
              </span>
            }
          />
        ))}
      </Card>

      <div style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3, maxWidth: 560 }}>
        {t('adminEverythingAboveIsOn', { machine: source.machine })}
      </div>
    </>
  );
}

const ICON: Record<string, string> = {
  update: 'download', logs: 'terminal', keys: 'key',
  folders: 'folder', roots: 'shield', spend: 'bolt',
};
