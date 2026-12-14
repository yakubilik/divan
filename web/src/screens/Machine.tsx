/** The Machine place: everything that is about a computer rather than about
 *  work (HANDOVER §4.9).
 *
 *  The focused computer sits at the top as the page title picker beside an Add
 *  button for pairing, over three light underline tabs — Accounts, Terminal,
 *  Settings (`MACHINE_TABS`). Each tab is one page; the other pages are opened
 *  from it (quota, plan limits and executors from Accounts; Screen, Folders,
 *  Passwords and Update from Settings) or by their address. The wall of
 *  terminals and the remote screen take the whole width and bring their own
 *  scroll.
 */
import { useEffect, useRef, useState } from 'react';
import { useDrop } from '../components/BoardCreate';
import { MACHINE_TABS, machineTab, updateWaiting, type View } from '../lib/shell';
import { useFleet } from '../lib/fleet';
import { signIns, signInsWanting, quotaVerdict, useThresholds } from '../lib/machine';
import { useDivanStore, type DivanView } from '../lib/divan';
import { sources } from '../lib/account-display';
import { T } from '../lib/theme';
import { FleetSummary, PairCard, PickerRow, seenWords, type PickerMachine } from './Machines';
import { Executors } from './Executors';
import { Quota } from './Quota';
import { Admin } from './Admin';
import { Fleet } from './Fleet';
import { Terminal, type TerminalView } from './Terminal';
import { Projects } from './Projects';
import { Screen } from './Screen';
import { Update } from './Update';
import { Preferences } from './Preferences';
import { Passwords } from './Passwords';
import { Card, Row, SectionHeader } from '../ui/divan';
import { Icon, P } from '../ui/kit';
import { t as tl } from '../lib/i18n';

export interface MachineProps {
  view: View;
  /** A page of this place, and which part of it where it has parts. */
  onView: (view: View, part?: string | null) => void;
  /** Which part of the page is open (`Place.sub`): the Terminal's wall, a
   *  section of one computer's settings. Held above, in the address. */
  sub?: string | null;
  onSub?: (part: string | null) => void;
  /** The merged fleet, for the one thing this place says out loud: whether every
   *  machine is answering. */
  fleet: DivanView;
  onOpenChat: (hostKey: string, chatId: string) => void;
  onNewChat: () => void;
  onNewChatIn: (cwd: string) => void;
  onPeek: (hostKey: string, chatId: string) => void;
  /** The ticket open on the queue's wall: a chat's card link, or a tile. */
  ticket?: number | null;
  onTicket?: (id: number | null) => void;
}

/** The note under the title of the column: Web15 W12's `One machine is
 *  unreachable.` — the one sentence this place says about the fleet as a whole,
 *  and nothing when there is nothing wrong with it. */
export function machineNote(fleet: DivanView): string {
  const out = fleet.hosts.filter((h) => !h.reachable);
  if (!fleet.hosts.length) return tl('machinesNoComputerIsPaired');
  if (!out.length) {
    return tl('machineComputerAllReachable', { length: fleet.hosts.length, v1: fleet.hosts.length === 1 ? '' : 's' });
  }
  if (out.length === 1) return tl('machineCannotBeReached', { machine: out[0].machine });
  return tl('machineOfComputersCannotBe', { length: out.length, length2: fleet.hosts.length });
}

/** The pages that stand in this place's own page column, which carries their
 *  scroll and their padding. Everything else here takes the whole width and
 *  brings its own: the wall of terminals, the picture of a remote screen, and
 *  the standalone preferences screen. */
const DRAWN_HERE = new Set<View>([
  'machines', 'executors', 'accounts', 'quota', 'admin', 'settings',
  'fleet', 'projects', 'update', 'tools', 'security', 'about', 'passwords',
]);

