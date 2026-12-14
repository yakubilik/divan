/** The line over a product's page, as Jira's breadcrumb is: where the board is
 *  and which product it is showing, each a button with a chevron that opens the
 *  list of them. Nothing else lives here: the product's own title, tabs and
 *  tools are under it (`screens/Board.tsx`).
 *
 *  The computer is the fleet's focus, so Board and Office follow it; with one
 *  computer there is nothing to pick and it is not drawn. The menus are the
 *  panel's own (`Chip`): Esc puts one away and gives the button its focus back.
 */
import { useEffect, useRef } from 'react';
import { hostName, useFleet } from '../lib/fleet';
import { t } from '../lib/i18n';
import type { BoardProject } from '../lib/protocol';
import { Monogram } from '../ui/divan';
import { Chip } from './BoardCreate';
import { LINE, Line } from './BoardMarks';

/** The board of a computer is drawn afresh when it is picked, and the breadcrumb with it: its button
 *  gets the focus once it is there. */
let regain = false;

const Dot = ({ on }: { on: boolean }) => <i className={`dv-dot${on ? ' dv-dot--run' : ''}`} aria-hidden="true" />;
const Chevron = () => <Line path={LINE.down} size={14} width={1.6} />;

export function Crumbs({ hostKey, projects, project, onProject }: {
  /** The computer the board is on. */
  hostKey: string;
  /** The products it has, and the one open: absent while there is no board to read. */
  projects?: readonly BoardProject[];
  project?: BoardProject;
  onProject?: (id: string) => void;
}) {
  const order = useFleet((s) => s.order);
  const hosts = useFleet((s) => s.hosts);
  const setFocus = useFleet((s) => s.setFocus);
  const name = (k: string) => (hosts[k] ? hostName(hosts[k]) : k);
  const on = (k: string) => hosts[k]?.status === 'online';
  const several = order.length > 1;
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!regain) return;
    regain = false;
    nav.current?.querySelector('button')?.focus({ preventScroll: true });
  }, []);
  if (!several && !project) return null;
  return (
    <nav ref={nav} className="dv-cb-crumbs" aria-label={t('wordBoard')}>
      {several && (
        <Chip name={t('computer')} text={name(hostKey)} value={hostKey} onPick={(k) => { if (k !== hostKey) { regain = true; setFocus(k); } }}
          choices={order.map((k) => ({
            value: k, label: name(k), lead: <Dot on={on(k)} />, title: on(k) ? undefined : t('machineIsNotAnswering', { name: name(k) }),
          }))}>
          <Dot on={on(hostKey)} /><span className="t">{name(hostKey)}</span><Chevron />
        </Chip>
      )}
      {several && !!project && <span className="sep" aria-hidden="true">/</span>}
      {!!project && !!projects && (
        <Chip name={t('workProject')} text={project.name} value={project.id} onPick={(id) => { if (id !== project.id) onProject?.(id); }}
          choices={projects.map((p) => ({ value: p.id, label: p.name, lead: <Monogram name={p.name} size={20} style={{ fontSize: 11 }} /> }))}>
          <span className="t">{project.name}</span><Chevron />
        </Chip>
      )}
    </nav>
  );
}
