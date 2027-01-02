/** Shared jsdom document, fake paired computer and DOM helpers for the
 *  mounted panel checks (`test-drive*.mjs`).
 *
 *  Each test file runs in its own Node process against the shared compiled
 *  panel (`panel-build.mjs`), with its own document, stores, recorded calls
 *  and root remount helper. */
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { page as mountPage, web } from './mount-panel.mjs';
import { panelBuild } from './panel-build.mjs';

export async function mountWorld(name = 'drive', url = 'http://127.0.0.1:5177/panel') {
  let failures = 0;
  function ok(label, cond, detail) {
    if (cond) return;
    failures++;
    console.error(`  ✗ ${label}${detail ? `\n    ${detail}` : ''}`);
  }
  function group(label) { console.log(`── ${label}`); }

  const { out, load } = panelBuild(name);
  const { dom, w } = await mountPage(url);

  // A screen that asks an unreachable computer something rejects, and a rejection
  // nobody catches takes the whole process down on Node's default. They are
  // collected instead and asserted at the end: "renders with an unreachable
  // machine without throwing" is one of the panel's constraints, so a screen
  // that loses one is a failure here rather than a crash.
  const unhandled = [];
  process.on('unhandledRejection', (e) => unhandled.push(String(e?.message ?? e)));

  const { App } = await load('src/App.js');
  const { tell } = await load('src/lib/tell.js');
  const { HOME: HOME_PLACE } = await load('src/lib/nav.js');
  const { useFleet } = await load('src/lib/fleet.js');
  const { useDivanStore, answered, silent } = await load('src/lib/divan.js');
  const { useDock } = await load('src/lib/sessions.js');
  const { useAsking } = await load('src/lib/asking.js');
  const { themeScheme, setThemeChoice } = await load('src/lib/theme.js');
  const { MACHINE_ROWS, MACHINE_TABS } = await load('src/lib/shell.js');
  const { useThresholds, DEFAULT_THRESHOLDS } = await load('src/lib/machine.js');
  const fixture = await import(pathToFileURL(join(web, 'scripts', 'divan-fixture.js')).href);
  const { boards } = await import(pathToFileURL(join(web, 'scripts', 'overview-fixture.js')).href);
  const { wall: tickets, ticket: queueTicket } = await import(pathToFileURL(join(web, 'scripts', 'ticket-fixture.js')).href);
  const { host: fixtureHost, chat: fakeChat, NOW } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

  /** The fixture's computer, with its chats a minute old by this machine's clock.
   *  The fixture is set at one fixed moment and the chat list keeps only the last
   *  day, so read as it stands every chat on it would be in the archive. */
  const fakeHost = () => {
    const host = fixtureHost();
    const at = Date.now() / 1000 - 60;
    // The plan windows likewise: one past its reset is not quoted at all.
    const shift = Date.now() / 1000 - NOW;
    const limits = Object.fromEntries(Object.entries(host.limits ?? {}).map(([k, ws]) => [k,
      ws.map((win) => ({ ...win, at: win.at + shift, resets_at: win.resets_at == null ? null : win.resets_at + shift }))]));
    return { ...host, limits, chats: host.chats.map((c) => ({ ...c, updated_at: at })) };
  };

  const React = await import('react');
  const { createRoot } = await import('react-dom/client');
  // React 18.3 carries `act` itself; older trees keep it in the test utilities.
  const act = React.act ?? (await import('react-dom/test-utils')).act;

  /** A store is seeded on both sides: `setState` for the live copy, and the
   *  initial state because that is what a first render is handed. */
  const seed = (store, patch) => {
    Object.assign(store.getInitialState(), patch);
    store.setState(patch);
  };

  /** Everything the panel asked a computer for, and nothing answered by a socket:
   *  what a pressed answer actually sends is the one thing about a session that a
   *  render cannot say. */
  const asked = [];
  /** The two reads the queue's inbox and a ticket's report make, kept for the whole run. */
  const queueReads = [];
  /** Every `ustabasi.run` this panel made, so a poll that asks for the same page
   *  twice — or never carries the cursor — is visible. */
  const runAsks = [];
  /** …and everything the panel asked the queue to *do*. */
  const queueAsks = [];
  let made_n = 0;
  /** The pool this fake computer is set to, so that setting it actually moves. */
  let pool = {
    settings: { enabled: false, threshold: 0.9, thresholds: {}, use_overage: 'account',
                overage_by_account: {}, reserve: 0.05, order: {}, max_hops: 3 },
    accounts: [{ account_id: 'a2', provider: 'claude', label: 'yakup@…', blocked: true,
                 window: '5h', until: null, utilization: 1, on_overage: false, spending: false,
                 step: null }],
  };
  /** Mutable transport flags owned by the world so test groups can toggle them. */
  const state = {
    accountsFail: false,
    revokeFail: false,
    snapshotAnswer: null,
  };

  seed(useFleet, {
    hosts: { studio: fakeHost() }, order: ['studio'], focus: 'studio', ready: true,
    call: async (key, type, data) => {
      asked.push({ key, type, data });
      if (type === 'chat.send') return { accepted: true, queued: false, client_id: data.client_id };
      if (type === 'device.revoke_self' && state.revokeFail) throw new Error('Fixture revocation failure');
      if (type === 'ustabasi.notifications' || type === 'ustabasi.report') queueReads.push({ type, data });
      // The board is the one thing not answered from here: the snapshots are
      // seeded below, and a socket that answered `{}` would replace a fixture with
      // an empty board. A poll that fails is one of the states the panel has to
      // survive anyway, and it is the state the groups above are read in.
      // …except where a group sets one: what the daemon answers after a product
      // was changed on it (`divan.project.update`), read back by the real poll.
      if (type === 'divan.snapshot' && state.snapshotAnswer) return state.snapshotAnswer;
      if (type === 'divan.snapshot') throw new Error('That computer did not answer');
      // The one other request a page in here makes of a computer. Answered from
      // the same fixture the slot is seeded with, so what the panel does with the
      // answer is what is being read rather than what it was handed.
      if (type === 'account.list') {
        if (state.accountsFail) throw new Error('unknown type account.list');
        return { accounts: fakeHost().accounts };
      }
      if (type === 'pool.get' || type === 'pool.set') {
        pool = { ...pool, ...(type === 'pool.set' ? { settings: { ...pool.settings, ...data } } : {}) };
        return pool;
      }
      if (type === 'tool.install') return { provider: data.provider, version: '1.9.0' };
      if (type === 'daemon.status') {
        return {
          started_at: 1, uptime_s: 100, restarts: 2,
          pending: [{ chat_id: 'c2', busy: true, queued: 3 }],
          draining: null, last_restart: null,
          supervisor: { supervised: false, how: 'systemd:divan',
            detail: "the unit's Restart is 'on-failure', which does not restart after a clean exit" },
        };
      }
      if (type === 'ustabasi.list') {
        return { available: true, tickets: tickets(), queue: { last_tick: Date.now() / 1000 } };
      }
      if (type === 'ustabasi.report') {
        return { id: data.id, title: '', status: '', summary: '', verdict: '', verdict_summary: '', files: [] };
      }
      if (type.startsWith('ustabasi.') && type !== 'ustabasi.run') {
        queueAsks.push({ type, data });
        if (type === 'ustabasi.edit' && !(data.done_criteria ?? []).length) {
          throw new Error('a ticket with no done criteria cannot be verified');
        }
        return { ok: true, message: `#${data.id} ${type.split('.')[1]}d` };
      }
      if (type === 'ustabasi.run') {
        runAsks.push(data);
        return {
          available: true, reason: '', run: 'r-7',
          events: [
            { k: 'system', subtype: 'init' },
            { k: 'text', text: 'Reading the webhook handler first.' },
            { k: 'tool', id: 't1', name: 'Bash', input: { command: 'npm test -- retries' } },
            { k: 'result', id: 't1', text: '2 failing', error: true },
          ],
          cursor: 'c-1', reset: !data.cursor, live: true, caught_up: false,
          shots: [{ path: '/Users/x/.ustabasi/runs/7/shots/onboarding.png',
                    name: 'onboarding', at: Date.now() / 1000, size: 40_000 }],
        };
      }
      if (type === 'divan.card.create') {
        return { id: `card${++made_n}`, ...data, executor: null, agent_status: null };
      }
      if (type === 'agent.list') {
        return { agents: [{ id: 'hermes', name: 'hermes', label: 'Hermes', installed: true, scope: 'account' }] };
      }
      if (type === 'chat.create') {
        const made = fakeChat({ id: `told${++made_n}`, title: data.title ?? 'New chat', status: 'idle',
                                cwd: data.cwd ?? '/Users/x/projects/quire', model: data.model,
                                account_id: data.account_id ?? '' });
        const slot = useFleet.getState().hosts[key];
        useFleet.setState({ hosts: { ...useFleet.getState().hosts,
                                     [key]: { ...slot, chats: [made, ...slot.chats] } } });
        return made;
      }
      if (type.startsWith('group.') || (type === 'chat.update' && ('group_id' in data || 'project_id' in data))) {
        const slot = useFleet.getState().hosts[key];
        const made = { id: `g-made${++made_n}`, name: data.name, sort: 99, created_at: 0 };
        const groups = type === 'group.create' ? [...slot.groups, made]
          : type === 'group.rename' ? slot.groups.map((g) => (g.id === data.group_id ? { ...g, name: data.name } : g))
          : type === 'group.delete' ? slot.groups.filter((g) => g.id !== data.group_id)
          : slot.groups;
        const chats = slot.chats.map((c) => (
          type === 'chat.update' && c.id === data.chat_id ? {
            ...c,
            ...('group_id' in data ? { group_id: data.group_id } : {}),
            ...('project_id' in data ? { project_id: data.project_id, project_set: 1,
              project: fixture.studio().projects.find((p) => p.id === data.project_id)?.name ?? null } : {}),
          }
          : type === 'group.delete' && c.group_id === data.group_id ? { ...c, group_id: null }
          : c));
        useFleet.setState({ hosts: { ...useFleet.getState().hosts, [key]: { ...slot, groups, chats } } });
        return type === 'group.create' ? made : {};
      }
      if (type === 'chat.delete') {
        const slot = useFleet.getState().hosts[key];
        useFleet.setState({ hosts: { ...useFleet.getState().hosts,
          [key]: { ...slot, chats: slot.chats.filter((c) => c.id !== data.chat_id) } } });
      }
      return {};
    },
  });
  seed(useDivanStore, { snaps: { studio: answered(fixture.studio(), Date.now() / 1000) } });
  setThemeChoice('dark');

  let root = createRoot(w.document.getElementById('root'));
  await act(async () => { root.render(React.createElement(App)); });

  const remount = async (path) => {
    await act(async () => { root.unmount(); });
    if (path != null) w.history.replaceState(null, '', path);
    root = createRoot(w.document.getElementById('root'));
    await act(async () => { root.render(React.createElement(App)); });
  };

  const unmount = async () => {
    await act(async () => { root.unmount(); });
  };

  // ── what is on screen ───────────────────────────────────────────────────────

  const doc = w.document;
  const text = () => doc.body.textContent ?? '';
  const place = () => {
    const header = doc.querySelector('header');
    if (!header) return null;
    const cur = (header.querySelector('[aria-current="page"]')?.textContent ?? '').trim();
    if (!cur || cur === 'divan') return 'Dashboard';
    return cur.startsWith('Chats') ? 'Chat'
      : /machines/.test(cur) || cur.startsWith('Settings') ? 'Machine' : cur;
  };
  const machinesBtn = () => doc.querySelector('header button[data-sys="machines"]');
  const click = async (el) => {
    await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); });
  };
  const toMachines = async () => {
    await click(machinesBtn());
    await click(doc.querySelector('header [role="dialog"] button[data-all-machines]'));
  };
  const home = () => !!doc.querySelector('h1.dv-greet');
  const tile = (key) => doc.querySelector(`a[data-tile="${key}"]`);
  const nav = (label) => [...(doc.querySelector('header')?.querySelectorAll('button') ?? [])]
    .find((b) => (b.textContent ?? '').trim().startsWith(label)) ?? null;
  const page = () => doc.querySelector('[aria-label="Machine"] [aria-pressed="true"]')?.firstChild?.textContent?.trim() ?? null;
  const machineTab = (label) => [...doc.querySelectorAll('[aria-label="Machine"] button')]
    .find((b) => (b.firstChild?.textContent ?? '').trim() === label) ?? null;
  const body = () => doc.querySelector('header')?.nextElementSibling?.innerHTML ?? '';
  const head = () => doc.querySelector('h1[data-project-head]')?.textContent?.trim()
    ?? [...doc.querySelectorAll('span, div')]
      .find((e) => e.style.fontSize === '28px')?.textContent?.trim() ?? null;

  const press = async (key) => {
    await act(async () => {
      w.dispatchEvent(new w.KeyboardEvent('keydown', { key, metaKey: true, bubbles: true }));
    });
  };
  const find = (label, within = doc) => [...within.querySelectorAll('button')]
    .find((b) => (b.textContent ?? '').trim() === label) ?? null;
  const link = (label, within = doc) => [...within.querySelectorAll('a')]
    .find((a) => (a.textContent ?? '').trim() === label) ?? null;
  const labelledBtn = (label) => [...doc.querySelectorAll('button')]
    .find((b) => b.getAttribute('aria-label') === label) ?? null;
  const goHome = async () => {
    for (let i = 0; i < 6 && !(home() && w.location.pathname === '/'); i++) {
      const header = doc.querySelector('header');
      const was = w.location.pathname;
      const word = header?.querySelector('a.dv-word');
      if (!word && !header?.querySelector('button.dv-back')) await click(nav('Dashboard') ?? find('Dashboard', header));
      else await click(word ?? header.querySelector('button.dv-back'));
      await act(async () => {
        for (let n = 0; n < 50 && w.location.pathname === was; n++) await new Promise((r) => setTimeout(r, 10));
      });
    }
  };
  const goMachine = async (label) => {
    const view = MACHINE_ROWS.find((r) => r.label === label).view;
    const tab = MACHINE_TABS.find((t) => t.pages.includes(view));
    if (place() !== 'Machine') await toMachines();
    if (!tab || tab.pages[0] !== view) {
      await act(async () => { w.history.pushState(null, '', `/machine/${view}`); w.dispatchEvent(new w.PopStateEvent('popstate')); });
      return;
    }
    await click(machineTab(tab.label));
  };
  const type = async (el, value) => {
    await act(async () => {
      const proto = el.tagName === 'TEXTAREA' ? w.HTMLTextAreaElement : w.HTMLInputElement;
      Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(el, value);
      el.dispatchEvent(new w.Event('input', { bubbles: true }));
    });
  };

  class Transfer {
    constructor() { this.held = new Map(); this.effectAllowed = 'none'; this.dropEffect = 'none'; }
    setData(kind, value) { this.held.set(kind, String(value)); }
    getData(kind) { return this.held.get(kind) ?? ''; }
    get types() { return [...this.held.keys()]; }
  }
  const drag = async (el, kind, dataTransfer) => {
    await act(async () => {
      const ev = new w.Event(kind, { bubbles: true, cancelable: true });
      Object.defineProperty(ev, 'dataTransfer', { value: dataTransfer });
      el.dispatchEvent(ev);
    });
  };

  const finish = async () => {
    await unmount();
    dom.window.close();
    console.log(failures ? `\n${failures} failed` : '\nall good');
    process.exit(failures ? 1 : 0);
  };

  return {
    out, load, dom, w, doc, React, createRoot, act,
    App, tell, HOME_PLACE, useFleet, useDivanStore, answered, silent,
    useDock, useAsking, themeScheme, setThemeChoice, MACHINE_ROWS, MACHINE_TABS,
    useThresholds, DEFAULT_THRESHOLDS,
    fixture, boards, tickets, queueTicket, fixtureHost, fakeChat, NOW, fakeHost,
    seed, asked, queueReads, runAsks, queueAsks, unhandled, state,
    remount, unmount,
    text, place, machinesBtn, toMachines, home, tile, nav, page, machineTab,
    body, head, press, find, link, labelledBtn, click, goHome, goMachine,
    type, Transfer, drag,
    ok, group, finish,
  };
}
