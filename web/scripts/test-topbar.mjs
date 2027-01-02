#!/usr/bin/env node
/** The top line's two boxes: the machines count and the Inbox bell.
 *
 *     cd web && npm test
 *
 *  The line mounted into jsdom on its own — the Shell with a merged view of
 *  two machines, one of them unreachable, and the bell with three notices —
 *  and driven by presses:
 *
 *   · the machines count opens a box of the machines and stays on the page;
 *     a press outside it and Escape close it;
 *   · a row's Switch focuses that machine the way the sidebar's computer card
 *     does, and the box's foot opens the Machines page;
 *   · an Inbox row reads as a headline (the ticket's title), the queue's own
 *     sentence under it, and a quieter body; new rows are marked, and are not
 *     the next time the list is opened.
 *
 *  Compiled with the panel's own TypeScript, the way `test-newchat.mjs` does.
 *
 *  Then the line laid out, in a browser when there is one on the machine
 *  (`CHROME=/path/to/chrome` picks it; with none this part says it is skipped):
 *  `topbar-harness.tsx` with everything the line can carry — the weekly quota
 *  and the board, office, meetings and work buttons — at 1440, 1280, 1100 and
 *  900px, on the Dashboard (the home column's width), on a page with the whole
 *  window, beside the chat list and behind a way back. The right-hand group
 *  starts at or after the end of the left one and ends on the screen; where
 *  that leaves no room for the buttons' words they go and the buttons still
 *  answer a press, and a wider window brings the words back.
 */
import { build, page as mountPage } from './mount-panel.mjs';
import { findChrome, launch } from './walk-browser.mjs';

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
function group(name) { console.log(`── ${name}`); }

const { load } = build('topbar', ['src/components/Shell.tsx', 'src/components/Inbox.tsx', 'src/vite-env.d.ts']);

// Node's own: the browser part below talks over Node's WebSocket, which will
// not fire jsdom's events.
const nodeEvent = globalThis.Event;
const { dom, w } = await mountPage(
  'http://127.0.0.1:5177/chats',
  '<!doctype html><html><head></head><body><div id="root"></div><p id="away">elsewhere</p></body></html>',
);
process.on('unhandledRejection', () => {});

const { Shell } = await load('src/components/Shell.js');
const { InboxBell } = await load('src/components/Inbox.js');
const { useFleet } = await load('src/lib/fleet.js');
const { useInbox } = await load('src/lib/inbox.js');

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act ?? (await import('react-dom/test-utils')).act;
const h = React.createElement;
const doc = w.document;

// ── the fixture ─────────────────────────────────────────────────────────────

const now = Date.now() / 1000;
const host = (key, machine, reachable, extra = {}) => ({
  key, name: key, machine, os: 'macOS', osVersion: '26.3', reachable, stale: !reachable, missing: false,
  old: false, error: null, at: now - (reachable ? 30 : 7200), age: reachable ? 30 : 7200,
  projects: 2, cards: 4, running: reachable ? 2 : 0, waiting: 0, quota: null, ...extra,
});
const fleet = {
  hosts: [host('studio', 'Studio', true), host('cinema', 'Cinema PC', false, { os: 'Windows', osVersion: '11' })],
  projects: [], cards: [], agents: [],
  totals: { needsYou: 0, stuck: 0, running: 2, unknown: 0, queued: 0, paused: 0,
            machines: 2, reachable: 1, complete: false, asOf: now },
  quota: {}, now,
};
const slot = (name) => ({ cfg: { name }, status: 'online', info: null, chats: [], groups: [] });
useFleet.setState({
  hosts: { studio: slot('studio'), cinema: slot('cinema') }, order: ['studio', 'cinema'],
  focus: 'studio', allHosts: true, ready: true,
});

const notices = [
  { id: 3, host: 'studio', ticket: 226, ts: now - 120, kind: 'done', project: 'divan',
    title: 'Web top bar: machines popover like Inbox',
    headline: 'Merged into main after the verifier approved it.',
    body: 'The machines count opens a box now. The Inbox rows read as a headline, the outcome under it and a quieter body.',
    status: 'done' },
  { id: 2, host: 'studio', ticket: 225, ts: now - 900, kind: 'blocked', project: 'tutor',
    title: '', headline: '#225 asks which account the beta should use', body: '', status: 'blocked' },
  { id: 1, host: 'studio', ticket: 224, ts: now - 4000, kind: 'failed', project: 'macroly',
    title: 'Sync meals across devices', headline: 'Tests failed twice.', body: 'npm test exited 1.', status: 'failed' },
];
// The first one has not been seen; the other two have.
useInbox.setState({ items: notices, seen: { studio: 2 } });

