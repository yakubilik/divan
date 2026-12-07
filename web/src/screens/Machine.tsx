/** The Machine place: everything that is about a computer rather than about
 *  work (HANDOVER §4.9).
 *
 *  Four tabs — Computers, Accounts, Terminal, Settings — and under them only
 *  the computer picker (`MACHINE_TABS`). Each tab is one page; the other pages
 *  the old drawer reached are opened from it (a computer's screen and folders,
 *  the quota and plan limits from Computers; This computer and the update are
 *  sections of Settings) or by their address. The wall of terminals and the
 *  remote screen take the whole width and bring their own scroll.
 */
import { useEffect, useRef } from 'react';
import { MACHINE_TABS, machineTab, updateWaiting, type View } from '../lib/shell';
import { useFleet } from '../lib/fleet';
import { signIns, signInsWanting, quotaVerdict, useThresholds } from '../lib/machine';
import type { DivanView } from '../lib/divan';
import { sources } from '../lib/account-display';
import { Pool } from './Pool';
import { Machines } from './Machines';
import { Executors } from './Executors';
import { Quota } from './Quota';
import { Admin } from './Admin';
import { Fleet } from './Fleet';
import { Terminal, type TerminalView } from './Terminal';
import { Projects } from './Projects';
import { Screen } from './Screen';
import { Update } from './Update';
import { Preferences, type SectionId } from './Preferences';
import { Passwords } from './Passwords';
import { Card, Row, SectionHeader } from '../ui/divan';
import { P } from '../ui/kit';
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
 *  the seven sections of one computer's own settings. */
const DRAWN_HERE = new Set<View>([
  'machines', 'executors', 'accounts', 'quota', 'admin', 'settings',
  'fleet', 'projects', 'update', 'tools', 'security', 'about', 'passwords',
]);

/** HANDOVER §4.9: four tabs — Computers · Accounts · Terminal · Settings — each
 *  at its own path (`/machine/<tab>`). Nothing the drawer reached is gone; the
 *  marks it carried (an approval on the wall, a sign-in expiring, a thin plan,
 *  an update in hand) are on the tab they are about.
 */
export function Machine(props: MachineProps) {
  const { view, onView, fleet } = props;
  const { hosts, order } = useFleet();
  const refreshAccounts = useFleet((s) => s.refreshAccounts);
  const { thresholds } = useThresholds();
  /** Which computers have been asked which sign-ins they have. */
  const put = useRef(new Set<string>());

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
  const unreachable = fleet.hosts.filter((h) => !h.reachable).length;
  const approvals = order.reduce(
    (n, k) => n + (hosts[k]?.chats.filter((c) => c.status === 'awaiting_approval').length ?? 0), 0);
  const update = order.some((k) => updateWaiting(hosts[k]?.info?.update));
  const expiring = signInsWanting(
    signIns(sources(hosts, order), fleet.now, () => '', () => ''));
  const quota = quotaVerdict(fleet.quota, thresholds);
  const thin = quota.state === 'warn' || quota.state === 'stop' || quota.state === 'spent';

  /** What wants a person on one page, as the mark beside its name. */
  const mark = (v: View): { count?: number; dot?: boolean; red?: boolean } => (
    v === 'machines' && unreachable > 0 ? { dot: true, red: true }
      : v === 'terminal' && approvals > 0 ? { count: approvals }
        : v === 'accounts' && expiring > 0 ? { dot: true }
          : v === 'quota' && thin ? { dot: true }
            : (v === 'admin' || v === 'update') && update ? { dot: true }
              : {});
  const tab = machineTab(view);

  return (
    <div style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      {/* The tabs, and under them only which computer the page is about. The
          row of sub-page links that sat here is gone (6 Dec 2026): each tab is
          one page, and what those links opened is on it. */}
      <div style={{ flex: 'none', padding: '8px 32px 0' }}>
        <div style={{ maxWidth: 1080, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'flex' }}>
          <div className="dv-seg" role="group" aria-label={tl('shellMachine')}>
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
          </div>
          {/* Which computer the page is about, under the tabs rather than at
              the far end of their line: it is the next thing to decide after
              the tab, and at the end of the line it read as a setting of the
              window (26 Nov 2026). */}
          {tab.key !== 'machines' && <ComputerPicker />}
        </div>
      </div>
      {DRAWN_HERE.has(view) ? (
        <div data-machine-page style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '20px 32px 80px' }}>
          <div style={{
            display: 'flex', flexDirection: 'column', gap: 18, minWidth: 0, maxWidth: 1080, margin: '0 auto',
          }}>
            <Page {...props} />
          </div>
        </div>
      ) : (
        <div data-machine-page style={{ flex: 1, minHeight: 0, display: 'flex', overflow: 'hidden', paddingTop: 12 }}>
          <Page {...props} />
        </div>
      )}
    </div>
  );
}

