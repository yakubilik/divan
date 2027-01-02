#!/usr/bin/env node
/** The Dashboard and its Composer, mounted and pressed in jsdom.
 *
 *     cd web && node scripts/test-drive-dashboard.mjs
 */
import { mountWorld } from './panel-world.mjs';

const {
  load, w, doc, act,
  useFleet, useDivanStore, answered, useAsking, MACHINE_ROWS,
  boards, fakeHost,
  seed, asked, unhandled,
  remount,
  text, place, machinesBtn, home, tile, nav, page,
  head, press, find, click, goHome, type,
  ok, group, finish,
} = await mountWorld('drive-dashboard');

group('the Dashboard and its Composer (HANDOVER §4.1, §5)');
{
  const now = Math.floor(Date.now() / 1000);
  // Every board on the one computer this panel is paired with.
  const board = (name) => ({ studio: answered(boards(now)[name][0].snap, now) });
  await act(async () => {
    seed(useFleet, { hosts: { studio: fakeHost() }, order: ['studio'], focus: 'studio', ready: true });
    seed(useDivanStore, { snaps: board('busy') });
  });
  await goHome();
  for (let i = 0; i < 3; i++) await act(async () => {});
  const field = () => doc.querySelector('#composer-in');
  const send = () => doc.querySelector('button.dv-send');
  const picker = (name) => doc.querySelector(`[data-picker="${name}"]`);
  const value = (name) => picker(name)?.querySelector('.val')?.textContent ?? null;
  const option = (label) => [...doc.querySelectorAll('[role="menu"] [role="menuitemradio"]')]
    .find((b) => b.firstElementChild?.textContent === label) ?? null;
  const dialogs = () => doc.querySelectorAll('[role="dialog"], [aria-modal="true"]').length
    + (find('Start chat') ? 1 : 0);
  const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => {}); };

  // 0 · a file dropped on it goes up with the send, into the chat it opens
  {
    const ups = [];
    const realFetch = globalThis.fetch;
    globalThis.fetch = async (url, init) => {
      ups.push({ url: String(url), chat: init?.body?.get?.('chat_id') });
      return { ok: true, status: 200, json: async () => ({ path: '/up/shot.png', name: 'shot.png', kind: 'image' }) };
    };
    const drop = new w.Event('drop', { bubbles: true, cancelable: true });
    Object.defineProperty(drop, 'dataTransfer', { value: {
      types: ['Files'], files: [new File(['x'], 'shot.png', { type: 'image/png' })],
    } });
    asked.length = 0;
    await act(async () => { doc.querySelector('.dv-composer').dispatchEvent(drop); });
    const held = doc.querySelectorAll('.dv-attached li').length;
    await click(send());
    await settle();
    globalThis.fetch = realFetch;
    const made0 = asked.find((a) => a.type === 'chat.create');
    const said0 = asked.find((a) => a.type === 'chat.send');
    ok('a file dropped on the Composer is held, then uploaded to the new chat and sent as its attachment',
      held === 1 && ups.length === 1 && /\/upload$/.test(ups[0].url) && !!made0
        && ups[0].chat === said0?.data?.chat_id && said0?.data?.attachments?.[0]?.path === '/up/shot.png',
      `${held} · ${JSON.stringify(ups)} · ${JSON.stringify(said0?.data)}`);
    await goHome();
    await settle();
  }

  // 1 · a send
  asked.length = 0;
  await type(field(), 'ship the beta tonight');
  await click(send());
  await settle();
  const made = asked.findIndex((a) => a.type === 'chat.create');
  const said = asked.findIndex((a) => a.type === 'chat.send');
  const id = asked[made]?.data && asked[said]?.data?.chat_id;
  ok('one press sends chat.create then chat.send with the words, and lands in that chat, with no dialog and no mode to pick',
    !doc.querySelector('.dv-composer [aria-label="Mode"]') && made >= 0 && said > made && asked[said].data.text === 'ship the beta tonight'
      && place() === 'Chat' && w.location.pathname === `/chats/${id}` && dialogs() === 0,
    `${asked.map((a) => a.type).join(',')} · ${place()} · ${w.location.pathname} · ${dialogs()}`);

  // 3 · the four chips
  await goHome();
  const defaults = ['Project', 'Agent', 'Account', 'Model'].map((n) => value(n));
  await click(picker('Model').querySelector('button'));
  const listed = [...doc.querySelectorAll('[role="menu"] [role="menuitemradio"]')].map((b) => b.firstElementChild.textContent);
  await click(option('Sonnet 5'));
  await click(picker('Account').querySelector('button'));
  await click(option('yakup@…'));
  const changed = ['Model', 'Account'].every((n) => picker(n).querySelector('[data-changed="true"]')
    && picker(n).querySelector('.dv-picker-x'));
  asked.length = 0;
  await type(field(), 'which plan am I on');
  await click(send());
  await settle();
  const create = asked.find((a) => a.type === 'chat.create')?.data ?? {};
  await goHome();
  const reset = value('Model');
  ok('four chips show the defaults, list what the computer reports, mark a changed one with an ×, and that is what chat.create carries',
    JSON.stringify(defaults) === JSON.stringify(['auto', 'Hermes', "This computer's account", 'Opus 5'])
      && JSON.stringify(listed) === JSON.stringify(['Opus 5', 'Sonnet 5'])
      && changed && create.model === 'claude-sonnet-5' && create.account_id === 'a2'
      && create.agent_id === 'hermes' && reset === 'Opus 5',
    `${JSON.stringify(defaults)} ${JSON.stringify(listed)} ${changed} ${JSON.stringify(create)} ${reset}`);

  // 4 · @project is the Project chip
  await type(field(), '@quire why is the retry policy like this ');
  const typedChip = value('Project');
  const left = field().value;
  await click(picker('Project').querySelector('.dv-picker-x'));
  await click(picker('Project').querySelector('button'));
  await click(option('Quire'));
  const pressedChip = value('Project');
  asked.length = 0;
  await click(send());
  await settle();
  const scoped = asked.find((a) => a.type === 'chat.create')?.data ?? {};
  const scopedId = asked.find((a) => a.type === 'chat.send')?.data?.chat_id;
  ok('typing @quire sets the same Project chip as its menu does, the only place a project is chosen, and the call opens in that project',
    typedChip === pressedChip && typedChip === 'Quire' && !doc.querySelector('.dv-composer .dv-scope') && left === 'why is the retry policy like this '
      && scoped.cwd === '/w/quire',
    `${typedChip} vs ${pressedChip} · «${left}» · ${scoped.cwd}`);
  ok('…and it is read on that project’s page, the project’s other chats beside it, not on a page of its own',
    place() === 'Dashboard' && w.location.pathname === `/p/quire/chat/${scopedId}`
      && !!doc.querySelector('textarea[name="composer"]'),
    `${place()} · ${w.location.pathname}`);

  // 5 · Needs you: the question is a conversation in the floating chat, and
  // the row under Needs you only brings it back
  await goHome();
  for (let i = 0; i < 3; i++) await act(async () => {});
  const win = doc.querySelector('[data-asking-window="studio:k2"]');
  const pill = win && [...win.querySelectorAll('button')].find((b) => b.textContent === 'Use the live ones now');
  const askedOnce = (text().split('Use the live ones now, or wait for the review?').length - 1);
  asked.length = 0;
  await click(pill);
  await settle();
  const notes = asked.filter((a) => a.type === 'ustabasi.note');
  const stillOpen = !!doc.querySelector('[data-asking-window="studio:k2"]');
  await click([...doc.querySelectorAll('[data-wait="studio:h1"] button')].find((b) => b.textContent === 'Open'));
  const opened = w.location.pathname;
  await act(async () => { seed(useDivanStore, { snaps: board('calm') }); });
  await goHome();
  ok('Needs you: the asking card is a one-line row, its question is whole once in the floating chat, a pill there sends the note once and the chat stays, Open on the rest goes to the card, and with nothing waiting the section is not in the DOM',
    !!doc.defaultView && askedOnce === 1 && notes.length === 1 && notes[0].key === 'studio' && notes[0].data.id === 42
      && notes[0].data.text === 'Use the live ones now' && stillOpen && opened === '/p/hush/c/h1'
      && !doc.querySelector('#needs-you') && !text().includes('Needs you'),
    `${askedOnce} ${JSON.stringify(notes)} ${stillOpen} ${opened}`);
  await act(async () => { useAsking.setState({ threads: [], minimised: [], closed: {}, selected: null }); });

  // 6 · tiles and the summary line
  const calmLine = doc.querySelector('[data-summary]')?.textContent ?? '';
  await act(async () => { seed(useDivanStore, { snaps: board('slow') }); });
  const tiles = [...doc.querySelectorAll('a[data-tile]')];
  const order = tiles.map((a) => `${a.dataset.tile}${a.closest('[data-project-card]')?.classList.contains('dv-tile--dormant') ? '*' : ''}`);
  await act(async () => { seed(useDivanStore, { snaps: board('busy') }); });
  const busyLine = doc.querySelector('[data-summary]')?.textContent ?? '';
  const totals = (await load('src/lib/divan.js'))
    .merge([{ key: 'studio', name: 'studio', state: board('busy').studio }], now).totals;
  await click(tile('quire'));
  const tileWent = w.location.pathname;
  ok('tiles open the project, dormant ones come last and dimmed, and the line counts off the boards and says nothing is stuck at zero',
    tileWent === '/p/quire' && order.join(' ') === 'pebble the-long-walk*'
      && /nothing needs you/.test(calmLine) && /nothing is stuck/.test(calmLine)
      && busyLine.includes(`${totals.needsYou} things need you`) && busyLine.includes(`${totals.running} working`)
      && (totals.stuck ? busyLine.includes(`${totals.stuck} stuck`) : busyLine.includes('nothing is stuck')),
    `${tileWent} · ${order.join(' ')} · «${calmLine}» · «${busyLine}» · ${JSON.stringify(totals)}`);

  // 7 · Back, reload, and every old destination
  await act(async () => {
    const landed = new Promise((r) => { const d = () => { w.removeEventListener('popstate', d); r(null); }; w.addEventListener('popstate', d); setTimeout(d, 500); });
    w.history.back();
    await landed;
    await new Promise((r) => setTimeout(r, 0));
  });
  const backHome = home() && w.location.pathname === '/';
  const reloads = [];
  for (const path of ['/p/quire', '/machine/accounts', '/chats', '/']) {
    await remount(path);
    await settle();
    reloads.push(path === '/p/quire' ? head() === 'Quire' : path === '/' ? home()
      : path === '/chats' ? place() === 'Chat' : page() === 'Accounts');
  }
  await press('k');
  const offered = [...doc.querySelectorAll('[data-i]')].map((e) => e.textContent ?? '').join(' | ');
  await press('k');
  const wanted = ['New chat', 'Dashboard', 'Chat', 'Machine', 'Settings',
    ...MACHINE_ROWS.map((r) => `Machine › ${r.label}`), 'Machine › Folders',
    'Machine › Update', 'Machine › This computer', 'Machine › Sessions and plan limits', 'Light theme'];
  ok('Back from a project is the Dashboard, a reload redraws the page it was on, and every old destination is offered',
    backHome && reloads.every(Boolean) && wanted.every((x) => offered.includes(x))
      && !!nav('Chats') && !!nav('Settings') && !nav('Machine') && !!machinesBtn(),
    `${backHome} ${JSON.stringify(reloads)} ${wanted.filter((x) => !offered.includes(x))}`);

  // 8 · low quota on the account in use, and still nothing asked
  const account = picker('Account').querySelector('button');
  asked.length = 0;
  await type(field(), 'is the plan nearly spent');
  await click(send());
  await settle();
  ok('the account in use is under the line: its chip carries an amber dot and the words, and the send still asks nothing',
    /low quota/.test(account.getAttribute('aria-label') ?? '') && !!account.querySelector('.dv-dot--ask')
      && account.textContent.includes('low quota')
      && asked.some((a) => a.type === 'chat.create') && dialogs() === 0,
    `${account.getAttribute('aria-label')} · ${asked.map((a) => a.type)}`);
}

ok('no screen the panel opened let a rejection go unhandled',
  unhandled.length === 0, [...new Set(unhandled)].slice(0, 5).join('\n    '));
await finish();