const views = [];
const opened = [];
function Harness() {
  const [view, setView] = React.useState('chats');
  return h(Shell, {
    view, fleet, onView: (v) => { views.push(v); setView(v); },
    inbox: h(InboxBell, { onOpen: (n) => opened.push(n) }),
  }, h('main', { 'data-view': view }, view));
}

const root = createRoot(doc.getElementById('root'));
await act(async () => { root.render(h(Harness)); });

const click = async (el) => {
  await act(async () => {
    el.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true }));
    el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  });
};
const key = async (k) => {
  await act(async () => { w.dispatchEvent(new w.KeyboardEvent('keydown', { key: k, bubbles: true })); });
};
const count = () => doc.querySelector('header button[data-sys="machines"]');
const box = () => doc.querySelector('header [role="dialog"][aria-label="Machines"]');
const shown = () => doc.querySelector('main')?.dataset.view;

// ── the machines box ────────────────────────────────────────────────────────

group('the machines count opens a box, the way the bell does');
{
  ok('the count reads N/M machines', /1\/2\s*machines/.test(count()?.textContent ?? ''), count()?.textContent);
  ok('…and nothing is open before it is pressed', !box());
  const path = w.location.href;
  await click(count());
  const b = box();
  ok('pressing it opens a dialog', !!b && count().getAttribute('aria-expanded') === 'true');
  const rows = [...(b?.querySelectorAll('[data-machine]') ?? [])];
  ok('…with a row for every machine, named', rows.map((r) => r.dataset.machine).join() === 'studio,cinema'
    && rows[0].textContent.includes('Studio') && rows[1].textContent.includes('Cinema PC'),
    rows.map((r) => r.textContent).join(' | '));
  ok('…each saying whether it answers, with a dot to match',
    rows[0].querySelector('[data-state]')?.textContent === 'online' && !!rows[0].querySelector('.dv-dot--run')
      && rows[1].querySelector('[data-state]')?.textContent === 'unreachable' && !!rows[1].querySelector('.dv-dot--stuck'));
  ok('…what it runs and when it was last seen',
    rows[0].textContent.includes('macOS 26.3') && rows[0].textContent.includes('2 running')
      && rows[0].textContent.includes('seen just now')
      && rows[1].textContent.includes('Windows 11') && rows[1].textContent.includes('seen 2h ago'),
    rows.map((r) => r.textContent).join(' | '));
  ok('…and the page under it has not changed, nor the address',
    views.length === 0 && shown() === 'chats' && w.location.href === path, `${views} · ${w.location.href}`);

  await click(doc.getElementById('away'));
  ok('a press outside closes it', !box());

  await click(count());
  ok('it opens again', !!box());
  await click(box().querySelector('[data-machine="studio"]'));
  ok('…a press inside it leaves it open', !!box());
  await key('Escape');
  ok('…and Escape closes it', !box() && views.length === 0);
}

group('a row switches to its machine; the foot opens the Machines page');
{
  await click(count());
  ok('the merged list is showing, so every row offers the switch',
    !!box().querySelector('button[data-switch="studio"]') && !!box().querySelector('button[data-switch="cinema"]'));
  await click(box().querySelector('button[data-switch="cinema"]'));
  const f = useFleet.getState();
  ok('Switch focuses that machine, as the sidebar card does (focus set, the merged list off)',
    f.focus === 'cinema' && f.allHosts === false, `${f.focus} · ${f.allHosts}`);
  ok('…closes the box and stays on the page', !box() && views.length === 0 && shown() === 'chats');

  await click(count());
  ok('the focused machine is marked current, with no switch on it',
    !box().querySelector('button[data-switch="cinema"]')
      && box().querySelector('[data-machine="cinema"]').textContent.includes('Current')
      && !!box().querySelector('button[data-switch="studio"]'));
  const all = box().querySelector('button[data-all-machines]');
  ok('the foot says All machines', all?.textContent === 'All machines');
  await click(all);
  ok('…and opens the Machines page', views.join() === 'machines' && shown() === 'machines' && !box(), views.join());
  ok('…where the count is the page you are on', count().getAttribute('aria-current') === 'page');
}

group('the Settings button is as it was');
{
  const gear = [...doc.querySelectorAll('header button')].find((b) => b.getAttribute('aria-label') === 'Settings');
  await click(gear);
  ok('Settings still opens Settings', views.at(-1) === 'settings' && shown() === 'settings');
}

// ── the Inbox ───────────────────────────────────────────────────────────────