/** Which computer the tab is about, on every tab but Computers (Yakup, 7 Nov
 *  2026: "pick any computer and see only its accounts, or add one there").
 *  It is the fleet's focus, so the address, the Terminal, Settings and This
 *  computer all follow it. With one computer there is nothing to pick, and
 *  its name is said instead. */
export function ComputerPicker() {
  const { hosts, order, focus, setFocus } = useFleet();
  const held = (focus && hosts[focus]) ? focus : order[0] ?? null;
  if (!order.length) return null;
  const name = (k: string) => hosts[k]?.info?.name?.replace(/\.local$/, '') || hosts[k]?.cfg.name || k;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      <span className="dv-meta">{tl('machineComputer')}</span>
      <div className="dv-seg" role="group" aria-label={tl('computer')}>
        {order.map((k) => {
          const off = hosts[k]?.status !== 'online';
          return (
            <button key={k} type="button" className="dv-hit" aria-pressed={k === held}
              title={off ? tl('machineIsNotAnswering', { name: name(k) }) : undefined}
              onClick={() => { if (k !== held) setFocus(k); }}>
              <i className={`dv-dot${off ? '' : ' dv-dot--run'}`} aria-hidden="true" />
              {name(k)}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** The dot beside a tab or a page: amber where something wants a person, red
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
      </Card>
    </>
  );
}

function Page(props: MachineProps) {
  const { view, onView, fleet, onOpenChat, onNewChat, onNewChatIn, onPeek } = props;
  const setFocus = useFleet.getState().setFocus;
  // The computer the picker over the page holds.
  const fs = useFleet.getState();
  const only = (fs.focus && fs.hosts[fs.focus]) ? fs.focus : fs.order[0] ?? null;
  // Under Computers, where no picker is drawn, so it is every computer's.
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
  // The sign-ins of the computer the picker holds, managed where they are
  // listed: add, sign in, rename, sign out, delete — and what happens when one
  // runs out. The table across every computer is gone from here; a person
  // wanted one computer's accounts and a way to add one (7 Nov 2026).
  if (view === 'accounts') {
    const fl = useFleet.getState();
    return (
      <>
        <Preferences only={['accounts']} now={fleet.now} />
        {!!only && <Pool hosts={fl.hosts} order={[only]} />}
      </>
    );
  }
  // What the computer is, the tools on it and the folders an agent may open:
  // one page of facts. Tools and Security were pages of their own; their
  // addresses still open this one.
  if (view === 'quota') return <Quota view={fleet} />;
  if (view === 'admin') return <Admin now={fleet.now} onView={onView} />;
  // General: what a new chat on this computer opens with, and how this
  // browser looks. One page; the side menu it used to lead into is gone.
  // Everything one computer is follows on the same page: This computer, its
  // tools, its security, and the update. They were sub-pages until 6 Dec 2026.
  if (view === 'settings' || view === 'about' || view === 'tools' || view === 'security') {
    return (
      <>
        <Preferences only={['defaults', 'appearance', 'about', 'tools', 'security']} />
        <Update only={fs.order.filter((k) => k === only || updateWaiting(fs.hosts[k]?.info?.update))} />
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
      ? <Preferences section={(props.sub ?? 'accounts') as SectionId}
          onSection={(s) => props.onSub!(s === 'accounts' ? null : s)} />
      : <Preferences />;
  }
  // Every other view in this place is the machines themselves: it is the first
  // row and the page this place opens on, so it is also the answer to a view
  // that has drifted.
  return <Machines view={fleet} onView={onView} onFocus={setFocus} />;
}
