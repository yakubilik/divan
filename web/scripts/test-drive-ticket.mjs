#!/usr/bin/env node
/** The ticket page, Waiting on you and queue notifications, mounted in jsdom.
 *
 *     cd web && node scripts/test-drive-ticket.mjs
 */
import { mountWorld } from './panel-world.mjs';

const {
  load, w, doc, act,
  useFleet, useDivanStore, answered, useDock,
  boards, queueTicket,
  seed, asked, runAsks, unhandled,
  remount,
  place, home, click, type,
  ok, group, finish,
} = await mountWorld('drive-ticket');

group('the ticket and Waiting on you (HANDOVER §4.4, §4.6)');
{
  const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => {}); };
  const now = Math.floor(Date.now() / 1000);
  const base = boards(now).busy[0].snap;
  const c = (id, over) => ({ ...base.cards[0], id, summary: '', agent_detail: '', ...over });
  const snap = {
    ...base,
    projects: base.projects.map((p) => (p.slug !== 'quire' ? p : { ...p, open_items: [
      { id: 'o1', project_id: p.id, title: 'Generate a Shopier API key', body: 'Paste it into the project.',
        state: 'todo', owner: '', area: 'payments', sort: 0, comments: [], created_at: now - 3 * 86400,
        updated_at: now - 3 * 86400, closed_at: null },
      { id: 'o2', project_id: p.id, title: 'Domain transfer', body: '', state: 'waiting', owner: 'Bedirhan',
        area: '', sort: 1, comments: [], created_at: now - 5 * 86400, updated_at: now, closed_at: null },
    ] })),
    cards: [
      ...base.cards.filter((x) => x.id !== 'k2'),
      c('k2', { title: 'Stripe keys', agent_status: 'asking', agent_status_at: now - 1800, ustabasi_id: 42,
                summary: 'Live keys go in before launch.',
                agent_detail: 'The test keys work. Use the live ones now, or wait for the review?' }),
      c('dc', { title: 'Paywall copy', executor: 'assistant', agent_status: 'asking', agent_status_at: now - 3600,
                ustabasi_id: 43, agent_detail: 'Keep the calm version, or test the urgent one?' }),
      c('s1', { title: 'Exam timer', agent_status: 'blocked', agent_status_at: now - 9000, ustabasi_id: 45,
                agent_detail: 'Test fails on Safari 17.' }),
      c('q1', { title: 'Audit log', column: 'queued', position: 0, agent_status: 'queued', agent_status_at: now - 100,
                ustabasi_id: 46 }),
    ],
  };
  const FACE = { goal: 'Make the retries survive a restart', done_criteria: ['retries survive a restart'],
                 verify_cmd: 'npm test -- retries', constraints: [], paths: ['src/webhooks/retry.ts'], notes: '' };
  const STATUS = { 41: 'running', 42: 'blocked', 43: 'blocked', 45: 'failed', 46: 'queued' };
  const prior = useFleet.getState().call;
  let page41 = 0;
  await act(async () => {
    useFleet.setState({ call: async (key, type, data) => {
      if (type === 'divan.card.get') {
        asked.push({ key, type, data });
        const card = snap.cards.find((x) => x.id === data.card_id);
        const id = card?.ustabasi_id ?? null;
        return { card: { ...card, agent: FACE }, project: null, run: null,
          ticket: id == null ? null : queueTicket({ id, title: card.title, status: STATUS[id] ?? 'running',
            ask: card.agent_detail, escalation: '', notes: [], note_count: 0, verdict: null, steps: [],
            started_at: now - 900, round_started_at: now - 900, created_at: now - 3600, last_event: null }) };
      }
      if (type === 'ustabasi.run' && data.id === 41) {
        runAsks.push(data);
        page41 += 1;
        return { available: true, reason: '', run: 'r-41', live: true, caught_up: false, shots: [],
          cursor: `c${page41}`, reset: !data.cursor,
          events: data.cursor ? [{ k: 'text', text: `Wrote step ${page41}` }]
            : [{ k: 'text', text: 'Reading the webhook handler first.' }] };
      }
      if (type === 'divan.project.open') {
        asked.push({ key, type, data });
        return { project_id: data.project_id, open_items: [] };
      }
      return prior(key, type, data);
    } });
    seed(useDivanStore, { snaps: { studio: answered(snap, now) } });
    useDock.setState({ minimised: ['studio:k2', 'studio:dc', 'studio:s1', 'studio:h1'], closed: {}, raised: [] });
  });
  const reload = async (path) => {
    await remount(path);
    await settle();
  };
  const backBtn = () => doc.querySelector('header .dv-back');
  const goBack = async () => {
    await act(async () => {
      const landed = new Promise((r) => { const d = () => { w.removeEventListener('popstate', d); r(null); }; w.addEventListener('popstate', d); setTimeout(d, 500); });
      backBtn().dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
      await landed;
      await new Promise((r) => setTimeout(r, 0));
    });
    await settle();
  };
  const sent = (type, pred) => asked.some((a) => a.type === type && a.key === 'studio' && pred(a.data));
  const live = () => [...doc.querySelectorAll('[data-live] .dv-live')]
    .map((r) => [r.querySelector('.dv-step-at')?.textContent ?? '', r.querySelector('.t')?.textContent ?? '']);
  const byText = (sel, words, within = doc) => [...within.querySelectorAll(sel)]
    .find((e) => (e.textContent ?? '').trim() === words) ?? null;

  // 5 · Waiting on you
  await reload('/');
  const seeAll = byText('#needs-you ~ a, .dv-sec a', 'See all');
  await click(seeAll);
  const title = doc.querySelector('h1.dv-waiting-title')?.textContent;
  const groups = [...doc.querySelectorAll('[data-waiting] [data-group] h3')].map((h) => h.textContent);
  const asking = [...doc.querySelectorAll('[data-group="w-asking"] [data-wait]')].map((e) => e.dataset.wait);
  const plate = [...doc.querySelectorAll('[data-group="w-plate"] [data-plate]')].map((e) => e.dataset.plate);
  const k2 = doc.querySelector('[data-wait="studio:k2"]');
  asked.length = 0;
  await click(byText('button', 'Use the live ones now', k2));
  const noted = sent('ustabasi.note', (d) => d.id === 42 && d.text === 'Use the live ones now');
  const k2Gone = !doc.querySelector('[data-wait="studio:k2"]');
  const cardItem = doc.querySelector('[data-plate="studio:h1"]');
  const openItem = doc.querySelector('[data-plate="quire:o1"]');
  await click(byText('button', 'Mark done', cardItem));
  await click(byText('button', 'Comment', openItem));
  await type(openItem.querySelector('input'), 'Bedirhan has the account');
  await act(async () => { openItem.querySelector('form').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })); });
  await settle();
  await click(byText('button', 'Mark done', doc.querySelector('[data-plate="quire:o1"]')));
  const moved = sent('divan.card.move', (d) => d.card_id === 'h1' && d.column === 'done');
  const commented = sent('divan.project.open', (d) => d.item_id === 'o1' && d.comment === 'Bedirhan has the account');
  const closed = sent('divan.project.open', (d) => d.item_id === 'o1' && d.set?.state === 'done');
  ok('Waiting on you: the title states the counts, three groups oldest first, an answer is one press, and Mark done / Comment send their calls',
    w.location.pathname === '/waiting' && title === '3 answers, 2 tasks.'
    && JSON.stringify(groups) === JSON.stringify(['An agent is asking', 'A decision', 'On your plate'])
    && JSON.stringify(asking) === JSON.stringify(['studio:s1', 'studio:k2'])
    && JSON.stringify(plate) === JSON.stringify(['quire:o1', 'studio:h1'])
    && noted && k2Gone && moved && commented && closed,
    JSON.stringify({ path: w.location.pathname, title, groups, asking, plate, noted, k2Gone, moved, commented, closed }));

  // 1 · the asking card on the ticket, opened from Waiting on you
  await reload('/waiting');
  await click(byText('a', 'Open ticket', doc.querySelector('[data-wait="studio:k2"]')));
  await settle();
  const card = doc.querySelector('[data-asking]');
  const amber = !!card && card.classList.contains('dv-ask') && !card.classList.contains('dv-ask--stuck')
    && (card.textContent ?? '').includes('Use the live ones now, or wait for the review?');
  asked.length = 0;
  await click(byText('button', 'Use the live ones now', card));
  await settle();
  ok('the agent’s question is an amber-edged card; an answer sends ustabasi.note and the card leaves the asking state',
    amber && sent('ustabasi.note', (d) => d.id === 42 && d.text === 'Use the live ones now')
    && !doc.querySelector('[data-asking]') && !!doc.querySelector('[data-status="answered"]'),
    JSON.stringify({ amber, asked: asked.map((a) => [a.type, a.data?.text]) }));

  // 2 · one sentence into the run
  asked.length = 0;
  await type(doc.getElementById('t-say'), 'Batch the commit');
  await act(async () => { doc.querySelector('[data-live] form.dv-say').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })); });
  await settle();
  const said = live().find(([, t]) => t === 'You: Batch the commit');
  ok('a sentence typed into Say one sentence to the agent is sent as ustabasi.note to that ticket and appears in Live',
    !!doc.querySelector('label[for="t-say"]') && sent('ustabasi.note', (d) => d.id === 42 && d.text === 'Batch the commit')
    && !!said && /^\d\d:\d\d$/.test(said[0]), JSON.stringify(live()));

  // 7 · Back returns to where the ticket was opened from
  const backLabel = backBtn()?.textContent;
  await goBack();
  const toWaiting = w.location.pathname === '/waiting' && !!doc.querySelector('[data-waiting]');

  // 4 · the agent face and the side column
  await reload('/p/quire/c/k1');
  await settle();
  const face = doc.querySelector('details[data-agent-face]');
  const shut = !!face && !face.open;
  if (face) { face.open = true; }
  const terms = [...(face?.querySelectorAll('dt') ?? [])].map((d) => d.textContent);
  const rows = [...doc.querySelectorAll('[data-side] .dv-side-row .l')].map((l) => l.textContent);
  const human = doc.querySelector('[data-human]')?.textContent ?? '';
  asked.length = 0;
  await click(doc.querySelector('[data-side] [aria-haspopup="menu"]'));
  await click(byText('[role="menuitemradio"]', 'Research'));
  ok('the agent face is shut on open and holds Goal, Done when, Test, Files; the side column is the six rows and Executor sends divan.card.executor',
    shut && JSON.stringify(terms.slice(0, 4)) === JSON.stringify(['Goal', 'Done when', 'Test', 'Files'])
    && JSON.stringify(rows) === JSON.stringify(['Column', 'Executor', 'Machine', 'Branch', 'Runs alone', 'Opened'])
    && !human.includes(FACE.goal) && !human.includes(FACE.verify_cmd)
    && sent('divan.card.executor', (d) => d.card_id === 'k1' && d.executor === 'assistant'),
    JSON.stringify({ shut, terms, rows }));

  // 3 · Live moves while the run is going
  const first = live();
  await act(async () => { await new Promise((r) => setTimeout(r, 2800)); });
  await settle();
  const later = live();
  const fresh = later.find(([, t]) => /^Wrote step \d/.test(t));
  ok('Live shows the run’s latest steps as a mono time and a sentence, and grows while the run goes without a reload',
    first.some(([, t]) => t.startsWith('Reading the webhook handler first.'))
    && !!fresh && /^\d\d:\d\d$/.test(fresh[0]) && later.length > first.length
    && !!doc.querySelector('[data-live] .dv-step-at.dv-meta'),
    JSON.stringify({ first, later }));

  // the frame's Move back to Queued, under the side column
  asked.length = 0;
  await click(byText('aside button', 'Move back to Queued'));
  ok('Move back to Queued on an in-progress ticket sends divan.card.move to queued',
    sent('divan.card.move', (d) => d.card_id === 'k1' && d.column === 'queued'), JSON.stringify(asked));

  // 7 · every queue action the wall's ticket window offers, on the ticket
  const btn = (label) => byText('[data-queue] button', label);
  const offered = { running: [] };
  offered.running = [...doc.querySelectorAll('[data-queue] button')].map((b) => b.textContent);
  asked.length = 0;
  await click(btn('Stop'));
  const stopped = sent('ustabasi.cancel', (d) => d.id === 41);
  await reload('/p/quire/c/q1');
  const cold = !!doc.querySelector('[data-ticket="q1"]');
  offered.queued = [...doc.querySelectorAll('[data-queue] button')].map((b) => b.textContent);
  await click(btn('Run next'));
  const nexted = sent('ustabasi.priority', (d) => d.id === 46);
  const coldBack = backBtn()?.textContent;
  await reload('/p/quire/c/s1');
  offered.failed = [...doc.querySelectorAll('[data-queue] button')].map((b) => b.textContent);
  await click(btn('Restart'));
  await click(btn('Edit'));
  await type(doc.getElementById('q-goal'), 'Make the timer work on Safari 17');
  await act(async () => { doc.querySelector('form.dv-editor').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })); });
  await settle();
  await click(btn('Delete'));
  await click(byText('button', 'Delete it'));
  await settle();
  const queueOk = sent('ustabasi.restart', (d) => d.id === 45)
    && sent('ustabasi.edit', (d) => d.id === 45 && d.goal === 'Make the timer work on Safari 17')
    && sent('ustabasi.delete', (d) => d.id === 45);
  await click(backBtn());
  await settle();
  ok('run next, stop, restart, edit and delete are on the ticket; a ticket link opened cold draws it, and Back returns to where it was opened from',
    JSON.stringify(offered) === JSON.stringify({ running: ['Stop', 'Delete'], queued: ['Run next', 'Edit', 'Delete'], failed: ['Restart', 'Edit', 'Delete'] })
    && stopped && nexted && queueOk && cold && toWaiting && backLabel === 'Waiting on you'
    && coldBack === 'Quire · Board' && w.location.pathname === '/p/quire/board',
    JSON.stringify({ offered, stopped, nexted, queueOk, cold, toWaiting, backLabel, coldBack, path: w.location.pathname }));

  // 7 · what the queue sent: the bell on the line, the ticket a notice opens,
  // and the Report that ticket came back with (main, after the handover).
  {
    const inner = useFleet.getState().call;
    await act(async () => {
      useFleet.setState({ call: async (key, type, data) => {
        if (type === 'ustabasi.notifications') {
          asked.push({ key, type, data });
          return { available: true, last: 9, items: data.after >= 9 ? [] : [{ id: 9, ticket: 42, ts: now - 60,
            kind: 'done', headline: '', body: 'Live keys are in.', title: 'Stripe keys', status: 'done', project: 'Quire' }] };
        }
        if (type === 'ustabasi.report' && data.id === 42) {
          asked.push({ key, type, data });
          return { id: 42, title: 'Stripe keys', status: 'done', summary: 'Live keys are in and the webhook answers.',
            verdict: 'pass', verdict_summary: 'Both criteria hold.',
            files: [{ path: 'docs/rotation.md', name: 'rotation.md', size: 60, cut: false,
                      text: '# Rotation\n\n| Key | State |\n|---|---|\n| live | set |' }] };
        }
        return inner(key, type, data);
      } });
    });
    asked.length = 0;
    await reload('/');
    const bell = doc.querySelector('header [data-inbox]');
    const counted = bell?.getAttribute('aria-label') === 'Inbox, 1 new';
    await click(bell);
    const notice = byText('button div', 'Stripe keys', doc.querySelector('[role="dialog"][aria-label="Inbox"]'))?.closest('button');
    await click(notice);
    await settle();
    const report = [...doc.querySelectorAll('main section')].find((x) => x.firstChild?.textContent === 'Report');
    ok('the bell on the line counts what the queue sent, a notice opens its ticket, and the ticket page ends on its Report',
      sent('ustabasi.notifications', () => true) && counted && !!notice
      && w.location.pathname === '/p/quire/c/k2' && sent('ustabasi.report', (d) => d.id === 42)
      && (report?.textContent ?? '').includes('Live keys are in and the webhook answers.')
      && !!report?.querySelector('table')
      && doc.querySelector('header [data-inbox]')?.getAttribute('aria-label') === 'Inbox',
      JSON.stringify({ counted, notice: !!notice, path: w.location.pathname, report: report?.textContent?.slice(0, 120),
        asked: asked.map((a) => a.type) }));
    await act(async () => { useFleet.setState({ call: inner }); });
  }

  // 8 · a notification the queue put in a Hermes chat (#273): the notice opens
  // that chat — the daemon's message and Hermes's answer in it — not the
  // ticket; and the ticket it is about, waiting on the Waiting page, has
  // `Open chat`, which opens the same chat.
  {
    const { useLogs, logKey } = await load('src/lib/timeline.js');
    const inner = useFleet.getState().call;
    const HERMES = 'What you need to do: tell me whether to use the live key or the test key.';
    await act(async () => {
      useFleet.setState({ call: async (key, type, data) => {
        if (type === 'ustabasi.notifications') {
          asked.push({ key, type, data });
          return { available: true, last: 10, items: data.after >= 10 ? [] : [{ id: 10, ticket: 42, ts: now - 30,
            kind: 'blocked', headline: '', body: 'Live or test keys?', title: 'Stripe keys', status: 'blocked',
            project: 'Quire', chat: 'c1' }] };
        }
        return inner(key, type, data);
      } });
      seed(useLogs, { logs: { [logKey('studio', 'c1')]: {
        items: [
          { kind: 'user', id: 'n1', ts: now - 30, queued: false, attachments: [],
            text: '🔔 ustabasi #42 is asking something: Stripe keys\n\nLive or test keys?' },
          { kind: 'assistant', id: 'n2', ts: now - 20, segment: 0, text: HERMES, done: true },
        ],
        seq: 2, truncated: false, busy: false, pending: [], loading: false, error: null,
      } } });
    });
    asked.length = 0;
    await reload('/');
    await click(doc.querySelector('header [data-inbox]'));
    const notice = byText('button div', 'Stripe keys', doc.querySelector('[role="dialog"][aria-label="Inbox"]'))?.closest('button');
    if (notice) await click(notice);
    await settle();
    const fromNotice = { path: w.location.pathname, said: (doc.body.textContent ?? '').includes(HERMES),
      composer: !!doc.querySelector('textarea[name="composer"]'), place: place() };
    ok('a notification put in a chat opens that chat, with Hermes’s message in it, not the ticket',
      !!notice && fromNotice.path.endsWith('/c1') && fromNotice.said && fromNotice.composer
      && fromNotice.place === 'Chat' && !sent('ustabasi.report', () => true),
      JSON.stringify({ notice: !!notice, ...fromNotice }));

    await reload('/waiting');
    const ask = doc.querySelector('[data-wait="studio:k2"]')
      ?? [...doc.querySelectorAll('[data-wait]')].find((a) => (a.textContent ?? '').includes('Stripe keys'));
    const openChat = ask?.querySelector('[data-open-chat]');
    const others = [...doc.querySelectorAll('[data-open-chat]')].length;
    if (openChat) await click(openChat);
    await settle();
    const fromWaiting = { path: w.location.pathname, said: (doc.body.textContent ?? '').includes(HERMES),
      label: openChat?.textContent, others };
    ok('on Waiting, the ticket the queue notified about has Open chat, and it opens that same chat',
      !!openChat && fromWaiting.label === 'Open chat' && fromWaiting.path.endsWith('/c1') && fromWaiting.said
      && others === 1, JSON.stringify(fromWaiting));
    await act(async () => { useFleet.setState({ call: inner }); });
  }

  // 6 · nothing waiting
  const calm = boards(now).calm[0].snap;
  await act(async () => { seed(useDivanStore, { snaps: { studio: answered(calm, now) } }); });
  await reload('/waiting');
  const page = doc.querySelector('[data-waiting]');
  const one = page?.textContent;
  await reload('/');
  ok('with nothing waiting the page is one sentence and the Dashboard has no Needs you',
    one === 'Nothing is waiting on you.' && !page.querySelector('[data-group], p') && !doc.getElementById('needs-you')
    && home(), JSON.stringify({ one }));
  await act(async () => { useFleet.setState({ call: prior }); });
}

ok('no screen the panel opened let a rejection go unhandled',
  unhandled.length === 0, [...new Set(unhandled)].slice(0, 5).join('\n    '));
await finish();
