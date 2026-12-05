/** Quota thresholds: when a thin plan is said in amber, and when the panel
 *  stops starting work.
 *
 *  Web15 W11 — a sentence, three sliders, and one mono line under them saying
 *  what the numbers are measured against. Two of the three are settings; the
 *  third is a statement.
 *
 *  **What a threshold is for.** A share of a plan window is not a warning on its
 *  own: the panel has to be told where "getting low" is. Warning is this
 *  browser's — every place quota is said, said in amber — and stopping is this
 *  panel's, because dropping a card into In Progress is what starts a worker and
 *  it is the panel that does the dropping. Pausing an agent that is already
 *  running is neither: a machine with nothing left stops its own agents where
 *  they are and starts them again at reset, which is why that row is a fact with
 *  a fixed number on it rather than a slider that would do nothing.
 *
 *  The two that are settings take effect the moment they move — the fleet's
 *  standing above them is read against them, and so are the machines page, the
 *  drawer's own dot and the board's refusal to start a card.
 */
import { clock } from '../lib/overview';
import type { DivanView } from '../lib/divan';
import { PAUSE_AT, pct, quotaVerdict, useThresholds } from '../lib/machine';
import { T } from '../lib/theme';
import { Card, SectionHeader, Slider, Tag } from '../ui/divan';
import { mono } from '../ui/kit';
import { t } from '../lib/i18n';

export function Quota({ view }: { view: DivanView }) {
  const { thresholds, setThreshold } = useThresholds();
  const verdict = quotaVerdict(view.quota, thresholds);
  const resets = view.quota.resets_at;

  return (
    <>
      <SectionHeader kind="page" title={t('shellQuotaThresholds')} />
      <div style={{ fontSize: 14.5, lineHeight: 1.5, color: T.ink2, maxWidth: 560 }}>
        {t('quotaWhenTheAgentQuota')}
      </div>

      <Card>
        <Slider
          label={t('quotaWarnOnTheSystem')}
          value={thresholds.warn} format={pct}
          onChange={(v) => setThreshold({ warn: v })}
          note={t('quotaEveryReadingOfThe')}
        />
      </Card>

      <Card>
        <Slider
          label={t('quotaStopStartingNewTickets')}
          value={thresholds.stop} format={pct}
          onChange={(v) => setThreshold({ stop: v })}
          note={t('quotaACardDroppedInto')}
        />
      </Card>

      <Card>
        <Slider
          label={t('quotaPauseRunningAgentsAt')}
          value={PAUSE_AT} format={pct}
          note={t('quotaTheMachinesDoThis')}
        />
      </Card>

      <Card>
        <SectionHeader title={t('quotaWhereTheFleetStands')} right={verdict.says} tone={verdict.tone} />
        <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>{verdict.body}</div>
        <div style={{ display: 'flex', gap: 8 }}>
          <Tag label={t('quotaWarn', { pct: pct(thresholds.warn) })} tone="ink3" />
          <Tag label={t('quotaStop', { pct: pct(thresholds.stop) })} tone="ink3" />
          <Tag label={t('quotaPause', { pct: pct(PAUSE_AT) })} tone="ink3" />
        </div>
      </Card>

      <div style={{ ...mono, fontSize: 12.5, color: T.ink3 }}>
        {resets ? t('quotaTheRoomiestWindowResets', { clock: clock(resets) }) : t('quotaNoWindowHasBeen')}
        {' · '}
        {view.quota.spentMachines.length
          ? t('quotaOutOfQuota', { v1: view.quota.spentMachines.join(', ') })
          : t('quotaMachine', { length: view.hosts.length, v1: view.hosts.length === 1 ? '' : 's' })}
      </div>
    </>
  );
}
