/** Update: what each computer is running, and whether it matches origin/main.
 *
 *  Two things ship from this repository and they come apart on their own. The
 *  daemon is an editable install, so a pull is the update. The panel is build
 *  output that is not in git, so a pull does nothing to it and the browser goes
 *  on being served whatever was built here last. On a computer nobody sits in
 *  front of, the gap is invisible and grows.
 *
 *  So a computer is one card: a head that says which machine and what it is
 *  running, five rows of where it stands, and the notes it has to raise. The
 *  shape is Web15 W17's — a list of rows, each a thing, a grey line saying what
 *  it is, a word for where it stands and one button — one level under Admin,
 *  which is the row that opens it.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { T } from '../lib/theme';
import { Icon, P, Spinner, mono } from '../ui/kit';
import { Button, Card, EmptyState, Note, Row, SectionHeader, StatusDot } from '../ui/divan';
import type { Tone } from '../lib/theme';
import { ago, uptime } from '../lib/format';
import { daemonStatus } from '../lib/actions';
import { hostName, onAnyEvent, useFleet, type HostSlot } from '../lib/fleet';
import { locale as uiLocale, t } from '../lib/i18n';
import type {
  DaemonStatus, LastUpdate, PanelBuild, Release, Restarting, RestartResult, UpdateResult,
  UpdateStatus,
} from '../lib/protocol';

const IC = {
  refresh: 'M20 11a8 8 0 1 0-2.3 5.6M20 5v6h-6',
  cloud: 'M7 18a4 4 0 0 1 .4-8 5 5 0 0 1 9.5 1.2A3.5 3.5 0 0 1 16.5 18z',
  history: 'M12 4a8 8 0 1 1-7.7 10M12 8v4l3 2M4 5v5h5',
  power: 'M12 4v7M7.5 6.5a7 7 0 1 0 9 0',
};

/** A day and a clock, for the two rows where "3h ago" is not enough — you want
 *  to know whether the restart was last night or during the deploy. */
function stamp(ts: number | null | undefined): string {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return '';
  const d = new Date(n * 1000);
  return `${d.toLocaleDateString(uiLocale(), { day: 'numeric', month: 'short' })} `
    + d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' });
}

/** What this computer calls itself. Falls back to the packaged constant, which
 *  is the honest answer on an install with no git to ask — and is marked as
 *  such, because a constant is exactly what cannot tell two computers apart. */
function versionLabel(rel: Release | null | undefined, packaged: string | undefined): string {
  if (rel?.version) return rel.version + (rel.dirty ? ` · ${t('wordDirty')}` : '');
  if (rel && rel.commit) return t('wordUntagged');
  return packaged ? t('updateVPackaged', { packaged }) : t('updateNoVersionReported');
}

/** Where one computer stands, as the three sentences worth reading. The tone is
 *  the design's own: green for running, amber for something held, red for
 *  something broken, grey for nothing to say. */
interface Verdict { tone: Tone; text: string }

function daemonVerdict(st: UpdateStatus | null, slot: HostSlot): Verdict {
  if (slot.status !== 'online') return { tone: 'ink3', text: t('offline') };
  if (!st) return { tone: 'ink3', text: t('updateNotCheckedYet') };
  if (!st.repo) return { tone: 'ink3', text: t('updateNotAGitCheckout') };
  if (st.local?.dirty) {
    const n = st.local.dirty_files ?? 0;
    return { tone: 'amber', text: t('updateUncommittedFileHeld', { n, v1: n === 1 ? '' : 's' }) };
  }
  if (st.ahead > 0) return { tone: 'amber', text: t('updateUnpushedCommitHeld', { ahead: st.ahead, v1: st.ahead === 1 ? '' : 's' }) };
  if (st.behind > 0) return { tone: 'amber', text: t('updateCommitBehindOriginMain', { behind: st.behind, v1: st.behind === 1 ? '' : 's' }) };
  if (st.restart_pending) return { tone: 'amber', text: t('updateHeld') };
  return { tone: 'run', text: t('updateOnOriginMain') };
}

