#!/usr/bin/env node
/** The project page, its board, its stage card and its Composer, mounted in jsdom.
 *
 *     cd web && node scripts/test-drive-project.mjs
 */
import { mountWorld } from './panel-world.mjs';

const {
  w, doc, act,
  HOME_PLACE, useDivanStore, answered, useDock,
  useThresholds, DEFAULT_THRESHOLDS,
  boards,
  seed, asked, unhandled, state,
  remount,
  text, tile, head, link, click, goHome, type,
  ok, group, finish,
} = await mountWorld('drive-project');

group('the project page, its board and its Composer (HANDOVER §4.2, §4.3)');
{
  const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => {}); };
  const now = Math.floor(Date.now() / 1000);
  const base = boards(now).busy[0].snap;
  const c = (id, over) => ({ ...base.cards[0], id, ustabasi_id: null, agent_status: null,
    agent_status_at: null, agent_detail: '', summary: '', ...over });
  const snap = { ...base, cards: [...base.cards,
    c('q1', { column: 'queued', position: 0, title: 'Bulk invite' }),
    c('q2', { column: 'queued', position: 1, title: 'Zapier hook' }),
    c('q3', { column: 'queued', position: 2, title: 'Audit log' }),
    c('r1', { column: 'review', title: 'Payment flow', agent_status: 'running', agent_status_at: now - 480 }),
    c('i3', { column: 'in_progress', position: 2, title: 'Lesson search', agent_status: 'running', agent_status_at: now - 360 }),
    c('i4', { column: 'in_progress', position: 3, title: 'Certificate PDF', agent_status: 'running', agent_status_at: now - 2460 }),
    c('i5', { column: 'in_progress', position: 4, title: 'Exam timer', agent_status: 'blocked', agent_status_at: now - 4300,
              agent_detail: 'Test fails on Safari 17.' }),
    ...[1, 2, 3, 4, 5].map((n) => c(`d${n}`, { column: 'done', title: `Shipped ${n}`, moved_at: now - n * 86400 })),
  ] };
  await act(async () => {
    seed(useDivanStore, { snaps: { studio: answered(snap, now) } });
    useThresholds.setState({ thresholds: DEFAULT_THRESHOLDS });
    useDock.setState({ minimised: ['studio:k2', 'studio:h1', 'studio:i5'], closed: {}, raised: [] });
  });
  await goHome();
  await click(tile('quire'));
  const onBoardPage = () => /No board yet|The board is in Plane/.test(doc.body.textContent ?? '') && !doc.querySelector('section.dv-col');
  const onProductPage = () => !!doc.querySelector('[data-counts]');
  const reload = async (path) => {
    await remount(path);
    await settle();
  };
  const goBack = async () => {
    await act(async () => {
      const landed = new Promise((r) => { const d = () => { w.removeEventListener('popstate', d); r(null); }; w.addEventListener('popstate', d); setTimeout(d, 500); });
      w.history.back();
      await landed;
      await new Promise((r) => setTimeout(r, 0));
    });
  };

  // 2 · the head, and the board from it
  const meta = doc.querySelector('.dv-phead [data-meta]')?.textContent ?? '';
  const headOk = !!doc.querySelector('.dv-phead .dv-mono') && head() === 'Quire'
    && doc.querySelector('.dv-phead [data-description]')?.textContent === 'client portals for studios'
    && meta.startsWith('live since');
  await click(link('Open board'));
  const onBoard = w.location.pathname === '/p/quire/board' && onBoardPage();
  await goBack();
  const backed = w.location.pathname === '/p/quire' && onProductPage();
  const reloads = [];
  for (const [path, there] of [['/p/quire/board', onBoardPage], ['/p/quire', onProductPage]]) {
    await reload(path);
    reloads.push(there() && w.location.pathname === path && !!doc.querySelector('[data-project-page] .dv-chatlist'));
  }
  await reload('/p/quire/new');
  const noForm = w.location.pathname === '/p/quire' && onProductPage();
  ok('the address the New ticket form had is the product’s page', noForm, w.location.pathname);
  ok('the head is monogram, name, one sentence and a meta line with the stage as a word; the board is a page of its own that survives reload and Back, the chats beside both',
    headOk && onBoard && backed && reloads.every(Boolean),
    JSON.stringify({ headOk, meta, onBoard, backed, reloads }));

  // 3 · the board summary
  const counted = Object.fromEntries([...doc.querySelectorAll('[data-count]')]
    .map((a) => [a.dataset.count, Number(a.querySelector('.n')?.textContent)]));
  const rows = [...doc.querySelectorAll('[data-in-progress] [data-row]')]
    .map((r) => [r.querySelector('.dv-status')?.textContent, r.querySelector('.t')?.textContent]);
  ok('the board summary counts the cards, and In progress now lists five In Progress cards with their status words',
    JSON.stringify(counted) === JSON.stringify({ ice_box: 1, queued: 3, in_progress: 6, done: 5 })
    && rows.length === 5 && ['stuck', 'asking', 'testing', 'running'].every((w2) => rows.some((r) => r[0] === w2)),
    JSON.stringify({ counted, rows }));

  // 4 · branches are gone (ustabasi #147). Quire's snapshot carries branches,
  // and the page draws none of them and offers no way to one; its repositories
  // are on the page itself.
  await act(async () => { seed(useDivanStore, { snaps: { studio: answered(snap, now) } }); });
  await reload('/p/quire');
  const branchy = () => [...doc.querySelectorAll('a[href*="/branches"], a[href*="/b/"], [data-branch], [title^="Everything on"]')].length
    + (text().includes('Branches') ? 1 : 0) + (link('Repositories') ? 1 : 0);
  const repos = () => [...doc.querySelectorAll('aside [data-repos] [data-repo]')].map((e) => e.getAttribute('data-repo'));
  const projectPage = () => !!doc.querySelector('[data-project-head]')
    && (doc.querySelector('[data-project-head]')?.textContent ?? '') === 'Quire'
    && !!doc.querySelector('#p-board') && !!link('Open board') && !!doc.querySelector('aside')
    && (doc.querySelector('aside')?.textContent ?? '').includes('Still open');
  ok('a product with branches draws no Branches section, branch link or branch picker',
    (snap.projects.find((p) => p.slug === 'quire')?.branches ?? []).length > 0 && branchy() === 0,
    `${branchy()} branch things`);
  ok('…and its board, chats, status, Still open and repositories are all on the page',
    projectPage() && !!doc.querySelector('[data-meta]') && !!doc.querySelector('[data-project-page]')
    && repos().length > 0 && repos().every((r) => snap.projects.find((p) => p.slug === 'quire').repos.includes(r)),
    JSON.stringify(repos()));

  // An address kept to the branches tab or a branch's page is the product's
  // own page, written back at the product's own path.
  for (const old of ['/p/quire/branches', '/p/quire/b/Engineering', '/p/quire/b/App%20Review',
                     '/?project=quire&tab=branches', '/?project=quire&branch=Engineering']) {
    await reload(old);
    ok(`a cold old branch address (${old}) opens the product page`,
      w.location.pathname === '/p/quire' && w.location.search === '' && projectPage() && branchy() === 0,
      `${w.location.pathname}${w.location.search}`);
  }
  // …and a history entry written while the branch pages existed, gone back
  // to, is the product's page as well.
  await act(async () => {
    w.history.pushState({ ...HOME_PLACE, project: 'quire', tab: 'branches', branch: 'Engineering' }, '', '/p/quire/branches');
    w.dispatchEvent(new w.PopStateEvent('popstate', {
      state: { ...HOME_PLACE, project: 'quire', tab: 'branches', branch: 'Engineering' } }));
  });
  await settle();
  ok('…and so does going Back to a history entry that named a branch',
    projectPage() && branchy() === 0, text().slice(0, 200));
  await reload('/p/quire');
  // Back and reload on the pages that are left.
  await click(link('Open board'));
  const boardPath = w.location.pathname;
  await goBack();
  ok('Back from the board returns to the product page',
    boardPath === "/p/quire/board" && w.location.pathname === "/p/quire" && projectPage(),
    `${boardPath} → ${w.location.pathname}`);
  await reload(w.location.pathname);
  ok('…and a reload of it is the product page again', w.location.pathname === '/p/quire' && projectPage());
  // From the product to a task: a card in In progress now is that card's
  // page, and Back is the product again. (The board is Plane, and its cards
  // are Plane's.)
  const first = doc.querySelector('[data-in-progress] [data-row]');
  const firstId = first?.getAttribute('data-row');
  const firstTitle = (first?.querySelector('.t')?.textContent ?? '').trim();
  await click(first);
  await settle();
  const cardPath = w.location.pathname;
  const cardShown = text().includes(firstTitle) && !!doc.querySelector('[data-side]');
  await goBack();
  ok('a card pressed under In progress now opens that card, and Back is the product',
    !!firstId && cardPath === `/p/quire/c/${firstId}` && cardShown && w.location.pathname === '/p/quire',
    `${firstId} · ${cardPath} · ${cardShown} · ${w.location.pathname}`);
  await reload('/p/quire');

  // 8 · what the old page could do: Still open's thread, from the side column
  const post = [...doc.querySelectorAll('aside [role="button"]')]
    .find((e) => (e.textContent ?? '').includes('Payment provider keys')) ?? null;
  if (post) await click(post);
  const say = [...doc.querySelectorAll('aside input')]
    .find((i) => (i.getAttribute('placeholder') ?? '').startsWith('Say something')) ?? null;
  if (say) await type(say, 'Bedirhan has the account');
  asked.length = 0;
  if (say) await act(async () => { say.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
  ok('Still open sits in the side column and its thread still takes a comment',
    !!post && asked.some((a) => a.type === 'divan.project.open' && a.data.comment === 'Bedirhan has the account'),
    JSON.stringify(asked.map((a) => [a.type, a.data?.comment])));


  // 7 · the Composer at the foot is locked
  const locked = doc.querySelector('.dv-composer [data-picker="Project"][data-locked]');
  const removable = doc.querySelectorAll('.dv-composer [data-picker="Project"] button').length;
  await type(doc.querySelector('#composer-in'), '@hush Write the changelog ');
  asked.length = 0;
  await click(doc.querySelector('.dv-composer button[aria-label="Send"]'));
  await settle();
  const sent = asked.find((a) => a.type === 'chat.create');
  ok('the Composer at the foot of a project carries that project, and its chip cannot be removed',
    (locked?.textContent ?? '').includes('Quire') && removable === 0
    && sent?.data.cwd === '/w/quire',
    `${removable} · ${JSON.stringify(sent?.data)}`);

  // The stage card (ustabasi #180): the product's own stage, off the snapshot.
  group('the stage card on a product’s page');
  const stageCard = () => doc.querySelector('[data-stage-card]');
  const rail = () => ({
    of: head(), stage: stageCard()?.dataset.stage ?? null,
    now: stageCard()?.querySelector('[data-stage-now] b')?.textContent ?? null,
    steps: [...(stageCard()?.querySelectorAll('[data-step]') ?? [])].map((li) => `${li.dataset.step}:${li.dataset.state}`).join(' '),
    percent: /%/.test(stageCard()?.textContent ?? ''),
  });
  const working = () => [...doc.querySelectorAll('[data-in-progress] [data-row]')]
    .map((r) => `${r.querySelector('.dv-status')?.textContent}·${r.querySelector('.t')?.textContent}`).join(' | ');
  const answer = async (next) => {
    state.snapshotAnswer = next;
    asked.length = 0;
    await act(async () => { await useDivanStore.getState().load('studio'); });
    await settle();
    return asked.some((a) => a.type === 'divan.snapshot');
  };
  const staged = (stage, cards = snap.cards) => ({ ...snap, cards,
    projects: snap.projects.map((p) => (p.slug === 'quire' ? { ...p, stage } : p)) });

  await act(async () => { seed(useDivanStore, { snaps: { studio: answered(snap, now) } }); });
  await reload('/p/quire');
  const live = rail();
  const facts = [...stageCard().querySelectorAll('[data-fact]')].map((f) => f.dataset.fact).join(' ');
  ok('the product page carries the stage card: Quire is on Live, the steps behind it filled and Growth ahead, with its dates and no percentage',
    live.of === 'Quire' && live.stage === 'live' && live.now === 'Live' && !live.percent
    && live.steps === 'idea:on build:on beta:on live:now growth:ahead' && facts === 'started live next',
    JSON.stringify({ live, facts }));

  await reload('/p/hush');
  const unset = rail();
  ok('a product nobody gave a stage says so, and draws no steps',
    unset.of === 'Hush' && unset.stage === 'unset' && unset.now === 'No stage set' && unset.steps === '' && !unset.percent,
    JSON.stringify(unset));

  await reload('/p/quire');
  const rowsBefore = working();
  const polled = await answer(staged('beta'));
  const beta = rail();
  ok('the stage changed on the daemon arrives with the next snapshot: the card moves to Beta, and the tickets in progress are what they were',
    polled && beta.of === 'Quire' && beta.stage === 'beta' && beta.now === 'Beta'
    && beta.steps === 'idea:on build:on beta:now live:ahead growth:ahead'
    && (stageCard().textContent ?? '').includes('In beta') && rowsBefore !== '' && working() === rowsBefore,
    JSON.stringify({ polled, beta, rowsBefore, rowsAfter: working() }));

  await answer(staged('build'));
  const build = rail();
  await answer(staged('build', snap.cards.map((k) => (k.column === 'in_progress'
    ? { ...k, column: 'done', agent_status: null, moved_at: now } : k))));
  ok('Build reads as in development, and every ticket finishing moves the board but not the stage',
    build.stage === 'build' && build.steps === 'idea:on build:now beta:ahead live:ahead growth:ahead'
    && (stageCard().textContent ?? '').includes('In development')
    && working() !== rowsBefore && JSON.stringify(rail()) === JSON.stringify(build),
    JSON.stringify({ build, after: rail(), rows: working() }));

  await answer(staged('beta'));
  await reload('/p/quire');
  const reloaded = rail();
  await click(link('Open board'));
  await goBack();
  ok('the card is the same after a reload and after going to the board and back',
    reloaded.stage === 'beta' && JSON.stringify(rail()) === JSON.stringify(reloaded), JSON.stringify({ reloaded, back: rail() }));

  await answer(staged('paused'));
  const odd = rail();
  ok('a stage word the rail does not have is named as it is, with no steps drawn',
    odd.stage === 'unknown' && odd.now === '“paused”' && odd.steps === '' && !odd.percent, JSON.stringify(odd));

  state.snapshotAnswer = null;
  await act(async () => { seed(useDivanStore, { snaps: { studio: answered(snap, now) } }); });
  await reload('/p/quire');
}

ok('no screen the panel opened let a rejection go unhandled',
  unhandled.length === 0, [...new Set(unhandled)].slice(0, 5).join('\n    '));
await finish();
