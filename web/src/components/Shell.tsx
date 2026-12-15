/** The thin line over every page (HANDOVER §1, §3: `dv-topline`), and the page
 *  under it.
 *
 *  It is the only navigation the panel has. On the left, the way back — or the
 *  word `divan` on the Dashboard, which is where back leads. On the right, the
 *  system line: how many machines answered (a press on it opens a box of
 *  them, as the bell does), how much of the plan is left, Work (every ticket
 *  in flight), Chats, Settings, and the switch
 *  between the two themes. The
 *  three-place bar and its project chips are gone: a product is a tile on the
 *  Dashboard, and a chat is started from the Composer.
 *
 *  Every number on it is counted off the merged view. A quota nothing has
 *  measured is not drawn at all.
 */
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { setThemeChoice, useTheme } from '../lib/theme';
import { placeOf, type Chip, type Place, type View } from '../lib/shell';
import type { DivanView } from '../lib/divan';
import { ago } from '../lib/format';
import { useThresholds } from '../lib/machine';
import type { State } from '../lib/theme';
import { MachinesMenu } from './MachinesMenu';
import { locale as uiLocale, t as tl } from '../lib/i18n';
import { brandLogo, brandShortName, hasBrand, useBrand } from '../lib/brand';
import { useAnswered } from '../lib/first-pass';

/** The line's clock, which the old bar carried and the frames dropped. Kept
 *  for the screens that still print one. */
export function stamp(now: number): string {
  const d = new Date(now * 1000);
  return d.toLocaleDateString(uiLocale(), { weekday: 'short', day: 'numeric', month: 'short' })
    + ` · ${d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' })}`;
}

const SVG = (d: string) => (
  <svg viewBox="0 0 24 24" aria-hidden="true"><path d={d} /></svg>
);
const GEAR = 'M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z';
const WORK = 'M22 12h-4l-3 9L9 3l-3 9H2';
// Two people at a desk: the office of agents (screens/Office.tsx).
const OFFICE = 'M8 9a3 3 0 1 1 0-6 3 3 0 0 1 0 6zM16 9a3 3 0 1 1 0-6 3 3 0 0 1 0 6zM2 21v-3a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v3M14 14h4a4 4 0 0 1 4 4v3';
const BOARD = 'M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z';
// Lucide's `mic`: meetings recorded here (screens/Meetings.tsx).
const MEETINGS = 'M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3zM19 10v2a7 7 0 0 1-14 0v-2M12 19v3';
const CHAT = 'M21 12a8 8 0 0 1-11.8 7L4 20l1.1-4.6A8 8 0 1 1 21 12z';
const PANES = 'M4 4h16v16H4zM12 4v16M12 12h8';
const MOON = 'M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z';
const SUN = 'M12 4V2M12 22v-2M4.9 4.9 3.5 3.5M20.5 20.5l-1.4-1.4M4 12H2M22 12h-2M4.9 19.1l-1.4 1.4M20.5 3.5l-1.4 1.4M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0z';
const BACK = 'M15 5 8 12l7 7';
const MENU = 'M4 6h16M4 12h16M4 18h16';

/** The switch, at the end of the line. Labelled with the theme it will give
 *  you; the third answer (follow this computer) is in Machine › Settings. */
export function ThemeSwitch() {
  const { scheme } = useTheme();
  const other = scheme === 'dark' ? 'light' : 'dark';
  return (
    <button type="button" className="dv-icon-btn dv-hit" title={tl('shellSwitchToTheTheme', { other })}
      aria-label={tl('shellSwitchToTheTheme', { other })} onClick={() => setThemeChoice(other)}>
      {SVG(other === 'light' ? SUN : MOON)}
    </button>
  );
}

