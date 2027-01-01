import { useEffect, useRef, useState } from 'react';
import { poolGet, poolSet } from '../lib/actions';
import { onAnyEvent, useFleet } from '../lib/fleet';
import { T } from '../lib/theme';
import { t, locale as uiLocale } from '../lib/i18n';
import type { PoolView } from '../lib/protocol';
import { Card, Choice, SectionHeader } from '../ui/divan';
import { mono } from '../ui/kit';

/** When a sign-in that is out comes back, with the day when it is not today:
 *  the weekday within the week, the date after that. A weekly window can keep
 *  a sign-in away for days. */
function backAt(at: number, now = Date.now()): string {
  const d = new Date(at * 1000);
  const time = d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' });
  if (d.toDateString() === new Date(now).toDateString()) return time;
  const day = at * 1000 - now < 6 * 86_400_000 ? d.toLocaleDateString(uiLocale(), { weekday: 'short' })
    : d.toLocaleDateString(uiLocale(), { day: 'numeric', month: 'short' });
  return `${day} ${time}`;
}

/** The pool: what happens when a sign-in runs out mid-turn.
 *
 *  It is the one setting on this page that is about *tomorrow morning* rather
 *  than about today: with it on, a chat whose account is spent carries on on
 *  the next one in the order rather than stopping; with it off, the limit is
 *  the limit. The phone has had this since it had accounts; the panel could
 *  read every plan's percentage and not say what the computer would do at the
 *  end of one.
 *
 *  The general threshold is editable here; named window overrides are shown
 *  separately and remain unchanged when that general threshold changes.
 */
export function Pool({ hosts, order }: {
  hosts: ReturnType<typeof useFleet.getState>['hosts'];
  order: string[];
}) {
  // One computer's pool: the one in focus, because the pool is a setting of the
  // machine that runs the chats rather than of the fleet.
  const focus = useFleet((s) => s.focus);
  const hostKey = focus && hosts[focus] ? focus : order.find((k) => hosts[k]?.status === 'online') ?? null;
  const slot = hostKey ? hosts[hostKey] : null;
  if (!hostKey || !slot) return null;
  return <HostPool key={`${hostKey}:${slot.status}:${slot.lastOnline ?? 0}`}
    hostKey={hostKey} slot={slot} />;
}

function HostPool({ hostKey, slot }: {
  hostKey: string;
  slot: ReturnType<typeof useFleet.getState>['hosts'][string];
}) {
  const [view, setView] = useState<PoolView | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  useEffect(() => {
    if (!hostKey || slot?.status !== 'online') return;
    let mine = true;
    poolGet(hostKey)
      // A computer too old to know the pool answers the way it answers
      // anything it does not know — with nothing in it. That is not a pool
      // that is off, so it is drawn as a question nobody answered.
      .then((r) => { if (mine) { setView(r?.settings ? r : null); setFailed(null); } })
      .catch((e) => { if (mine) setFailed(e?.message ?? t('poolThatComputerDidNot')); });
    return () => { mine = false; };
  }, [hostKey, slot?.status]);

  // The daemon tells everybody when the pool moves, including the client that
  // moved it: one answer, one shape, no local copy to drift.
  useEffect(() => onAnyEvent((k, ev) => {
    if (k !== hostKey || ev.event !== 'pool.updated') return;
    const next = ev.data as PoolView;
    if (next?.settings) setView(next);
  }), [hostKey]);

  const set = async (patch: Record<string, any>) => {
    if (!view || slot.status !== 'online' || pending.current || !alive.current) return;
    pending.current = true;
    setBusy(true);
    setFailed(null);
    try {
      const r = await poolSet(hostKey, patch);
      if (alive.current && r?.settings) setView(r);
    }
    catch (e: any) { if (alive.current) setFailed(e?.message ?? t('poolThatDidNotReach')); }
    finally { pending.current = false; if (alive.current) setBusy(false); }
  };

  if (!hostKey) return null;
  const on = !!view?.settings.enabled;
  const threshold = Number(((view?.settings.threshold ?? 0.99) * 100).toFixed(4));
  const blocked = (view?.accounts ?? []).filter((a) => a.blocked);

  return (
    <Card>
      <SectionHeader
        title={t('poolWhenASignIn')}
        note={slot?.info?.name ?? hostKey}
        right={view ? (on ? t('poolTriesAnotherEligibleSign') : t('poolTheTurnStops')) : undefined}
        tone={on ? 'run' : undefined}
      />
      {failed ? (
        <div style={{ ...mono, fontSize: 11.5, color: T.red }}>{failed}</div>
      ) : !view?.settings ? (
        <div style={{ ...mono, fontSize: 11.5, color: T.ink3 }}>
          {slot?.status === 'online' ? t('poolThisComputerHasNot')
            : t('poolNotAskedWhileThat')}
        </div>
      ) : (
        <fieldset disabled={busy || slot.status !== 'online'} style={{ border: 0, padding: 0, margin: 0, display: 'grid', gap: 12, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <Choice
              label={t('poolWhetherThePoolIs')} value={on ? 'on' : 'off'}
              options={[{ key: 'on', label: t('poolOn') }, { key: 'off', label: t('poolOff') }]}
              onChange={(v) => void set({ enabled: v === 'on' })}
            />
            <span style={{ fontSize: 13, color: T.ink2 }}>{t('poolGeneralThreshold')}</span>
            <Choice
              label={t('poolGeneralThreshold')}
              value={String(threshold)}
              options={[...new Set([70, 80, 90, threshold])].sort((a, b) => a - b)
                .map((n) => ({ key: String(n), label: `${n}%` }))}
              onChange={(v) => void set({ threshold: Number(v) / 100 })}
            />
          </div>
          <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>
            {t('poolGeneralThresholdHint')}
          </div>
          {Object.entries(view.settings.thresholds ?? {}).map(([window, value]) => (
            <div key={window} style={{ fontSize: 13, color: T.ink2 }}>
              {t('poolWindowThreshold', { window: window.replace(/_/g, ' '),
                value: Number((value * 100).toFixed(4)) })}
            </div>
          ))}
          {!!blocked.length && (
            <div style={{ ...mono, fontSize: 11.5, color: T.ink3 }}>
              {blocked.map((a) => t('poolIsOut', { label: a.label, v1: a.until ? ` until ${backAt(a.until)}` : '' }))
                .join(' · ')}
            </div>
          )}
        </fieldset>
      )}
    </Card>
  );
}