/** HANDOVER §4.9: focused computer title picker + Add pairing toggle over three
 *  quiet underline tabs — Accounts · Terminal · Settings — each at its own
 *  path (`/machine/<tab>`). Unreachable computers are marked on the title and
 *  in the picker; other marks (an approval on the wall, a sign-in expiring, a
 *  thin plan, an update in hand) sit on the tab they are about.
 */
export function Machine(props: MachineProps) {
  const { view, onView, fleet } = props;
  const { hosts, order, focus, setFocus, removeHost } = useFleet();
  const refreshAccounts = useFleet((s) => s.refreshAccounts);
  const { thresholds } = useThresholds();
  /** Which computers have been asked which sign-ins they have. */
  const put = useRef(new Set<string>());

  const [pickerOpen, setPickerOpen] = useState(false);
  const [adding, setAdding] = useState(false);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [removal, setRemoval] = useState<string | null>(null);
  const pickerBox = useRef<HTMLDivElement>(null);
  const pickerBtn = useRef<HTMLButtonElement>(null);

  // Entering the place asks every computer which sign-ins it has — once, and
  // once means once even when the answer never comes: an empty list is what a
  // refusal looks like as well as a question nobody has put, and re-asking on
  // that would be a CLI shell-out on that machine every round trip.
  const online = order.filter((k) => hosts[k]?.status === 'online').join(',');
  useEffect(() => {
    const live = online ? online.split(',') : [];
    for (const key of [...put.current]) if (!live.includes(key)) put.current.delete(key);
    for (const key of live) {
      if (put.current.has(key) || useFleet.getState().hosts[key]?.accounts.length) continue;
      put.current.add(key);
      refreshAccounts(key).catch(() => {});
    }
  }, [online, refreshAccounts]);

  // Outside click and Escape close the title computer picker.
  useEffect(() => {
    if (!pickerOpen) return;
    const close = () => { setPickerOpen(false); setConfirming(null); };
    const away = (e: MouseEvent) => {
      if (pickerBox.current && !pickerBox.current.contains(e.target as Node)) close();
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { close(); pickerBtn.current?.focus(); }
    };
    document.addEventListener('mousedown', away);
    document.addEventListener('click', away);
    window.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('mousedown', away);
      document.removeEventListener('click', away);
      window.removeEventListener('keydown', esc);
    };
  }, [pickerOpen]);

  const paired = order.length > 0 || fleet.hosts.length > 0;
  const keys = [...order];
  for (const h of fleet.hosts) {
    if (!keys.includes(h.key)) keys.push(h.key);
  }
  const items: PickerMachine[] = keys.map((key) => {
    const slot = hosts[key];
    const h = fleet.hosts.find((x) => x.key === key) ?? null;
    const reported = !!h && (!h.missing || h.error != null || !slot);
    const name = (h && !h.missing ? h.machine?.replace(/\.local$/, '') : null)
      || slot?.info?.name?.replace(/\.local$/, '')
      || slot?.cfg.name
      || h?.machine?.replace(/\.local$/, '')
      || h?.name
      || key;
    const reachable = reported ? (h!.reachable && (!slot || slot.status === 'online')) : slot?.status === 'online';
    const never = reported ? (h!.missing && h!.age == null) : (!reachable && slot?.lastOnline == null);
    const age = reported ? h!.age : (slot?.lastOnline != null ? Math.max(0, fleet.now - slot.lastOnline / 1000) : null);
    return { key, name, reachable, never, seen: seenWords({ age, reachable }) };
  });
  const held = (focus && items.some((m) => m.key === focus)) ? focus : items[0]?.key ?? null;
  const focused = items.find((m) => m.key === held) ?? null;
  const otherUnreachable = !!focused && items.some((m) => m.key !== focused.key && !m.reachable);

  const approvals = order.reduce(
    (n, k) => n + (hosts[k]?.chats.filter((c) => c.status === 'awaiting_approval').length ?? 0), 0);
  const update = order.some((k) => updateWaiting(hosts[k]?.info?.update));
  const expiring = signInsWanting(
    signIns(sources(hosts, order), fleet.now, () => '', () => ''));
  const quota = quotaVerdict(fleet.quota, thresholds);
  const thin = quota.state === 'warn' || quota.state === 'stop' || quota.state === 'spent';

  /** What wants a person on one page, as the amber mark beside its tab. */
  const mark = (v: View): { count?: number; dot?: boolean; red?: boolean } => (
    v === 'terminal' && approvals > 0 ? { count: approvals }
      : v === 'accounts' && expiring > 0 ? { dot: true }
        : v === 'quota' && thin ? { dot: true }
          : (v === 'admin' || v === 'update') && update ? { dot: true }
            : {});
  const tab = machineTab(view);

  const pick = (key: string) => {
    setFocus(key);
    setPickerOpen(false);
    setConfirming(null);
  };

  const forget = async (key: string) => {
    if (confirming !== key) { setConfirming(key); return; }
    if (removing) return;
    setConfirming(null);
    setRemoving(key);
    setRemoval(tl('removingHost'));
    try {
      const result = await removeHost(key);
      setRemoval(tl(result === 'revoked' ? 'removeHostRevoked' : result === 'local' ? 'removeHostLocal' : 'removeHostDirectoryDone'));
    } catch {
      setRemoval(tl('removeHostFailed'));
    } finally {
      setRemoving(null);
    }
  };

  if (!paired) {
    return (
      <div style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        <div data-machine-page className="dv-mpage">
          <div className="dv-mpage-in">
            {removal && <div role="status" style={{ fontSize: 13, color: T.ink2 }}>{removal}</div>}
            <PairCard
              prominent
              title={tl('machinesNoComputerIsPaired')}
              intro={tl('machinesDivanIsTheComputers')}
            />
            {view === 'quota' && <Quota view={fleet} />}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div className="dv-mhead">
        <div className="dv-mhead-in">
          <div className="dv-mhead-top">
            {focused && (
              <div ref={pickerBox} className="dv-mpick">
                <button
                  ref={pickerBtn}
                  type="button"
                  className="dv-mpick-btn"
                  data-machine-picker=""
                  aria-expanded={pickerOpen}
                  aria-haspopup="dialog"
                  title={focused.reachable ? undefined : tl('machineIsNotAnswering', { name: focused.name })}
                  onClick={() => {
                    setPickerOpen((o) => {
                      if (o) setConfirming(null);
                      return !o;
                    });
                  }}
                >
                  <i className={`dv-dot ${focused.reachable ? 'dv-dot--run' : 'dv-dot--stuck'}`} aria-hidden="true" />
                  {!focused.reachable && <span className="dv-hidden">{tl('machinesUnreachable')}</span>}
                  <span className="dv-mpick-title">{focused.name}</span>
                  {focused.reachable && otherUnreachable && <Mark red />}
                  <span className="dv-mpick-chev" aria-hidden="true">
                    <Icon path={P.chevronDown} size={18} color={T.ink3} />
                  </span>
                </button>

                {pickerOpen && (
                  <div className="dv-mpick-pop" role="dialog" aria-label={tl('computer')} data-machine-picker-menu="">
                    {items.map((m) => (
                      <PickerRow
                        key={m.key}
                        machine={m}
                        selected={m.key === held}
                        confirming={confirming === m.key}
                        removing={removing !== null}
                        confirmNote={tl(hosts[m.key]?.cfg.via ? 'removeHostDirectory'
                          : hosts[m.key]?.status === 'online' ? 'removeHostOnline' : 'removeHostOffline')}
                        onPick={() => pick(m.key)}
                        onRetry={() => {
                          setConfirming(null);
                          void useDivanStore.getState().load(m.key);
                        }}
                        onRemove={() => { void forget(m.key); }}
                      />
                    ))}
                  </div>
                )}
              </div>
            )}

            <button
              type="button"
              className="dv-btn dv-hit dv-mhead-add"
              aria-expanded={adding}
              onClick={() => { setPickerOpen(false); setConfirming(null); setAdding((a) => !a); }}
            >
              <Icon path={P.plus} size={14} color={adding ? T.onInk : T.ink} />
              {tl('preferenAdd')}
            </button>
          </div>

          <div className="dv-mtabs" role="group" aria-label={tl('shellMachine')}>
            {MACHINE_TABS.map((t) => {
              const wants = t.pages.map(mark).find((m) => m.count || m.dot);
              return (
                <button key={t.key} type="button" className="dv-hit" aria-pressed={t.key === tab.key}
                  onClick={() => { if (t.key !== tab.key || view !== t.pages[0]) onView(t.pages[0]); }}>
                  {t.label}
                  {!!wants && <Mark red={wants.red} />}
                </button>
              );
            })}
          </div>

          {adding && (
            <div className="dv-mhead-pair">
              <PairCard autoFocus onPaired={() => setAdding(false)} onClose={() => setAdding(false)} />
            </div>
          )}

          {removal && <div role="status" style={{ fontSize: 13, color: T.ink2 }}>{removal}</div>}
        </div>
      </div>

      {DRAWN_HERE.has(view) ? (
        <div data-machine-page className="dv-mpage">
          <div className="dv-mpage-in">
            <Page {...props} only={held} />
          </div>
        </div>
      ) : (
        <div data-machine-page style={{ flex: 1, minHeight: 0, display: 'flex', overflow: 'hidden', paddingTop: 12 }}>
          <Page {...props} only={held} />
        </div>
      )}
    </div>
  );
}