/** The right-hand half: `● 2/2 machines · ◔ quota 64% · Chats · Settings`. */
function Sys({ fleet, view, here, dots, onView, inbox, work, board, office, meetings }: {
  fleet?: DivanView | null;
  board?: { on: boolean; onOpen: () => void } | null;
  office?: { on: boolean; onOpen: () => void } | null;
  meetings?: { on: boolean; onOpen: () => void; live?: State } | null;
  work?: { on: boolean; onOpen: () => void } | null;
  view: View;
  here: Place;
  dots?: Partial<Record<Place, State>>;
  onView: (view: View) => void;
  inbox?: React.ReactNode;
}) {
  const warn = useThresholds((s) => s.thresholds.warn);
  const t = fleet?.totals;
  // The subscription's own week, as its settings page says it: how much is
  // used, not how much room the emptiest sign-in on the machine has.
  const week = fleet?.quota?.weekly;
  const used = week ? Math.max(0, Math.min(1, week.used)) : null;
  const low = used != null && 1 - used <= warn;
  // A sign-in the service would not answer for keeps what its last turn said,
  // and a figure that old says how old it is.
  const old = week?.at != null && !!fleet && fleet.now - week.at > 3600 ? ago(week.at) : null;
  // The count opens a box of the machines, as the bell opens the Inbox; the
  // Machine place is behind its foot, and Settings is the line's own button.
  const settings = view === 'settings';
  const inMachine = here === 'machine' && !settings;
  // The count and the week are what the computers' boards and greetings say:
  // drawn once those are in, at the free end of the line, so that they move
  // nothing when they come. Drawn before, the count said `0/2` while both were
  // still being dialled and the week pushed it aside when it arrived.
  const heard = useAnswered(['board', 'info']);
  // On a phone the board page keeps the machines and the bell on the line and
  // puts the rest behind this (the stylesheet); elsewhere the button is not drawn.
  const [menu, setMenu] = useState(false);
  const navId = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const nav = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menu) return undefined;
    // Opened, it takes focus into its first button; Esc puts it away and gives
    // focus back to the button that opened it, and a press elsewhere closes it.
    nav.current?.querySelector<HTMLElement>('button')?.focus();
    const away = (e: MouseEvent) => { if (!(e.target as Element).closest('.sys')) setMenu(false); };
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      setMenu(false);
      toggle.current?.focus();
    };
    window.addEventListener('mousedown', away);
    window.addEventListener('keydown', esc, true);
    return () => { window.removeEventListener('mousedown', away); window.removeEventListener('keydown', esc, true); };
  }, [menu]);
  // The buttons' words go when the line has no room for them, and come back
  // when it has: measured with them drawn, in whatever language and with
  // whatever buttons the line carries, again whenever the room changes, the
  // group's contents do, or the panel's typeface arrives. The icons stay, as on
  // a phone (the stylesheet, `data-tight`).
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return undefined;
    const fit = () => {
      el.removeAttribute('data-tight');
      let start = Infinity;
      let end = -Infinity;
      for (const k of el.querySelectorAll(':scope > *, :scope > .nav > *')) {
        const r = k.getBoundingClientRect();
        if (r.width) { start = Math.min(start, r.left); end = Math.max(end, r.right); }
      }
      if (end - start > el.getBoundingClientRect().width + 0.5) el.setAttribute('data-tight', '');
    };
    fit();
    const room = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(fit);
    room?.observe(el);
    const contents = new MutationObserver(fit);
    contents.observe(el, { subtree: true, childList: true, characterData: true, attributeFilter: ['aria-current'] });
    document.fonts?.addEventListener('loadingdone', fit);
    return () => { room?.disconnect(); contents.disconnect(); document.fonts?.removeEventListener('loadingdone', fit); };
  }, []);
  return (
    <div ref={box} className="sys" data-menu={menu || undefined} onClick={() => { if (menu) setMenu(false); }}
      // Tabbing on past the menu is leaving it.
      onBlur={(e) => {
        const next = e.relatedTarget as Node | null;
        if (menu && next && !toggle.current?.contains(next) && !nav.current?.contains(next)) setMenu(false);
      }}>
      {heard && !!fleet && !!t && t.machines > 0 && (
        <MachinesMenu fleet={fleet} here={inMachine} needsYou={!!dots?.machine}
          onAll={() => { if (view !== 'machines') onView('machines'); }} />
      )}
      {heard && used != null && (
        <>
          <span className="sep" />
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flex: 'none', whiteSpace: 'nowrap' }} data-sys="quota"
            title={week?.resets_at ? tl('shellWeeklyLimitResets', { v1: new Date(week.resets_at * 1000).toLocaleString(uiLocale()) }) : tl('shellWeeklyLimit')}>
            <span className={`dv-ring${low ? ' dv-ring--low' : ''}`} aria-hidden="true"
              style={{ ['--p' as any]: `${Math.round(used * 100)}%` }} />
            <span className="sys-word">{tl('shellWeekly')}{' '}</span><b>{Math.round(used * 100)}%</b><span className="sys-word">{' '}{tl('shellUsed')}{old ? ` · ${old}` : ''}</span>{low && <span style={{ color: 'var(--amber)' }}>{tl('shellLow')}</span>}
          </span>
        </>
      )}
      <span className="sep" />
      <button ref={toggle} type="button" className="dv-menu-btn dv-hit" aria-expanded={menu} aria-controls={navId}
        aria-label={tl('shellMenu')} onClick={() => setMenu(!menu)}>{SVG(MENU)}</button>
      <div ref={nav} id={navId} className="nav">
        {!!board && <PlaceButton label={tl('shellBoard')} icon={BOARD} on={board.on} onClick={board.onOpen} />}
        {!!office && <PlaceButton label={tl('shellOffice')} icon={OFFICE} on={office.on} onClick={office.onOpen} />}
        {!!meetings && <PlaceButton label={tl('shellMeetings')} icon={MEETINGS} on={meetings.on} dot={meetings.live}
          onClick={meetings.onOpen} />}
        {!!work && <PlaceButton label={tl('shellWork')} icon={WORK} on={work.on} onClick={work.onOpen} />}
        <PlaceButton label={tl('chats')} icon={CHAT} on={view === 'chats'} dot={dots?.chat}
          onClick={() => onView('chats')} />
        <PlaceButton label={tl('shellPanes')} icon={PANES} on={view === 'panes'}
          onClick={() => onView('panes')} />
        <PlaceButton label={tl('settings')} icon={GEAR} on={settings}
          onClick={() => onView('settings')} />
        <ThemeSwitch />
      </div>
      {inbox}
    </div>
  );
}