const bell = () => doc.querySelector('header button[data-inbox]');
const inbox = () => doc.querySelector('header [role="dialog"][aria-label="Inbox"]');
const px = (el) => parseFloat(el?.style.fontSize ?? '0');

group('an Inbox row reads as a headline, what came of it, and the rest');
{
  ok('the bell counts one new', bell().getAttribute('aria-label') === 'Inbox, 1 new', bell().getAttribute('aria-label'));
  await click(bell());
  const rows = [...inbox().querySelectorAll('button[data-notice]')];
  ok('three rows', rows.length === 3);
  const [first, second, third] = rows;
  const part = (r, p) => r.querySelector(`[data-part="${p}"]`);
  const title = part(first, 'title');
  const said = part(first, 'headline');
  const body = part(first, 'body');
  ok('title, headline and body are three elements',
    !!title && !!said && !!body && title !== said && said !== body
      && title.textContent === notices[0].title && said.textContent === notices[0].headline
      && body.textContent === notices[0].body);
  ok('the title is the headline: 15px or more, semibold or heavier, in ink',
    px(title) >= 15 && Number(title.style.fontWeight) >= 600 && title.style.color === 'var(--dv-ink)',
    `${title.style.fontSize} ${title.style.fontWeight} ${title.style.color}`);
  ok('the body is smaller and quieter: ink2/ink3, more line height, up to three lines',
    px(body) < px(title) && /var\(--dv-ink[23]\)/.test(body.style.color)
      && Number(body.style.lineHeight) >= 1.5 && body.style.webkitLineClamp === '3',
    `${body.style.fontSize} ${body.style.color} ${body.style.lineHeight} ${body.style.webkitLineClamp}`);
  ok('the outcome sentence sits between them in size',
    px(said) < px(title) && px(said) >= px(body) && /var\(--dv-ink[23]\)/.test(said.style.color));
  const kind = part(first, 'kind');
  ok('the kind is a small coloured tag', !!kind && px(kind) <= 12 && kind.textContent.includes('done')
    && kind.style.color === 'var(--dv-run)' && !!kind.style.background, `${kind?.style.color} · ${kind?.style.background}`);
  ok('project and time are quiet meta', /divan · 2m ago/.test(part(first, 'meta')?.textContent ?? '')
    && part(first, 'meta').style.color === 'var(--dv-ink3)', part(first, 'meta')?.textContent);
  ok('a notice with only a headline shows it once, as the title',
    part(second, 'title')?.textContent === notices[1].headline && !part(second, 'headline'));
  ok('rows after the first are separated by a line',
    second.style.borderTop.includes('var(--dv-line)') && third.style.borderTop.includes('var(--dv-line)'),
    second.style.borderTop);

  ok('the unseen notice is marked, and only it',
    first.hasAttribute('data-unread') && !!first.querySelector('[data-unread-dot]')
      && !second.hasAttribute('data-unread') && !third.hasAttribute('data-unread')
      && first.style.background === 'var(--dv-amberBg)' && second.style.background === 'transparent',
    `${first.style.background} / ${second.style.background}`);
  ok('opening the list clears the bell\'s count', bell().getAttribute('aria-label') === 'Inbox');

  await key('Escape');
  ok('Escape closes it', !inbox());
  await click(bell());
  const again = [...inbox().querySelectorAll('button[data-notice]')];
  ok('opened again, nothing is marked new any more',
    again.length === 3 && again.every((r) => !r.hasAttribute('data-unread') && !r.querySelector('[data-unread-dot]')));
  await click(again[0]);
  ok('a press on a row opens its ticket and closes the list', opened.length === 1 && opened[0].ticket === 226 && !inbox());
}

await act(async () => { root.unmount(); });

// ── the line laid out ───────────────────────────────────────────────────────

if (findChrome()) await laidOut();
else console.log('── the line laid out: skipped, no browser found (set CHROME to one)');