/** Which computer a page is about (kept for Board and Office in App.tsx).
 *  It is the fleet's focus, so every page scoped to one computer follows it. */
export function ComputerPicker() {
  const { hosts, order, focus, setFocus } = useFleet();
  const { slot, at, toggle, close } = useDrop(192);
  const held = (focus && hosts[focus]) ? focus : order[0] ?? null;
  if (!order.length) return null;
  const name = (k: string) => hosts[k]?.info?.name?.replace(/\.local$/, '') || hosts[k]?.cfg.name || k;
  const compact = order.length > 2;
  const current = held ?? order[0];
  const currentName = name(current);
  const currentOff = hosts[current]?.status !== 'online';
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, maxWidth: '100%' }}>
      <span className="dv-meta">{tl('machineComputer')}</span>
      {compact ? (
        <span ref={slot} className="dv-whose-slot">
          <button type="button" className="dv-whose-pick dv-hit" aria-haspopup="menu" aria-expanded={!!at}
            aria-label={`${tl('computer')}: ${currentName}`}
            title={currentOff ? tl('machineIsNotAnswering', { name: currentName }) : currentName}
            onClick={toggle}>
            <i className={`dv-dot${currentOff ? '' : ' dv-dot--run'}`} aria-hidden="true" />
            <span className="dv-seg-name">{currentName}</span>
            <svg className="dv-whose-chev" width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M4.5 6.5L8 10l3.5-3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
          {!!at && (
            <div className="dv-menu" role="menu" aria-label={tl('computer')} style={at}>
              {order.map((k) => {
                const off = hosts[k]?.status !== 'online';
                const label = name(k);
                return (
                  <button key={k} type="button" role="menuitemradio" aria-checked={k === held}
                    title={off ? tl('machineIsNotAnswering', { name: label }) : label}
                    onClick={() => { if (k !== held) setFocus(k); close(); }}>
                    <span className="dv-cb-choice">
                      <i className={`dv-dot${off ? '' : ' dv-dot--run'}`} aria-hidden="true" />
                      <span className="t" title={label}>{label}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </span>
      ) : (
        <div className="dv-seg" role="group" aria-label={tl('computer')}>
          {order.map((k) => {
            const off = hosts[k]?.status !== 'online';
            const label = name(k);
            return (
              <button key={k} type="button" className="dv-hit" aria-pressed={k === held}
                title={off ? tl('machineIsNotAnswering', { name: label }) : label}
                onClick={() => { if (k !== held) setFocus(k); }}>
                <i className={`dv-dot${off ? '' : ' dv-dot--run'}`} aria-hidden="true" />
                <span className="dv-seg-name">{label}</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** The dot beside a tab or the title: amber where something wants a person, red
 *  where a machine cannot be reached — and the word for it, for a reader who
 *  cannot see the colour. */
function Mark({ red }: { red?: boolean }) {
  return (
    <>
      <i className={`dv-dot ${red ? 'dv-dot--stuck' : 'dv-dot--ask'}`} aria-hidden="true" />
      <span className="dv-hidden">{red ? tl('machinesUnreachable') : tl('rosterNeedsYou')}</span>
    </>
  );
}

/** The pages under Settings that are not part of it, at its foot under
 *  `more`, the way the phone draws them: one press away. */
function More({ onView }: { onView: MachineProps['onView'] }) {
  return (
    <>
      <SectionHeader kind="mark" title={tl('machineMore')} style={{ marginTop: 10 }} />
      <Card inset={false}>
        <Row first icon={P.key} title={tl('shellPasswords')} note={tl('vaultNote')} chevron
          onClick={() => onView('passwords')} />
        <Row icon={P.download} title={tl('shellUpdate')} note={tl('machineTheDaemonOnThis')} chevron
          onClick={() => onView('update')} />
      </Card>
    </>
  );
}

function Page(props: MachineProps & { only: string | null }) {
  const { view, onView, fleet, only, onOpenChat, onNewChat, onNewChatIn, onPeek } = props;
  const hosts = useFleet((s) => s.hosts);
  const setFocus = useFleet((s) => s.setFocus);

  const screen = (key: string) => { setFocus(key); onView('screen'); };
  const folders = (key: string) => { setFocus(key); onView('projects'); };

  if (view === 'executors') return <Executors view={fleet} onView={onView} />;
  if (view === 'terminal') {
    return (
      <Terminal onPeek={onPeek} onNewChat={onNewChat} ticket={props.ticket}
        source={props.onSub ? (props.sub ?? 'shell') as TerminalView : undefined}
        onSource={props.onSub && ((s) => props.onSub!(s === 'shell' ? null : s))}
        onTicket={props.onTicket} />
    );
  }
  if (view === 'screen') return <Screen />;
  if (view === 'quota') return <Quota view={fleet} />;
  if (view === 'admin') return <Admin now={fleet.now} onView={onView} />;
  if (view === 'settings' || view === 'about' || view === 'tools' || view === 'security') {
    return (
      <>
        <Preferences only={['computer']} onScreen={screen} onFolders={folders} />
        {only && updateWaiting(hosts[only]?.info?.update) && <Update only={[only]} />}
        <Preferences only={['general']} />
        <More onView={onView} />
      </>
    );
  }
  // The passwords in the vault the picked computer signs in to; another
  // computer picked is another vault, so the page starts over.
  if (view === 'passwords') return only ? <Passwords key={only} hostKey={only} /> : null;
  if (view === 'fleet') return <Fleet onOpenChat={onOpenChat} onNewChat={onNewChat} />;
  if (view === 'projects') return <Projects onNewChatIn={onNewChatIn} onOpenChat={onOpenChat} />;
  if (view === 'update') return <Update />;
  if (view === 'preferences') {
    return props.onSub
      ? <Preferences section={props.sub} onScreen={screen}
          onSection={(s) => props.onSub!(s === 'general' ? null : s)} />
      : <Preferences onScreen={screen} />;
  }
  if (view === 'accounts' || view === 'machines') {
    return (
      <>
        <FleetSummary view={fleet} onView={onView} />
        <Preferences only={['accounts']} now={fleet.now} />
      </>
    );
  }
  // Fallback for any view that has drifted: the first tab's page.
  return (
    <>
      <FleetSummary view={fleet} onView={onView} />
      <Preferences only={['accounts']} now={fleet.now} />
    </>
  );
}
