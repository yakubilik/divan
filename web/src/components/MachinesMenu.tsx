/** The machines count on the top line, and the box a press on it opens.
 *
 *  Drawn the way the Inbox bell is: the count stays where it was, and a press
 *  opens a panel under it instead of leaving the page. One row per paired
 *  machine — its name, whether it answers, what it runs and when it last said
 *  anything — with the switch the sidebar's computer card has, and a way on to
 *  the Machines page at the foot. Outside click and Escape close it. */
import { useEffect, useRef, useState } from 'react';
import type { DivanView, HostView } from '../lib/divan';
import { useFleet } from '../lib/fleet';
import { ago } from '../lib/format';

/** `just now`, `yesterday`, `3h ago`: `seen` is `ago(at)`, which is a bare
 *  word for the first two and a span for the rest. */
function seenWords(at: number, seen: string): string {
  const diff = Date.now() / 1000 - at;
  if (diff < 60) return tl('machinesJustNow');
  if (diff >= 86400 && diff < 172800) return seen;
  return tl('agoWords', { ago: seen });
}
import { T, SHADOW } from '../lib/theme';
import { mono } from '../ui/kit';
import { t as tl } from '../lib/i18n';

/** What a machine is running, as one quiet line: the system it said it is,
 *  and how many agents it has going. */
export function runningLine(h: HostView): string {
  const os = [h.os, h.osVersion].filter(Boolean).join(' ');
  const agents = h.missing ? '' : h.running ? tl('nRunning', { n: h.running }) : tl('overviewNothingRunning');
  return [os, agents].filter(Boolean).join(' · ');
}

export function MachinesMenu({ fleet, here, needsYou, onAll }: {
  fleet: DivanView;
  /** The Machine place is the page being read. */
  here: boolean;
  needsYou?: boolean;
  /** The Machines page, from the box's foot. */
  onAll: () => void;
}) {
  const focus = useFleet((s) => s.focus);
  const allHosts = useFleet((s) => s.allHosts);
  const [open, setOpen] = useState(false);
  const [, setTick] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const t = fleet.totals;
  const all = t.machines > 0 && t.reachable === t.machines;

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    const fit = () => setTick((n) => n + 1);
    window.addEventListener('mousedown', away);
    window.addEventListener('keydown', esc);
    window.addEventListener('resize', fit);
    return () => {
      window.removeEventListener('mousedown', away);
      window.removeEventListener('keydown', esc);
      window.removeEventListener('resize', fit);
    };
  }, [open]);

  const panelPos = (): React.CSSProperties => {
    const r = box.current?.getBoundingClientRect();
    if (!r || !r.width || typeof window === 'undefined' || !window.innerWidth) {
      return { position: 'absolute', right: 0, top: 'calc(100% + 8px)', width: 420, maxWidth: 'calc(100vw - 24px)', maxHeight: '70vh' };
    }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(420, Math.max(0, vw - 24));
    const left = Math.max(12, Math.min(r.right - width, vw - width - 12));
    const top = Math.max(12, Math.min(r.bottom + 8, vh - 12));
    return { position: 'fixed', left, top, width, maxHeight: Math.max(0, Math.min(Math.round(vh * 0.7), vh - top - 12)) };
  };

  // The sidebar's computer card does exactly this when a computer is picked.
  const switchTo = (key: string) => {
    const f = useFleet.getState();
    f.setAllHosts(false);
    f.setFocus(key);
    setOpen(false);
  };

  return (
    <div ref={box} style={{ position: 'relative', flex: 'none' }}>
      <button type="button" className="dv-btn dv-btn--ghost dv-hit" data-sys="machines"
        style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
        aria-current={here ? 'page' : undefined} aria-expanded={open} aria-haspopup="dialog"
        title={tl('shellMachines')} onClick={() => setOpen((o) => !o)}>
        <i className={`dv-dot ${all ? 'dv-dot--run' : t.reachable ? 'dv-dot--ask' : 'dv-dot--stuck'}`} aria-hidden="true" />
        <b>{t.reachable}/{t.machines}</b><span className="sys-word">{' '}{tl('machinesMachines')}</span>
        {needsYou && <><i className="dv-dot dv-dot--ask" aria-hidden="true" /><span className="dv-hidden">{tl('rosterNeedsYou')}</span></>}
      </button>
      {open && (
        <div role="dialog" aria-label={tl('shellMachines')} style={{
          ...panelPos(), zIndex: 40,
          overflowY: 'auto', borderRadius: 14, background: T.s1,
          boxShadow: SHADOW.drawer, padding: 6, boxSizing: 'border-box',
        }}>
          {fleet.hosts.map((h, i) => {
            const current = !allHosts && focus === h.key;
            const seen = h.at != null ? ago(h.at) : '';
            return (
              <div key={h.key} data-machine={h.key} style={{
                display: 'flex', alignItems: 'center', gap: 10, padding: '10px 12px',
                borderTop: i ? `1px solid ${T.line}` : undefined,
              }}>
                <i className={`dv-dot ${h.reachable ? 'dv-dot--run' : 'dv-dot--stuck'}`} aria-hidden="true" />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
                    <span style={{
                      fontSize: 14, fontWeight: 600, color: T.ink, whiteSpace: 'nowrap',
                      overflow: 'hidden', textOverflow: 'ellipsis',
                    }}>{h.machine}</span>
                    <span data-state="" style={{ fontSize: 12, color: h.reachable ? T.run : T.red }}>
                      {h.reachable ? tl('machinesOnline') : tl('machinesUnreachable')}
                    </span>
                  </div>
                  <div style={{
                    ...mono, fontSize: 11, color: T.ink3, marginTop: 3, lineHeight: 1.45,
                  }}>
                    {[runningLine(h), seen ? tl('seenWhen', { when: seenWords(h.at!, seen) }) : tl('machinesNeverSeen')]
                      .filter(Boolean).join(' · ')}
                  </div>
                </div>
                {current ? (
                  <span style={{ fontSize: 12, color: T.ink3, flex: 'none' }}>{tl('machinesCurrent')}</span>
                ) : (
                  <button type="button" className="dv-btn dv-btn--ghost dv-hit" data-switch={h.key}
                    style={{ flex: 'none' }} aria-label={tl('machinesSwitchTo', { machine: h.machine })}
                    onClick={() => switchTo(h.key)}>{tl('machinesSwitch')}</button>
                )}
              </div>
            );
          })}
          <div style={{ borderTop: `1px solid ${T.line}`, marginTop: 2, padding: '6px 6px 2px' }}>
            <button type="button" className="dv-btn dv-btn--ghost dv-hit" data-all-machines=""
              style={{ width: '100%', justifyContent: 'center' }}
              onClick={() => { setOpen(false); onAll(); }}>{tl('machinesAllMachines')}</button>
          </div>
        </div>
      )}
    </div>
  );
}