function panelVerdict(web: PanelBuild | null | undefined): Verdict {
  if (!web) return { tone: 'ink3', text: t('machineNotReported') };
  if (!web.built) return { tone: 'red', text: t('updateNeverBuiltOnThis') };
  if (!web.npm) return { tone: 'ink3', text: t('updateNoNpmHereCannot') };
  if (web.stale === true) return { tone: 'amber', text: web.reason || t('updateBehindTheDaemon') };
  if (web.stale === null) return { tone: 'amber', text: web.reason || t('updateBuiltByHandCannot') };
  return { tone: 'run', text: t('updateBuiltFromThisCommit') };
}

/** Covers the daemon's npm install, panel build and Python install limits so
 *  a slow rebuild does not time out on the client while the daemon is still working. */
const APPLY_TIMEOUT_MS = 45 * 60 * 1000;

const isRetryableHold = (blocker: string): boolean =>
  /^the update to .+ failed; waiting for a newer commit$/.test(blocker);

/** The mono line under a row's title: the facts behind the verdict, in the
 *  order they are worth reading, with nothing standing in for what is missing. */
const detail = (...parts: (string | number | null | undefined | false)[]): string =>
  parts.filter(Boolean).join(' · ');

/** One computer. Each card owns its own status and its own button: they update
 *  one at a time, and a machine that is offline or mid-restart must not be able
 *  to freeze the others' rows. */
