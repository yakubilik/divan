/** Settings: three sections — General, Computers, Accounts (settings redesign,
 *  8 Dec 2026).
 *
 *  General is what a new chat opens with beside what is this browser's (theme,
 *  language, dictation). Computers is one card a computer: the one the panel
 *  manages carries its default folder, how long a quiet chat waits before it is
 *  archived, the folders an agent may open, the tools installed on it and the
 *  devices paired with it, over one mono line of what it is; every card has its
 *  Screen and Use this machine. Accounts is the sign-ins by tool, with the pool
 *  and moving a sign-in under `more`, and what is left of the plan beside the
 *  title. The seven sections this page had before (Computers, Accounts, New
 *  chat defaults, Tools, Appearance, Security, About) fold into these, and
 *  their ids still open the one that holds them (`sectionOf`).
 *
 *  TODO(daemon): the reference draws "Faster at home" (a direct Wi-Fi link) on
 *  a computer's card; the protocol has no such setting, so it is left off
 *  rather than faked.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { SIZE, T } from '../lib/theme';
import { SidePanel, type PanelItem } from '../ui/divan';
import { useFleet } from '../lib/fleet';
import { toolStatus } from '../lib/actions';
import { t } from '../lib/i18n';
import type { ToolStatus } from '../lib/protocol';
import { AccountsSection } from './PrefsAccounts';
import { ComputerSection, ComputersSection } from './PrefsComputers';
import { GeneralSection } from './PrefsGeneral';
import { Aside } from './PrefsParts';

export type SectionId = 'general' | 'computers' | 'accounts' | 'computer';

const SECTIONS: { id: SectionId; label: string }[] = [
  { id: 'general', get label() { return t('prefsGeneral'); } },
  { id: 'computers', get label() { return t('shellComputers'); } },
  { id: 'accounts', get label() { return t('accounts'); } },
];

/** Where each of the seven old sections went: a kept link to one of them opens
 *  the section that holds its content now. */
const FOLDED: Record<string, SectionId> = {
  defaults: 'general', appearance: 'general',
  hosts: 'computers', tools: 'computers', security: 'computers', about: 'computers',
};

/** The section an address names, old ids included; General where it names none. */
export function sectionOf(id?: string | null): SectionId {
  if (id === 'general' || id === 'computers' || id === 'accounts') return id;
  return FOLDED[id ?? ''] ?? 'general';
}

/* ── screen ───────────────────────────────────────────────────────────── */

/** `section` is which of the three this page opens on; an old section's id
 *  opens the one that holds it now (`sectionOf`). */
export function Preferences({ section: opening, onSection, only, now, onScreen, onFolders }: {
  /** The moment the page is drawn at, in seconds: when a sign-in ends is
   *  measured from it. */
  now?: number;
  section?: string | null;
  /** These sections and nothing else, one under the other, with no side menu:
   *  how the tabs of the Machine place draw a section as a page of their own. */
  only?: SectionId[];
  /** Given, the section is the panel's — in the address, so Back and a reload
   *  come back to it — and `section` is the one on screen. */
  onSection?: (section: SectionId) => void;
  /** Open a computer's screen (its card's Screen). */
  onScreen?: (hostKey: string) => void;
  /** Open a computer's folders (its card's Folders). */
  onFolders?: (hostKey: string) => void;
}) {
  const { hosts, order, focus } = useFleet();
  const section = sectionOf(opening);
  const setSection = (s: SectionId) => onSection?.(s);
  const held = (focus && hosts[focus]) ? focus : order[0] ?? null;
  const slot = held ? hosts[held] ?? null : null;
  const online = slot?.status === 'online';
  const needsTools = only ? only.some((x) => x !== 'general') : section !== 'general';

  const [tools, setTools] = useState<ToolStatus[]>([]);
  const [npm, setNpm] = useState<boolean | null>(null);
  const heldRef = useRef(held);
  heldRef.current = held;

  // tool.status re-probes the CLIs, so it is asked for once per computer and
  // again after one has been installed from here — never for General alone.
  const loadTools = useCallback(async () => {
    if (!held || !online) return;
    const target = held;
    try {
      const r: any = await toolStatus(target);
      if (heldRef.current !== target) return;
      setTools(r?.tools ?? []);
      setNpm(typeof r?.npm === 'boolean' ? r.npm : null);
    } catch { /* the versions in host.info stand in */ }
  }, [held, online]);

  useEffect(() => { setTools([]); setNpm(null); }, [held]);
  useEffect(() => { if (online && needsTools) loadTools(); }, [loadTools, online, needsTools]);

  const draw = (x: SectionId) => {
    if (x === 'general') return <GeneralSection key={x} hostKey={held} slot={slot} />;
    if (x === 'computers') {
      return <ComputersSection key={x} tools={tools} npm={npm} onTools={loadTools} onScreen={onScreen} />;
    }
    if (x === 'computer') {
      if (!slot || !held) return <Aside key={x}>{t('preferenNoComputerPairedYet')}</Aside>;
      return (
        <ComputerSection key={`${x}:${held}`} hostKey={held} slot={slot} tools={tools} npm={npm} onTools={loadTools}
          onScreen={onScreen} onFolders={onFolders} />
      );
    }
    if (!slot || !held) return <Aside key={x}>{t('preferenNoComputerPairedYet')}</Aside>;
    return <AccountsSection key={`${x}:${held}`} hostKey={held} slot={slot} tools={tools} now={now} />;
  };

  if (only) return <>{only.map(draw)}</>;

  const items: PanelItem[] = SECTIONS.map((x) => ({ key: x.id, label: x.label }));
  return (
    <div className="dv-prefs" style={{
      flex: 1, minWidth: 0, height: '100%', display: 'flex', alignItems: 'stretch',
      overflow: 'hidden', background: T.bg,
    }}>
      <div className="dv-prefs-side" style={{
        flex: 'none', width: SIZE.sidePanel, padding: '28px 12px 28px 20px', overflowY: 'auto',
        borderRight: `1px solid ${T.line}`, boxSizing: 'border-box',
      }}>
        <SidePanel
          title={<span style={{ fontSize: 14, fontWeight: 500, color: T.ink3 }}>{t('settings')}</span>}
          items={items} value={section} onChange={(k) => setSection(k as SectionId)}
          style={{ width: '100%' }}
        />
      </div>

      <div className="dv-prefs-main" style={{ flex: 1, minWidth: 0, overflowY: 'auto', padding: '28px 32px 40px' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0, maxWidth: 1000 }}>
          {draw(section)}
        </div>
      </div>
    </div>
  );
}
