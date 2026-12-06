/** The "asks you" window on its own, over the busy board: the question, its
 *  answers and the reply box with its microphone and send button. Built and
 *  shot by `scripts/shot-sessions.mjs`. */
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { themeCss } from '../src/lib/theme';
import { Sessions } from '../src/components/Sessions';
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

const NOW = Math.floor(Date.now() / 1000);
useFleet.setState({ hosts: { studio: host() as any }, order: ['studio'], focus: 'studio', ready: true });
const [studio] = boards(NOW).busy;
const view = merge([
  { key: 'studio', name: 'studio', state: { snapshot: studio.snap, at: NOW, reachable: true, error: null, old: false } },
] as any, NOW);

createRoot(root).render(<Sessions view={view} />);