function HostCard({ hostKey, slot }: { hostKey: string; slot: HostSlot }) {
  const call = useFleet((s) => s.call);
  const [st, setSt] = useState<UpdateStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [applying, setApplying] = useState(false);
  const [result, setResult] = useState<UpdateResult | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [restart, setRestart] = useState<Restarting | null>(null);
  /** What a restart would cost right now, asked before anybody presses it. The
   *  daemon has always been able to say; the panel used to find out afterwards,
   *  from the answer to the restart itself — which is a minute too late to
   *  decide not to. */
  const [cost, setCost] = useState<DaemonStatus | null>(null);
  const [asking, setAsking] = useState(false);
  const reconnected = useRef(false);
  const restartSeq = useRef(0);

  const online = slot.status === 'online';
  const name = hostName(slot);

  const check = useCallback(async (refresh: boolean) => {
    if (!online) return;
    setChecking(true);
    setFailed(null);
    try {
      setSt(await call<UpdateStatus>(hostKey, 'update.status', { refresh }));
    } catch (e: any) {
      // A daemon older than update.status is the likely cause, and it is not
      // an error anyone can act on — it is simply a computer this screen
      // cannot speak to yet.
      setFailed(String(e?.message ?? e));
    } finally {
      setChecking(false);
    }
  }, [call, hostKey, online]);

  // Cheap read on arrival, one round trip to the remote when someone is
  // actually looking at the screen. `check` is the expensive half.
  useEffect(() => { void check(true); }, [check]);

  // The daemon announces on its own schedule too — it is the one holding the
  // fetch loop, and an update it applied by itself should not leave this
  // screen claiming work is still pending.
  useEffect(() => onAnyEvent((k, ev) => {
    if (k !== hostKey) return;
    if (ev.event === 'update.available') setSt((cur) => ({ ...(cur ?? {} as UpdateStatus), ...ev.data }));
    if (ev.event === 'update.applied') void check(false);
    // The daemon narrates its own shutdown. `cancelled` is the one worth
    // clearing on: the machine is staying, and leaving a banner up would say
    // otherwise.
    if (ev.event === 'daemon.restarting') {
      setRestart(ev.data as Restarting);
      if (ev.data?.state === 'cancelled') setTimeout(() => setRestart(null), 6000);
    }
  }), [hostKey, check]);

  // A restart is a gap, not a fault: the socket closes on purpose and comes
  // back a second or two later. Re-read update.status on reconnect; whether a
  // drain is still waiting is read from daemon.status below.
  useEffect(() => {
    if (slot.status !== 'online') {
      reconnected.current = true;
      return;
    }
    if (restart && restart.state !== 'cancelled') {
      void check(false);
    }
  }, [slot.status]);

  const cancelled = restart?.state === 'cancelled';
  useEffect(() => {
    if (!online) { setCost(null); return; }
    let mine = true;
    const seq = restartSeq.current;
    const afterReconnect = reconnected.current;
    reconnected.current = false;
    daemonStatus(hostKey)
      .then((r) => {
        if (!mine) return;
        setCost(r?.supervisor ? r : null);
        if (seq !== restartSeq.current) return;
        const d = r?.draining as (DaemonStatus['draining'] & { force?: boolean; pending?: DaemonStatus['pending'] }) | null | undefined;
        if (d) {
          const forced = Boolean(d.forced ?? d.force);
          const pending = r.pending ?? d.pending ?? [];
          const nextState = forced || !pending.length ? 'stopping' : 'draining';
          setRestart((cur) => {
            if (cur?.state === nextState && cur.pending.length === pending.length && cur.deadline === d.deadline) {
              return cur;
            }
            return { state: nextState, reason: d.reason, pending, deadline: d.deadline, forced };
          });
        } else {
          setRestart((cur) => (cur && cur.state !== 'cancelled' ? null : cur));
        }
      })
      // An older daemon has no answer for this, which is not a restart that
      // costs nothing — it is a question that was not answered, and the button
      // says as much as it ever did.
      .catch(() => {
        if (!mine) return;
        setCost(null);
        if (afterReconnect && seq === restartSeq.current) {
          setRestart((cur) => (cur && cur.state !== 'cancelled' ? null : cur));
        }
      });
    return () => { mine = false; };
  }, [hostKey, online, slot.info?.started_at, cancelled]);

  useEffect(() => {
    if (!online || applying || !st?.busy) return;
    const timer = setInterval(() => { void check(false); }, 3000);
    return () => clearInterval(timer);
  }, [online, applying, st?.busy, check]);

  const apply = async () => {
    setApplying(true);
    setResult(null);
    setFailed(null);
    try {
      const r = await call<UpdateResult>(hostKey, 'update.apply', {}, APPLY_TIMEOUT_MS);
      setResult(r);
      // A pull ends with the daemon exiting, so there is nothing to re-read:
      // the socket is about to drop and the reconnect brings the new commit
      // back by itself. A panel-only rebuild does not restart anything, so
      // that one does need asking again.
      if (!r.restarting) await check(false);
    } catch (e: any) {
      let stillBusy = false;
      try {
        const cur = await call<UpdateStatus>(hostKey, 'update.status', { refresh: false });
        setSt(cur);
        stillBusy = !!cur?.busy;
      } catch { /* connection unavailable */ }
      if (!stillBusy) setFailed(String(e?.message ?? e));
    } finally {
      setApplying(false);
    }
  };

  const ask = async (force: boolean) => {
    const seq = ++restartSeq.current;
    setAsking(true);
    setFailed(null);
    try {
      const r = await call<RestartResult>(hostKey, 'daemon.restart', { force });
      if (seq !== restartSeq.current) return;
      const forced = Boolean((r as { force?: boolean; forced?: boolean }).forced ?? (r as { force?: boolean }).force ?? force);
      const pending = r.pending ?? [];
      // Nothing to wait for means it is already going; an already-draining
      // daemon answers with `already: true` and its pending list.
      if (r.draining || (r.already && !forced && pending.length > 0)) {
        setRestart({ state: 'draining', pending, deadline: r.deadline, reason: r.reason, forced: false });
      } else if (!r.draining) {
        setRestart({ state: 'stopping', pending: [], forced });
      }
    } catch (e: any) {
      setFailed(String(e?.message ?? e));
    } finally { setAsking(false); }
  };

  const cancelRestart = async () => {
    try { await call(hostKey, 'daemon.restart.cancel', {}); }
    catch (e: any) { setFailed(String(e?.message ?? e)); }
  };

  const draining = restart?.state === 'draining';
  const stopping = restart?.state === 'stopping';

  const local = st?.local;
  const web = st?.web;
  // Either source will do: update.status reads it fresh, host.info carries it
  // from the moment this computer connected. A screen opened before the first
  // check should still say when the machine last moved.
  const last: LastUpdate | null = st?.last_update ?? slot.info?.last_update ?? null;
  const dv = daemonVerdict(st, slot);
  const pv = panelVerdict(web);
  // The daemon row already spells out a dirty tree and unpushed commits, in
  // more detail than a blocker line can. Only what nothing else on the card
  // says is worth a second sentence.
  const blockers = (st?.blockers ?? []).filter(
    (b) => b !== 'already up to date' && b !== 'uncommitted changes' && b !== 'unpushed commits',
  );
  const held = (st?.blockers ?? []).some((b) => b !== 'already up to date' && !isRetryableHold(b));
  const current = !!st && st.repo && st.behind <= 0 && web?.stale === false && !st.restart_pending;
  const busy = applying || !!st?.busy;
  const version = versionLabel(st?.release ?? slot.info?.release, slot.info?.daemon_version);

  const origin: Verdict = !online ? { tone: 'ink3', text: t('updateNotAskedWhileOffline') }
    : st?.error ? { tone: 'red', text: t('wordUnreachable') }
      : st?.remote ? { tone: 'run', text: t('wordReachable') }
        : { tone: 'ink3', text: t('updateNotCheckedYet') };

  return (
    <Card inset={false}>
      <Row
        first
        lead={<StatusDot state={online ? 'running' : 'quiet'} hollow={!online} />}
        title={name} mark
        note={detail(version, !online ? t('offline')
          : slot.info ? t('upFor', { span: uptime(slot.info.uptime_s) }) : t('updateNoUptimeReported'),
          st?.checked_at && t('checkedAgo', { ago: ago(st.checked_at) }),
          st?.auto === false && t('updateAutoUpdateOff'))}
        right={
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Button
              small face="outline" label={checking ? t('updateChecking') : t('updateCheck')}
              disabled={!online || checking || busy}
              onClick={() => void check(true)}
            />
            <Button
              small face={current || held ? 'outline' : 'ink'}
              label={busy ? t('updateUpdating') : current ? t('updateUpToDate') : t('shellUpdate')}
              disabled={!online || busy || checking || !st?.repo || current || held}
              title={held ? (st?.blockers ?? []).join(' · ') : undefined}
              onClick={apply}
            />
          </span>
        }
      />

      <Row
        icon={P.cpu} title={t('daemon')} meta={dv.text} tone={dv.tone}
        note={detail(version, (st?.running ?? local)?.commit, local?.branch, (st?.running ?? local)?.subject)}
      />

      <Row
        icon={P.layout} title={t('updateWebPanel')} meta={pv.text} tone={pv.tone}
        note={detail(web?.sha ?? (web?.built ? t('wordUnstamped') : null),
          web?.built_at && t('builtAgo', { ago: ago(web.built_at) }),
          web && !web.npm && t('updateNpmMissing')) || t('updateThisComputerHasNot')}
      />

      <Row
        icon={IC.cloud} title={t('updateOriginMain')} meta={origin.text} tone={origin.tone}
        note={detail(st?.remote?.commit, st?.latest && t('latestVersion', { v: st.latest }), st?.remote?.subject)
          || t('updateNothingHasBeenRead')}
      />

      <Row
        icon={IC.history} title={t('updateLastUpdate')}
        meta={!last ? t('updateNeverOnThisComputer') : last.error ? t('updateFinishedWithAProblem') : ago(last.at)}
        tone={!last ? 'ink3' : last.error ? 'amber' : 'run'}
        note={last
          ? detail(stamp(last.at), last.pulled && last.from && `${last.from} → ${last.to}`,
            [last.pulled ? 'daemon' : null, last.web ? 'panel' : null, ...(last.upgraded ?? [])]
              .filter(Boolean).join(' + ')
              || t('updateNothingMoved'),
            last.version, last.error)
          : t('updateNothingHasBeenPulled')}
      />

      <Row
        icon={IC.power} title={t('updateLastRestart')}
        meta={slot.info?.started_at ? ago(slot.info.started_at)
          : online ? t('machineNotReported') : t('offline')}
        tone={slot.info?.started_at ? 'run' : 'ink3'}
        note={detail(stamp(slot.info?.started_at),
          slot.info ? t('upFor', { span: uptime(slot.info.uptime_s) }) : t('updateNoUptimeReported'),
          // Counted on the way back in, so it is every start this database has
          // ever seen — including the ones an update asked for.
          slot.info?.restarts && t('startNumber', { n: slot.info.restarts }),
          // …and what pressing the button beside this would cost, before it is
          // pressed: the chats with work in them, and whether anything would
          // bring the daemon back afterwards.
          restartCost(cost))}
        right={draining
          ? <Button small face="outline" label={t('cancel')} onClick={cancelRestart} />
          : <Button
              small face="outline" label={stopping ? t('ticketChStopping') : t('loginRestart')}
              disabled={!online || asking || stopping || busy}
              onClick={() => void ask(false)}
            />}
      />

      {(draining || stopping || restart?.state === 'cancelled' || st?.error || failed
        || (!!blockers.length && !busy) || result) && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '14px 18px' }}>
          {draining && (
            <Note tone="amber" icon={P.warn} title={t('updateWaitingForWorkTo')}
              body={`${restart!.pending.length === 1 ? t('oneChat') : t('nChats', { n: restart!.pending.length })} `
                + t('updateStillRunningNewMessages')} />
          )}
          {stopping && (
            <Note tone="amber" icon={P.warn} title={t('updateStopping')}
              body={(restart?.forced ? t('updateTurnsInFlightWere') : '')
                + t('updateTheSupervisorBringsIt')} />
          )}
          {restart?.state === 'cancelled' && (
            <Note tone="amber" icon={P.warn} title={t('updateRestartAbandoned')}
              body={t('updateAChatWasStill')} />
          )}
          {st?.error && <Note tone="red" icon={P.warn} title={t('updateCouldNotReachOrigin')} body={st.error} />}
          {failed && <Note tone="red" icon={P.warn} title={t('terminalThatDidNotWork')} body={failed} />}
          {!!blockers.length && !busy && (
            <Note tone="amber" icon={P.warn} title={t('updateHeld')} body={blockers.join(' · ')} />
          )}
          {result && (result.ok
            ? <Note tone="run" icon={P.check} title={[
                result.pulled ? t('updatePulledTo', { v1: result.revision?.commit ?? 'origin/main' }) : null,
                result.web?.rebuilt ? t('updatePanelRebuiltAt', { commit: result.web.commit }) : null,
              ].filter(Boolean).join(' · ') || t('updateNothingToDo')}
              body={result.restarting ? t('updateRestartingItWillCome') : undefined} />
            : <Note tone="red" icon={P.warn} title={t('updateTheUpdateStopped')} body={result.error} />)}
        </div>
      )}
    </Card>
  );
}