function PlaceButton({ label, icon, on, dot, onClick }: {
  label: string; icon: string; on: boolean; dot?: State; onClick: () => void;
}) {
  return (
    <button type="button" className="dv-btn dv-btn--ghost dv-hit" aria-current={on ? 'page' : undefined}
      // A place you are already in is not re-entered: it would drop the
      // Machine page you are reading for the first one in its list.
      onClick={() => { if (!on) onClick(); }}
      title={on ? undefined : tl('shellGoTo', { label })} aria-label={label}>
      {/* The light sits on the icon's corner rather than after the word: a
          button that grew when it lit would push every button before it. */}
      <span className="dv-badged">{SVG(icon)}{!!dot && <i className="dv-dot dv-dot--ask" aria-hidden="true" />}</span>
      <span className="sys-word">{label}</span>
      {!!dot && <span className="dv-hidden">{tl('rosterNeedsYou')}</span>}
    </button>
  );
}

/** A page: the line, and the page's own content under it. `back` is where the
 *  left end leads; absent, it is the word, on the Dashboard. */
export function Shell({ view, onView, fleet, dots, back, onHome, inbox, lead, work, board, office, meetings, children }: {
  view: View;
  onView: (view: View) => void;
  /** The merged view the system line counts off. */
  fleet?: DivanView | null;
  /** Kept from the old bar's signature; the line has no clock and no chips. */
  now?: number;
  chips?: Chip[] | null;
  onProject?: (key: string | null) => void;
  /** Which places have something in them that wants a person. */
  dots?: Partial<Record<Place, State>>;
  back?: { label: string; onBack: () => void } | null;
  onHome?: () => void;
  /** The bell: what the queue sent, and the ticket a press on one opens. */
  inbox?: React.ReactNode;
  /** A control for the column under the left end — the chat list's hide —
   *  drawn at the right end of that column, `width` being the column's own. */
  lead?: { node: React.ReactNode; width: number } | null;
  /** Work in flight: every ticket the queue is on, on every computer — and
   *  whether that page is the one on screen. */
  work?: { on: boolean; onOpen: () => void } | null;
  /** The company board (screens/Board.tsx), and whether it is the page on screen. */
  board?: { on: boolean; onOpen: () => void } | null;
  /** The office — the agents as a pixel office (screens/Office.tsx). */
  office?: { on: boolean; onOpen: () => void } | null;
  /** Meetings (screens/Meetings.tsx); `live` lights it while one is recorded. */
  meetings?: { on: boolean; onOpen: () => void; live?: State } | null;
  children?: React.ReactNode;
}) {
  useBrand();
  const here = placeOf(view);
  const home = here === 'dashboard' && !back;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', width: '100%', maxWidth: '100vw', height: '100vh', boxSizing: 'border-box', overflow: 'hidden' }}>
      <header style={{ flex: 'none', minWidth: 0, maxWidth: '100%', boxSizing: 'border-box', padding: '4px 20px' }}>
        <div className="dv-topline" style={home ? { maxWidth: 1016, margin: '0 auto' } : undefined}>
          {lead ? (
            // The header's 20px in, the list's 8px in: the control's right edge
            // is the right edge of the card under it.
            <div className="dv-topline-lead" style={{ width: lead.width - 28 }}>
              {back && (
                <button type="button" className="dv-back dv-hit" onClick={back.onBack}
                  aria-label={tl('shellBackTo', { label: back.label })}>
                  {SVG(BACK)}<span className="dv-back-label">{back.label}</span>
                </button>
              )}
              {lead.node}
            </div>
          ) : back ? (
            <button type="button" className="dv-back dv-hit" onClick={back.onBack}
              aria-label={tl('shellBackTo', { label: back.label })}>
              {SVG(BACK)}<span className="dv-back-label">{back.label}</span>
            </button>
          ) : (
            <a className="dv-word" href="/" aria-current={home ? 'page' : undefined}
              onClick={(e) => { e.preventDefault(); onHome ? onHome() : onView('overview'); }}>
              <img src={brandLogo() ?? '/divan-seal.png'} width={34} height={34} alt="" aria-hidden="true" />
              {hasBrand() ? brandShortName() : 'divan'}
            </a>
          )}
          <Sys fleet={fleet} view={view} here={here} dots={dots} onView={onView} inbox={inbox} work={work} board={board} office={office}
            meetings={meetings} />
        </div>
      </header>
      <div style={{ flex: 1, minWidth: 0, minHeight: 0, width: '100%', maxWidth: '100%', display: 'flex', overflow: 'hidden' }}>
        {children}
      </div>
    </div>
  );
}
