#!/usr/bin/env node
/** Chat, Machine tabs and legacy branch links, mounted and pressed in jsdom.
 *
 *     cd web && node scripts/test-drive-machine.mjs
 */
import { mountWorld } from './panel-world.mjs';

const {
  load, w, doc, act,
  useFleet, useDivanStore, answered, silent,
  useThresholds, DEFAULT_THRESHOLDS,
  fixture, queueTicket, fakeHost,
  seed, asked, unhandled,
  remount,
  place, machineTab, find, labelledBtn, click, type,
  ok, group, finish,
} = await mountWorld('drive-machine');

group('Chat and Machine (HANDOVER §4.8, §4.9), and where a branch link leads');
{
  const { useLogs, logKey } = await load('src/lib/timeline.js');
  const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => {}); };
  const reload = async (path) => {
    await remount(path);
    await settle();
  };
  const sent = (type, pred = () => true) => asked.some((a) => a.type === type && pred(a.data ?? {}));
  const byText = (sel, words, within = doc) => [...within.querySelectorAll(sel)]
    .find((e) => (e.textContent ?? '').trim() === words) ?? null;
  const now = Date.now() / 1000;
  const prior = useFleet.getState().call;
  const priorDivan = useDivanStore.getState().snaps;
  let studioSnap = fixture.studio();
  await act(async () => {
    useFleet.setState({ call: async (key, type, data) => {
      if (type === 'divan.snapshot') {
        asked.push({ key, type, data });
        if (key === 'studio') return studioSnap;
        throw new Error('That computer did not answer');
      }
      if (type === 'chat.autoarchive' && key === 'studio') {
        asked.push({ key, type, data });
        return { hours: data?.hours ?? 24 };
      }
      if (type === 'ustabasi.list') {
        return { available: true, queue: { last_tick: Date.now() / 1000 }, tickets: [
          queueTicket({ id: 177, title: 'Show pending agent questions as a floating chat on the dashboard',
            status: 'queued', stage: '', round: 0, escalation: '', ask: '' }),
        ] };
      }
      if (type === 'agent.store') {
        asked.push({ key, type, data });
        return { sources: [{ id: 'hermes', label: 'Hermes', repo: 'x/hermes', note: '',
          items: [{ id: 'reviewer', label: 'Reviewer', glyph: 'R', about: 'reads a diff' }] }] };
      }
      return prior(key, type, data);
    } });
    seed(useDivanStore, { snaps: { studio: answered(studioSnap, now) } });
  });

  // The conversation the Chat place lands on: filed under Quire, a picture in
  // the question, an approval waiting, and two tickets its agent filed — one
  // the board has a card for (#41, k1) and one it has not (#99).
  const host = fakeHost();
  await act(async () => {
    seed(useFleet, { hosts: { studio: { ...host, chats: host.chats.map((c) => (
      c.id === 'c1' ? { ...c, project_id: 'p-quire', updated_at: now - 5 } : { ...c, updated_at: now - 120 })) } } });
    seed(useLogs, { logs: { [logKey('studio', 'c1')]: {
      items: [
        { kind: 'user', id: 'u1', ts: now - 300, text: 'Students keep asking about refunds.', queued: false,
          attachments: [{ kind: 'image', path: '/tmp/refunds.png', name: 'refunds.png' }] },
        { kind: 'assistant', id: 'a1', ts: now - 290, segment: 0, text: 'Agreed. I put it in Ice Box.', done: true },
        { kind: 'tool', id: 't1', ts: now - 280, tool: 'Bash', input: { command: 'ustabasi add retry.json' },
          output: '#41 queued: Webhook retry policy  (worker opus, verifier opus)', isError: false, running: false },
        { kind: 'tool', id: 't2', ts: now - 270, tool: 'Bash', input: { command: 'ustabasi add refund.json' },
          output: '#177 queued: Show pending agent questions as a floating chat on the dashboard  (worker opus, verifier opus)',
          isError: false, running: false },
        // The same filing read twice — a replay handing the output back — is one entry.
        { kind: 'tool', id: 't3', ts: now - 265, tool: 'Bash', input: { command: 'ustabasi show 177' },
          output: '#177 queued: Show pending agent questions as a floating chat on the dashboard  (worker opus, verifier opus)',
          isError: false, running: false },
        { kind: 'approval', id: 'p1', ts: now - 260, requestId: 'r9', tool: 'Bash', input: { command: 'git push' },
          preview: 'git push', danger: false, reason: null, decision: null },
      ],
      seq: 10, truncated: false, busy: false, pending: [], loading: false, error: null,
    } } });
  });

  // 3 · lands writable, and every chat is still reachable
  await reload('/chats');
  const landed = place() === 'Chat' && !!doc.querySelector('textarea[name="composer"]')
    && (doc.body.textContent ?? '').includes('Students keep asking about refunds.');
  await reload('/p/quire/chat/c2');
  const cold = (doc.body.textContent ?? '').includes('Safari login') && w.location.pathname === '/p/quire/chat/c2'
    && !!doc.querySelector('textarea[name="composer"]');
  await reload('/p/quire');
  const listed = [...doc.querySelectorAll('button')].some((b) => (b.textContent ?? '').includes('Webhook retry policy'));
  await reload('/chats');
  const row = [...doc.querySelectorAll('button')].find((b) => (b.textContent ?? '').includes('Invoice PDF'));
  if (row) await click(row);
  await settle();
  const fromEarlier = w.location.pathname === '/chats/c3';
  ok('the Chat place lands in a writable chat without a choice; /p/<project>/chat/<id> draws one cold, the project’s page lists it, and the list beside it opens any other',
    landed && cold && listed && fromEarlier, JSON.stringify({ landed, cold, listed, fromEarlier }));

  // 3b · the list's lights, read from the chat (not this browser): a finished
  // turn nobody has looked at is green, one that failed is red, a helper left
  // running is a Thinking orb that says what it is (one task `working`, several
  // at once `weaving`), and the chat on screen is told seen.
  const before = useFleet.getState().hosts.studio.chats;
  const t0 = Date.now() / 1000;
  asked.length = 0;
  await act(async () => {
    const slot = useFleet.getState().hosts.studio;
    seed(useFleet, { hosts: { studio: { ...slot, chats: slot.chats.map((c) => (
      c.id === 'c1' ? { ...c, status: 'idle', bg: [{ id: 't1', kind: 'local_bash', label: 'npm run build', since: t0 }] }
      : c.id === 'c2' ? { ...c, status: 'idle', done_at: t0 - 10, done_failed: 1, seen_at: null }
      : c.id === 'c3' ? { ...c, status: 'idle', done_at: t0 - 5, done_failed: 0, seen_at: t0 - 60 }
      : c)) } } });
  });
  await settle();
  const rowOf = (id) => doc.querySelector(`[data-chat-title="${id}"]`)?.closest('button');
  const lightOf = (id) => rowOf(id)?.querySelector('[data-chat-light]')?.getAttribute('data-chat-light') ?? null;
  const orbOf = (id) => {
    const c = rowOf(id)?.querySelector('[data-chat-light] canvas[data-orb]');
    return c ? `${c.dataset.orb}-${c.dataset.orbSize}` : null;
  };
  const lights = { c1: lightOf('c1'), c2: lightOf('c2') };
  const bgSays = (rowOf('c1')?.textContent ?? '').includes('In the background · npm run build');
  const orbs = { one: orbOf('c1'), failed: orbOf('c2') };
  const seenAsked = asked.filter((a) => a.type === 'chat.seen').map((a) => a.data.chat_id);
  await act(async () => {
    const slot = useFleet.getState().hosts.studio;
    seed(useFleet, { hosts: { studio: { ...slot, chats: slot.chats.map((c) => (
      c.id === 'c1' ? { ...c, bg: [{ id: 't1', kind: 'local_bash', label: 'npm run build', since: t0 },
        { id: 't2', kind: 'local_agent', label: 'review', since: t0 }] } : c)) } } });
  });
  await settle();
  orbs.several = orbOf('c1');
  const manySays = (rowOf('c1')?.textContent ?? '').includes('2 tasks in the background');
  ok('a chat row lights from the chat: red for a failed turn nobody looked at, a Thinking orb with what it is for work left in the background (one task `working`, two at once `weaving`), and the chat on screen is told seen (chat.seen) and no other',
    lights.c1 === 'background' && lights.c2 === 'failed' && bgSays && manySays
      && orbs.one === 'working-20' && orbs.several === 'weaving-20' && orbs.failed === null
      && seenAsked.length === 1 && seenAsked[0] === 'c3',
    JSON.stringify({ lights, bgSays, manySays, orbs, seenAsked }));
  await act(async () => {
    const slot = useFleet.getState().hosts.studio;
    seed(useFleet, { hosts: { studio: { ...slot, chats: before } } });
  });

  // 1 · send, stream, bubble, interrupt, approval, picture, mic
  w.SpeechRecognition = class { start() { setTimeout(() => this.onstart?.(), 0); } stop() { this.onend?.(); } abort() { this.onend?.(); } };
  await reload('/chats');
  let words = [...doc.querySelectorAll('div')].find((e) => [...e.childNodes]
    .some((n) => n.nodeType === 3 && n.textContent === 'Students keep asking about refunds.'));
  while (words && words.style?.background !== 'var(--dv-s2)') words = words.parentElement;
  const bubble = !!words && words.parentElement?.style.justifyContent === 'flex-end';
  const plain = [...doc.querySelectorAll('span, div, p')]
    .find((e) => (e.textContent ?? '').trim() === 'Agreed. I put it in Ice Box.' && !e.querySelector('*'));
  let lit = plain; let plainText = !!plain;
  while (lit && lit !== doc.body) { if (lit.style?.background === 'var(--dv-s2)') plainText = false; lit = lit.parentElement; }
  const picture = !!doc.querySelector('img[alt="refunds.png"], img[src*="refunds.png"]');
  await type(doc.querySelector('textarea[name="composer"]'), 'How did the paywall copy do?');
  await act(async () => {
    doc.querySelector('textarea[name="composer"]').dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  });
  await settle();
  const said = sent('chat.send', (d) => d.chat_id === 'c1' && d.text === 'How did the paywall copy do?');
  const feed = (seq, event, data = {}) => useLogs.getState().feed('studio', { seq, event, chat_id: 'c1', ts: now, data });
  await act(async () => {
    feed(11, 'message.user', { text: 'How did the paywall copy do?' });
    feed(12, 'turn.started');
    feed(13, 'text.delta', { segment: 1, text: 'The analytics source ' });
  });
  const half = (doc.body.textContent ?? '').includes('The analytics source');
  await act(async () => { feed(14, 'text.delta', { segment: 1, text: 'is not connected yet.' }); });
  const whole = (doc.body.textContent ?? '').includes('The analytics source is not connected yet.');
  const stop = find('Stop') ?? labelledBtn('Stop');
  if (stop) await click(stop);
  const stopped = sent('chat.interrupt', (d) => d.chat_id === 'c1');
  await act(async () => { feed(15, 'turn.done', {}); });
  // An approval card's answers are pressed once it has been on screen a moment.
  const { APPROVAL_SETTLE_MS } = await load('src/components/Timeline.js');
  await act(() => new Promise((r) => setTimeout(r, APPROVAL_SETTLE_MS + 50)));
  await click(find('Allow'));
  const allowed = sent('approval.respond', (d) => d.request_id === 'r9' && d.decision === 'allow');
  const dictate = labelledBtn('Dictate');
  if (dictate) await click(dictate);
  const consent = find('Allow cloud speech');
  if (consent) await click(consent);
  const listening = () => !!dictate && (dictate.getAttribute('aria-pressed') === 'true' || !!labelledBtn('Stop dictating')
    || dictate.disabled);
  // Starting to listen is asynchronous; a loaded machine takes longer than one settle.
  for (let i = 0; i < 30 && !listening(); i++) {
    await act(async () => { await new Promise((r) => setTimeout(r, 100)); });
  }
  const mic = listening();
  if (labelledBtn('Stop dictating')) await click(labelledBtn('Stop dictating'));
  delete w.SpeechRecognition;
  ok('a message sends chat.send and the reply streams in; the user is a right-hand --glass-2 bubble and Hermes plain text; interrupt, approval, the picture and the mic are there and work',
    said && half && whole && bubble && plainText && stopped && allowed && picture && mic,
    JSON.stringify({ said, half, whole, bubble, plainText, stopped, allowed, picture, mic }));

  // 2 · the card it filed: a press opens the card in the chat, and only its
  // Go details leaves for that ticket's own page.
  const entry = (id) => doc.querySelector(`.dv-cardlink[data-ticket="${id}"]`);
  const cardOf = (id) => doc.querySelector(`[data-ticket-card="${id}"]`);
  const linkText = entry(41)?.textContent ?? '';
  // Each row says its real state: #41 from its board card, #177 (no card) from
  // the queue, which the chat asks because it filed something.
  for (let i = 0; i < 20 && doc.querySelector('[data-filed="177"]')?.getAttribute('data-state') !== 'queued'; i++) {
    await act(async () => { await new Promise((r) => setTimeout(r, 25)); });
  }
  const rowStates = { 41: doc.querySelector('[data-filed="41"]')?.getAttribute('data-state'),
                      177: doc.querySelector('[data-filed="177"]')?.getAttribute('data-state'),
                      word177: entry(177)?.textContent ?? '' };
  ok('a filed ticket\'s row says its real state: #41 its board card\'s, #177 (no card) the queue\'s, never a Queued nobody read',
    rowStates[41] === 'running' && rowStates[177] === 'queued' && rowStates.word177.startsWith('queued#177'),
    JSON.stringify(rowStates));
  // #177, the shape the person pressed: queued, no card on any board.
  await click(entry(177));
  await settle();
  const card177 = cardOf(177);
  const stayed = w.location.pathname === '/chats/c1' && place() === 'Chat'
    && !!doc.querySelector('textarea[name="composer"]')
    && (doc.body.textContent ?? '').includes('Students keep asking about refunds.');
  const inline = !!card177 && entry(177).getAttribute('aria-expanded') === 'true'
    && entry(177).getAttribute('aria-controls') === card177.id
    && (card177.textContent ?? '').includes('#177')
    && (card177.textContent ?? '').includes('Show pending agent questions as a floating chat on the dashboard')
    && !cardOf(41) && doc.querySelectorAll('[data-ticket-card]').length === 1;
  const go177 = card177?.querySelector('button[data-go-details="177"]');
  const goWord = go177?.textContent;
  await click(go177);
  await settle();
  for (let i = 0; i < 10 && !labelledBtn('Back to the wall'); i++) {
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
  const toQueue = w.location.pathname === '/machine/terminal/ustabasi/177' && !!labelledBtn('Back to the wall')
    && (labelledBtn('Back to the wall').closest('div[style]')?.parentElement?.textContent ?? doc.body.textContent ?? '')
      .includes('Show pending agent questions as a floating chat on the dashboard');
  const backWord = doc.querySelector('header .dv-back')?.textContent ?? '';
  await act(async () => {
    const landed = new Promise((r) => { const d = () => { w.removeEventListener('popstate', d); r(null); }; w.addEventListener('popstate', d); setTimeout(d, 500); });
    doc.querySelector('header .dv-back').dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
    await landed;
    await new Promise((r) => setTimeout(r, 0));
  });
  await settle();
  const returned = w.location.pathname === '/chats/c1' && place() === 'Chat'
    && (doc.body.textContent ?? '').includes('Students keep asking about refunds.');
  // #41 has a card on Quire's board: Go details is that card's page.
  await click(entry(41));
  await settle();
  const one41 = doc.querySelectorAll('[data-ticket-card="41"]').length === 1
    && w.location.pathname === '/chats/c1' && (cardOf(41)?.textContent ?? '').includes('In Progress');
  await click(cardOf(41).querySelector('button[data-go-details="41"]'));
  await settle();
  const toCard = w.location.pathname === '/p/quire/c/k1';
  await act(async () => {
    const landed = new Promise((r) => { const d = () => { w.removeEventListener('popstate', d); r(null); }; w.addEventListener('popstate', d); setTimeout(d, 500); });
    doc.querySelector('header .dv-back').dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
    await landed;
    await new Promise((r) => setTimeout(r, 0));
  });
  await settle();
  const backFromCard = w.location.pathname === '/chats/c1' && place() === 'Chat';
  ok('a filed card is an entry under its message: a press opens the card in the chat and stays, Go details opens that ticket, Back returns to the chat',
    linkText.includes('In Progress') && linkText.includes('Webhook retry policy')
    && stayed && inline && goWord === 'Go details' && toQueue && backWord.includes('Chats') && returned
    && one41 && toCard && backFromCard,
    JSON.stringify({ linkText, stayed, inline, goWord, toQueue, backWord, returned, one41, toCard, backFromCard }));

  // …a second press folds it away, the keyboard drives the same two steps,
  // and a plain link in a message is still a plain link.
  await reload('/chats/c1');
  const once = doc.querySelectorAll('.dv-cardlink[data-ticket="177"]').length === 1
    && doc.querySelectorAll('.dv-cardlink[data-ticket="41"]').length === 1 && !doc.querySelector('[data-ticket-card]');
  await click(entry(177));
  await click(entry(177));
  const folded = !cardOf(177) && entry(177).getAttribute('aria-expanded') === 'false'
    && w.location.pathname === '/chats/c1';
  const isButton = entry(177).tagName === 'BUTTON' && entry(177).getAttribute('type') === 'button';
  ok('a reload draws each filed ticket once and closed; a second press folds the card away; the entry is a real button',
    once && folded && isButton, JSON.stringify({ once, folded, isButton }));

  // 4 · three underline tabs (Accounts, Terminal, Settings), each at its own
  // path; Settings holds the focused computer's settings (Screen, Folders,
  // default folder, idle-chat archiving, CLI tools), waiting Update, General
  // and More (Passwords, Update); Accounts holds Quota and Executors above sign-ins.
  await reload('/machine/machines');
  // With one computer paired, clicking the title still opens the picker list.
  await click(doc.querySelector('[data-machine-picker]'));
  const singlePickerOpened = doc.querySelectorAll('[data-machine-picker-menu] [data-machine]').length === 1;
  await click(doc.querySelector('[data-machine-picker]'));
  // Add button beside the title opens pairing.
  await click(doc.querySelector('.dv-mhead-add'));
  const pairOpened = (doc.querySelector('.dv-mhead-pair')?.textContent ?? '').includes('divan pair --name Panel');
  await click(doc.querySelector('.dv-mhead-add'));

  const paths = [];
  for (const label of ['Accounts', 'Terminal', 'Settings']) {
    await click(machineTab(label));
    paths.push(w.location.pathname);
  }
  const under = { singlePickerOpened, pairOpened };
  for (const [label, v] of [['Screen', 'screen'], ['Folders', 'projects'], ['Update', 'update']]) {
    await click(machineTab('Settings'));
    await click([...doc.querySelectorAll('[data-machine-page] button')].find((b) => (b.textContent ?? '').trim().startsWith(label)));
    under[v] = w.location.pathname === `/machine/${v}`;
  }
  for (const [label, v] of [['Plan limits', 'fleet'], ['Change', 'quota']]) {
    await click(machineTab('Accounts'));
    await click([...doc.querySelectorAll('[data-machine-page] button')].find((b) => (b.textContent ?? '').trim() === label));
    under[v] = w.location.pathname === `/machine/${v}`;
  }
  await click(machineTab('Accounts'));
  const accountsText = doc.querySelector('[data-machine-page]')?.textContent ?? '';
  under.accountsOrder = accountsText.includes('Quota') && !accountsText.includes('Executors')
    && accountsText.indexOf('Quota') < accountsText.indexOf('Add Claude account');
  await click(machineTab('Settings'));
  const settingsText = doc.querySelector('[data-machine-page]')?.textContent ?? '';
  under.sections = settingsText.includes('Default folder') && settingsText.includes('Archive idle chats')
    && settingsText.includes('Installed') && settingsText.includes('new chats start with')
    && settingsText.includes('Passwords') && !/Add a computer|origin\/main/.test(settingsText)
    && settingsText.indexOf('Default folder') < settingsText.indexOf('General')
    && settingsText.indexOf('General') < settingsText.indexOf('Passwords')
    && !doc.querySelector('nav[aria-label^="Under"]')
    && !doc.querySelector('[aria-label="Machine"].dv-seg');
  // Terminal: a tile opened over the wall takes a command and shows what comes back.
  await click(machineTab('Terminal'));
  if (find('Chats')) await click(find('Chats'));
  const addAll = [...doc.querySelectorAll('button')].find((b) => /^Add \d/.test((b.textContent ?? '').trim()));
  if (addAll) await click(addAll);
  const tileEl = [...doc.querySelectorAll('button')].find((b) => b.querySelector('button[title="Rename this chat"]')
    && (b.textContent ?? '').includes('Webhook retry policy'));
  if (tileEl) await click(tileEl);
  await settle();
  const box = doc.querySelector('textarea[name="composer"]');
  if (box) {
    await type(box, 'git status');
    await act(async () => { box.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
    await act(async () => { feed(16, 'text.delta', { segment: 2, text: 'On branch main, nothing to commit.' }); });
  }
  const command = sent('chat.send', (d) => d.chat_id === 'c1' && d.text === 'git status')
    && (doc.body.textContent ?? '').includes('On branch main, nothing to commit.');
  await act(async () => { w.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); });
  // account.login and account.delete, from Settings › This computer › Accounts
  await reload('/machine/preferences');
  const accountsRow = [...doc.querySelectorAll('nav button')].find((b) => (b.textContent ?? '').trim().startsWith('Accounts'));
  if (accountsRow) await click(accountsRow);
  await settle();
  if (find('Sign in')) await click(find('Sign in'));
  await settle();
  if (find('Start')) await click(find('Start'));
  await settle();
  const login = sent('account.login', (d) => d.account_id === 'a3');
  if (find('Cancel')) await click(find('Cancel'));
  await settle();
  const del = [...doc.querySelectorAll('button')].filter((b) => (b.textContent ?? '').trim() === 'Delete')[0];
  if (del) await click(del);
  await settle();
  const confirmDel = [...doc.querySelectorAll('button')].filter((b) => (b.textContent ?? '').trim() === 'Delete').pop();
  if (confirmDel) await click(confirmDel);
  await settle();
  const deleted = sent('account.delete');
  ok('Machine has three underline tabs at their own paths (Accounts, Terminal, Settings), Add pairing toggle, and single-computer picker; Screen, Folders and Update open from Settings; Plan limits and Change open from Accounts; Quota stands above sign-ins on Accounts, with no Executors list; Settings orders computer settings, General and More; Terminal takes a command; account.login and account.delete still go out',
    JSON.stringify(paths) === JSON.stringify(['/machine/accounts', '/machine/terminal', '/machine/settings'])
    && Object.values(under).every(Boolean)
    && command && login && deleted,
    JSON.stringify({ paths, under, command, login, deleted }));

  // 5 · opening the title lists every computer (online/unreachable + last seen);
  // choosing another changes fleet focus and the page follows it; quota ring on Accounts
  studioSnap = { ...fixture.studio(), quota: { enabled: true, accounts: 2, blocked: 0, spent: false,
    left: 0.64, resets_at: now + 2 * 86_400, unknown: false } };
  const mini = { ...fakeHost(), cfg: { ...fakeHost().cfg, name: 'mini' }, info: { ...fakeHost().info, name: 'mini', default_cwd: '/Users/x/work', default_cwd_chosen: true }, status: 'offline', chats: [] };
  await act(async () => {
    seed(useFleet, { hosts: { studio: useFleet.getState().hosts.studio, mini }, order: ['studio', 'mini'], focus: 'studio' });
    seed(useDivanStore, { snaps: { studio: answered(studioSnap, now),
      mini: silent(answered(fixture.mini(), now - 3 * 3600), 'connection refused') } });
  });
  await reload('/machine/accounts');
  const ring = doc.querySelector('[data-quota] .dv-ring');
  const quotaText = doc.querySelector('[data-quota]')?.textContent ?? '';
  const okRing = ring?.style.getPropertyValue('--p') === '64%' && !ring.classList.contains('dv-ring--low')
    && quotaText.includes('64%') && /Resets/.test(quotaText) && !quotaText.includes('low');
  const calmAccounts = (accts) => accts
    .filter((a) => a.logged_in)
    .map((a) => (a.expires_at ? { ...a, expires_at: now + 90 * 86_400 } : a));
  const origStudioAccounts = useFleet.getState().hosts.studio.accounts;
  await act(async () => {
    const cur = useFleet.getState().hosts;
    useFleet.setState({ hosts: {
      ...cur,
      studio: { ...cur.studio, accounts: calmAccounts(cur.studio.accounts) },
      mini: { ...cur.mini, accounts: calmAccounts(cur.mini.accounts) },
    } });
  });
  const noThinMark = !machineTab('Accounts')?.querySelector('.dv-dot--ask');
  await act(async () => { useThresholds.setState({ thresholds: { warn: 0.7, stop: 0.05 } }); });
  const lowRing = doc.querySelector('[data-quota] .dv-ring')?.classList.contains('dv-ring--low')
    && doc.querySelector('[data-quota] [data-low]')?.textContent === 'low';
  const thinMark = noThinMark && !!machineTab('Accounts')?.querySelector('.dv-dot--ask')
    && (machineTab('Accounts')?.textContent ?? '').includes('needs you');
  await act(async () => {
    useThresholds.setState({ thresholds: DEFAULT_THRESHOLDS });
    const cur = useFleet.getState().hosts;
    useFleet.setState({ hosts: { ...cur, studio: { ...cur.studio, accounts: origStudioAccounts } } });
  });

  await reload('/machine/settings');
  const studioArchive = doc.querySelector('[data-machine-page] select[aria-label="Archive idle chats"]')?.value;
  await click(doc.querySelector('[data-machine-picker]'));
  const menu = doc.querySelector('[data-machine-picker-menu]');
  const studioRow = menu?.querySelector('[data-machine="studio"]')?.textContent ?? '';
  const miniRowEl = menu?.querySelector('[data-machine="mini"]');
  const miniRow = miniRowEl?.textContent ?? '';
  const retryBtn = [...(miniRowEl?.querySelectorAll('button') ?? [])].find((b) => b.textContent.trim() === 'Try again');
  const hasRetryRemove = !!retryBtn
    && [...(miniRowEl?.querySelectorAll('button') ?? [])].some((b) => b.textContent.trim() === 'Remove');
  asked.length = 0;
  await click(retryBtn);
  await settle();
  const retriedMini = asked.some((a) => a.key === 'mini' && a.type === 'divan.snapshot')
    && useFleet.getState().focus === 'studio' && !!doc.querySelector('[data-machine-picker-menu]');
  await click(miniRowEl?.querySelector('.dv-mpick-pick'));
  await settle();
  const miniDetailReset = studioArchive === '24'
    && !doc.querySelector('[data-machine-page] select[aria-label="Archive idle chats"]')
    && doc.querySelector('[data-machine-page] select[aria-label="Default folder"]')?.value === '/Users/x/work';
  const switchedFocus = useFleet.getState().focus === 'mini'
    && w.location.pathname === '/machine/on/mini/settings'
    && (doc.querySelector('[data-machine-picker] .dv-mpick-title')?.textContent ?? '') === 'mini'
    && !!doc.querySelector('[data-computer="mini"]')
    && miniDetailReset;
  await act(async () => { useFleet.getState().setFocus('studio'); });
  await settle();
  ok('opening the title lists every computer with online or unreachable and last seen (plus working Try again and Remove on the unreachable row); choosing another changes fleet focus and resets ComputerDetail to that computer; the quota ring and Accounts tab amber dot reflect thin quota',
    studioRow.includes('studio') && studioRow.includes('online') && studioRow.includes('seen just now')
    && miniRow.includes('mini') && miniRow.includes('unreachable') && miniRow.includes('last seen 3h')
    && hasRetryRemove && retriedMini && switchedFocus && okRing && lowRing && thinMark,
    JSON.stringify({ studioRow, miniRow, hasRetryRemove, retriedMini, studioArchive, miniDetailReset, switchedFocus, path: w.location.pathname, okRing, lowRing, thinMark }));

  // 6 · Machine › Settings sets what the next new chat opens with
  await reload('/machine/settings');
  // General is the New chats section itself (7 Nov 2026), and since 26 Nov a
  // row a setting with its answer at the end: the model and the account are
  // each chosen from a list on their own row.
  const pickRow = async (row, label) => {
    const list = doc.querySelector(`[data-machine-page] select[aria-label="${row}"]`);
    const option = [...(list?.options ?? [])].find((o) => (o.textContent ?? '').trim().startsWith(label));
    if (!list || !option) return;
    await act(async () => {
      Object.getOwnPropertyDescriptor(w.HTMLSelectElement.prototype, 'value').set.call(list, option.value);
      list.dispatchEvent(new w.Event('change', { bubbles: true }));
    });
  };
  await pickRow('Model', 'Sonnet 5');
  await pickRow('Account', 'yakup@');
  await reload('/');
  const chips = [...doc.querySelectorAll('.dv-picker')].map((b) => (b.textContent ?? '').trim());
  ok('the default account and model set in Machine › Settings are what the composer’s chips show for the next chat',
    chips.some((c) => c.includes('Sonnet 5')) && chips.some((c) => c.includes('yakup@')), JSON.stringify(chips));

  // 7 · a branch has no page any more (ustabasi #147): a cold link to one is
  // the product it named, with nothing of the branch's on it.
  await reload('/p/quire/b/Engineering');
  const cold7 = w.location.pathname;
  const page7 = !!doc.querySelector('[data-branch]') || (doc.body.textContent ?? '').includes('What the agent did');
  await reload('/p/hush/b/App%20Review');
  ok('a link kept to a branch page opens the product it named, and no branch page',
    cold7 === '/p/quire' && !page7 && w.location.pathname === '/p/hush'
    && !doc.querySelector('[data-branch]')
    && (doc.querySelector('[data-project-head]')?.textContent ?? '') === 'Hush',
    `${cold7} · ${w.location.pathname}`);

  await act(async () => {
    useFleet.setState({ call: prior });
    seed(useDivanStore, { snaps: priorDivan });
    seed(useFleet, { hosts: { studio: fakeHost() }, order: ['studio'] });
  });
  await reload('/');
}

ok('no screen the panel opened let a rejection go unhandled',
  unhandled.length === 0, [...new Set(unhandled)].slice(0, 5).join('\n    '));
await finish();