async function laidOut() {
  globalThis.Event = nodeEvent;
  const b = await launch('topbar-ui', { harness: 'scripts/topbar-harness.tsx', bare: true });
  const { page, evaluate } = b;
  const url = `${b.origin}/`;
  try {
    const frames = 'for (let i = 0; i < 3; i++) await new Promise((r) => requestAnimationFrame(r));';
    const size = async (width) => {
      await page('Emulation.setDeviceMetricsOverride', { width, height: 800, deviceScaleFactor: 1, mobile: false });
      await evaluate(frames);
    };
    // Where the line's two ends are, and whether its words are drawn.
    const measure = () => evaluate(`
      const line = document.querySelector('.dv-topline');
      const sys = line.querySelector(':scope > .sys');
      const lead = line.firstElementChild;
      const buttons = [...sys.querySelectorAll('button')].filter((b) => b.getBoundingClientRect().width > 0);
      const words = [...sys.querySelectorAll('.sys-word')];
      return {
        lead: lead.matches('a.dv-word') ? 'word' : lead.matches('.dv-back') ? 'back' : 'lead',
        leadRight: lead.getBoundingClientRect().right,
        first: sys.firstElementChild.getBoundingClientRect().left,
        right: Math.max(...buttons.map((b) => b.getBoundingClientRect().right)),
        width: innerWidth,
        labels: buttons.map((b) => b.getAttribute('aria-label') || b.dataset.sys || '').join(','),
        quota: !!sys.querySelector('[data-sys="quota"]'),
        shown: words.filter((w) => getComputedStyle(w).display !== 'none' && w.getBoundingClientRect().width > 0).length,
        words: words.length,
      };
    `);
    const load = async (query, width) => {
      await size(width);
      await page('Page.navigate', { url: `${url}?full=1&${query}` });
      const up = await evaluate(`
        for (let i = 0; i < 100; i++) {
          if (document.querySelector('.dv-topline .sys [data-sys="quota"]') && document.querySelector('.dv-topline [data-inbox]')) {
            await document.fonts.ready;
            ${frames}
            return true;
          }
          await new Promise((r) => setTimeout(r, 50));
        }
        return false;
      `);
      if (!up) throw new Error(`the line never came up at ${query}`);
    };

    group('the right-hand group never draws over the left end, and stays on the screen');
    const pages = [['view=overview', 'the Dashboard'], ['view=chats', 'a whole-window page'],
      ['view=chats&lead=1', 'beside the chat list'], ['view=back', 'behind a way back']];
    for (const [query, name] of pages) {
      for (const width of [1440, 1280, 1100, 900]) {
        await load(query, width);
        const m = await measure();
        const all = ['Board', 'Office', 'Meetings', 'Work', 'Chats', 'Panes', 'Settings', 'Inbox'].every((l) => m.labels.includes(l))
          && m.labels.includes('machines') && m.quota;
        ok(`${name} at ${width}px: everything is on the line, the group starts after the ${m.lead} and ends on the screen`,
          all && m.first >= m.leadRight && m.right <= m.width,
          `first child at ${m.first}, ${m.lead} ends at ${m.leadRight}; last button ends at ${m.right} of ${m.width}; ${m.labels}`);
      }
    }

    group('a group wider than its room even without its words runs off the free end, not over the left one');
    {
      // The narrowest window that is not a phone, with the chat list beside the line.
      await load('view=chats&lead=1', 721);
      const m = await measure();
      ok('at 721px beside the chat list the icons alone overflow, and the group still starts after the lead',
        m.shown === 0 && m.right > m.width && m.first >= m.leadRight,
        `first child at ${m.first}, lead ends at ${m.leadRight}; last button ends at ${m.right} of ${m.width}; ${m.shown} words shown`);
    }

    group('with no room for the words, the buttons keep their icons and still answer; room brings the words back');
    {
      await load('view=chats', 900);
      const narrow = await measure();
      ok('at 900px the words are dropped', narrow.words > 0 && narrow.shown === 0, `${narrow.shown} of ${narrow.words} shown`);
      const at = await evaluate(`
        const b = [...document.querySelectorAll('.dv-topline .sys button')].find((x) => x.getAttribute('aria-label') === 'Settings');
        const r = b.getBoundingClientRect();
        const x = r.left + r.width / 2, y = r.top + r.height / 2;
        return { x, y, hit: b.contains(document.elementFromPoint(x, y)) };
      `);
      ok('…the Settings icon is drawn where a press lands on it', at.hit, JSON.stringify(at));
      for (const type of ['mousePressed', 'mouseReleased']) {
        await page('Input.dispatchMouseEvent', { type, x: at.x, y: at.y, button: 'left', clickCount: 1 });
      }
      await evaluate(frames);
      const views = await evaluate('return window.__views.slice();');
      ok('…and pressing it calls onView(\'settings\')', views.at(-1) === 'settings', JSON.stringify(views));
      await size(1600);
      const wide = await measure();
      ok('widened to 1600px, the same line draws every word again', wide.words > 0 && wide.shown === wide.words,
        `${wide.shown} of ${wide.words} shown`);
      await size(900);
      const again = await measure();
      ok('…and narrowed to 900px, drops them again', again.shown === 0 && again.right <= again.width,
        `${again.shown} of ${again.words} shown; ends at ${again.right} of ${again.width}`);
    }
  } finally {
    await b.close();
  }
}

console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
