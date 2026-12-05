/** The Dashboard with and without a brand pack: the dashboard harness's board,
 *  and a strip of the kit's icons under it (`search` and `check` are icons the
 *  example pack replaces, `plus` is one it does not). The answer to install is
 *  `window.__BRAND`, set by a script before this one; without it the panel is
 *  Divan's own. Built and photographed by `scripts/test-brand-pack-ui.mjs`. */
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { C, themeCss } from '../src/lib/theme';
import { setBrand } from '../src/lib/brand';
import { Icon, P } from '../src/ui/kit';
import { Shell } from '../src/components/Shell';
import { Composer } from '../src/components/Composer';
import { Overview } from '../src/screens/Overview';
import { merge } from '../src/lib/divan';
import { useFleet } from '../src/lib/fleet';
import { boards } from './overview-fixture.js';
import { host } from './panel-fixture.js';

const q = new URLSearchParams(location.search);
const scheme = q.get('theme') === 'light' ? 'light' : 'dark';
document.documentElement.dataset.theme = scheme;
const root = document.getElementById('root')!;
root.className = 'dv-root dv-ambient';
root.dataset.theme = scheme;
const sheet = document.createElement('style');
sheet.textContent = themeCss();
document.head.appendChild(sheet);
const brand = (window as any).__BRAND;
if (brand) setBrand(brand);

const NOW = Math.floor(Date.now() / 1000);
useFleet.setState({ hosts: { studio: host() as any }, order: ['studio'], focus: 'studio', ready: true });
const view = merge([...boards(NOW).busy, ...boards(NOW).slow].map((b: any) => ({
  key: b.key, name: b.name, state: { snapshot: b.snap, at: NOW, reachable: true, error: null, old: false },
})), NOW);

createRoot(root).render(
  <Shell view="overview" onView={() => {}} fleet={view}>
    <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
      <div data-icons="" style={{ display: 'flex', gap: 14, alignItems: 'center', padding: '10px 24px',
        color: C.mute, fontSize: 13 }}>
        <Icon path={P.search} size={18} color={C.text} />
        <Icon path={P.check} size={18} color={C.ok} />
        <Icon path={P.plus} size={18} color={C.text} />
        <span>icons: search · check · plus</span>
      </div>
      <Overview view={view} project={null} onProject={() => {}}
        composer={<Composer view={view} onAsk={async () => {}} onOptions={() => {}} />} />
    </div>
  </Shell>,
);