export function Update({ only }: {
  /** The cards to draw, under the picker on Settings: the computer it holds
   *  and any other with an update waiting, so the tab's dot always leads to
   *  one. Absent: every computer's, on the page of its own. */
  only?: string[];
} = {}) {
  const { hosts, order: all } = useFleet();
  const order = only === undefined ? all : all.filter((k) => only.includes(k));
  // Settings already says when no computer is paired.
  if (only !== undefined && !order.length) return null;
  const working = order.some((k) => hosts[k]?.status === 'connecting');

  if (!order.length) {
    return (
      <EmptyState
        title={t('machinesNoComputerIsPaired')}
        body={t('updateAnUpdateIsA')}
        foot={t('updateNothingUpdatesByItself')}
      />
    );
  }

  return (
    <>
      <SectionHeader
        kind="page" title={t('shellUpdate')}
        right={only === undefined ? t('updateComputer', { length: order.length, v1: order.length === 1 ? '' : 's' }) : undefined}
      />
      <div style={{ fontSize: 14.5, lineHeight: 1.5, color: T.ink2, maxWidth: 620 }}>
        {t('updateWhatEachComputerIs')}
      </div>
      {order.map((k) => hosts[k] && <HostCard key={k} hostKey={k} slot={hosts[k]} />)}
      <div style={{ ...mono, display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, color: T.ink3 }}>
        {working ? <Spinner size={12} color={T.ink3} /> : <Icon path={IC.refresh} size={12} color={T.ink3} />}
        {t('updateEachCardWasRead')}
      </div>
    </>
  );
}

/** What a restart would cost, in the words the row has room for.
 *
 *  Two facts, and both of them change the answer to "shall I press this": how
 *  much work is in flight, and whether anything would start the daemon again.
 *  An unsupervised computer that is restarted from here comes back only if
 *  somebody is sitting at it — that is worth knowing beforehand, and the
 *  daemon has always been able to say it. */
export function restartCost(status: DaemonStatus | null): string | null {
  if (!status) return null;
  const busy = (status.pending ?? []).filter((p) => p.busy).length;
  const queued = (status.pending ?? []).reduce((n, p) => n + (p.queued || 0), 0);
  const parts: string[] = [];
  if (busy) parts.push(t('updateChatRunning', { busy, v1: busy === 1 ? '' : 's' }));
  if (queued) parts.push(t('updateMessageQueued', { queued, v1: queued === 1 ? '' : 's' }));
  if (!parts.length) parts.push(t('updateNothingInFlight'));
  if (status.supervisor?.supervised === false) {
    parts.push(status.supervisor.detail || t('updateNothingWouldRestartIt'));
  }
  return parts.join(' · ');
}
