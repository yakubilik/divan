/** Settings: General, Computers and Accounts (`?section=`), over two
 *  computers. Built and photographed by `scripts/shot-prefs.mjs`. */
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { Preferences } from '../src/screens/Preferences';
import { useFleet } from '../src/lib/fleet';
import { setThemeChoice, themeCss } from '../src/lib/theme';
import { host } from './panel-fixture.js';

const q = new URLSearchParams(location.search);
const scheme = q.get('theme') === 'light' ? 'light' : 'dark';
setThemeChoice(scheme);
document.documentElement.dataset.theme = scheme;
const root = document.getElementById('root')!;
root.className = 'dv-root dv-ambient';
root.dataset.theme = scheme;
const sheet = document.createElement('style');
sheet.textContent = themeCss();
document.head.appendChild(sheet);

const h: any = host();
const cinema: any = { ...host(), cfg: { ...h.cfg, host: '10.0.0.9', port: 8790, name: 'cinema' },
  info: { ...h.info, name: 'Cinema PC', os: 'Windows', os_version: '11', uptime_s: 12 * 86_400, active_sessions: 0 } };
useFleet.setState({
  hosts: { studio: { ...h,
    info: { ...h.info, default_cwd: '/Users/x/projects/quire', default_cwd_chosen: true, connected_devices: 3 },
    projects: [{ path: '/Users/x/projects/DevTrace-main', name: 'DevTrace-main', is_git: true }, ...h.projects] },
    cinema },
  order: ['studio', 'cinema'], focus: 'studio', ready: true,
  boot: () => {},
  call: async (_key: string, type: string) => {
    if (type === 'chat.autoarchive') return { hours: 168 };
    if (type === 'account.list') return { accounts: h.accounts };
    if (type === 'tool.status') {
      return { tools: [{ provider: 'claude', version: '1.2.3' }, { provider: 'codex', version: null },
                       { provider: 'gemini', version: '0.4.0' }], npm: true };
    }
    if (type === 'agent.list') return { agents: [] };
    return {};
  },
} as any);

createRoot(root).render(createElement(Preferences, { section: q.get('section') ?? 'general' }));
