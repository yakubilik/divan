#!/usr/bin/env node
/** A refresh of the panel draws it once: nothing on the four places a person
 *  opens most moves after it is first drawn, while the computers' answers
 *  come in one by one.
 *
 *     CHROME=/path/to/chrome node scripts/test-load-steady-ui.mjs
 *
 *  Each place — Chats with a chat open, New chat, the Dashboard and Panes — is
 *  loaded twice in a real browser over `load-harness.tsx`: the shipped
 *  `main.tsx` over two paired computers, one answering request by request at
 *  the pace `load-daemon.ts` sets and one switched off. First cold, with
 *  nothing of either kept in the browser but the pairing; then refreshed, with
 *  whatever that first visit left in storage (the open questions, the focused
 *  computer, the place). What moved is read two ways from the first frame on:
 *
 *    - the browser's own `layout-shift` entries, summed over the whole load:
 *      the cumulative layout shift, which must stay under 0.02;
 *    - the place of every button on the top line and every control of the
 *      composer — the box's own buttons, its pickers and the chat's settings
 *      under it, and in a pane or a question's window the window's buttons
 *      too — in every frame, which must be where it was first drawn.
 *
 *  `--report` prints every shift and what moved in it, and fails on nothing. */
import { checker, launch } from './walk-browser.mjs';

const REPORT = process.argv.includes('--report');
const CLS_MAX = 0.02;
/** Long enough for the switched-off computer's requests to give up (6 s, the
 *  socket's own wait in `lib/ws.ts`): what it then says is part of the load. */
const LOAD_MS = 7500;

const PLACES = [
  ['Chats with a chat open', '/chats/c1', `!!document.querySelector('textarea[name="composer"]')
    && !!document.querySelector('[data-chat-controls]') && document.body.innerText.includes('Step 6')`],
  ['New chat', '/chats/new', `!!document.querySelector('[data-first-word] textarea[name="composer"]')
    && !!document.querySelector('[data-draft-head]')`],
  ['Dashboard', '/', `!!document.querySelector('h1.dv-greet') && !!document.querySelector('[data-project-card]')
    && !!document.querySelector('section.dv-composer')`],
  ['Panes', '/panes', `document.querySelectorAll('[data-panes-screen] textarea[name="composer"]').length === 2`],
];

/** Runs in every page before its own scripts: the shifts, and the controls'
 *  places frame by frame. */
const PROBE = `(() => {
  if (location.pathname === '/__blank.html') return;
  const t0 = performance.now();
  const name = (n) => {
    if (!n || n.nodeType !== 1) return n ? '#text' : '?';
    const data = [...n.attributes].filter((a) => a.name.startsWith('data-')).map((a) => '[' + a.name + ']').join('');
    const cls = typeof n.className === 'string' && n.className ? '.' + n.className.trim().split(/\\s+/).slice(0, 2).join('.') : '';
    const label = n.getAttribute('aria-label') || (n.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 30);
    return n.tagName.toLowerCase() + cls + data + (label ? ' "' + label + '"' : '');
  };
  const box = (r) => r && [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)].join(',');
  const load = window.__load = { shifts: [], moved: [], watched: {}, header: null };
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) {
      if (e.hadRecentInput) continue;
      load.shifts.push({ value: e.value, t: Math.round(e.startTime),
        sources: (e.sources || []).map((s) => ({ node: name(s.node), from: box(s.previousRect), to: box(s.currentRect) })) });
    }
  }).observe({ type: 'layout-shift', buffered: true });
  const GROUPS = {
    header: 'header .dv-topline button, header .dv-topline a',
    composer: '[data-chat-controls] > *, .dv-composer button, .dv-composer textarea, .dv-composer-foot .dv-picker, '
      + '.dv-composer-foot button, [data-draft-head] button, [data-composer-hints], '
      // A pane's own box and window buttons, and a question's window.
      + '[data-panel] textarea[name="composer"], [data-panel] button',
  };
  const byEl = new WeakMap();
  const byKey = new Map();
  const reported = new Set();
  const far = (a, b) => Math.abs(a.x - b.x) > 0.5 || Math.abs(a.y - b.y) > 0.5;
  // A control is known by its element, and by its name within the window it
  // is in — the name is what catches one that was put away and drawn again
  // somewhere else. The window keeps a question's microphone and the chat's
  // apart, which have the same name.
  const scope = (el) => (el.closest('[data-asking-window]') ? 'question window / '
    : el.closest('[data-panel]') ? 'pane / ' : '');
  const tick = () => {
    const t = Math.round(performance.now() - t0);
    if (load.header == null && document.querySelector('header .dv-topline')) load.header = t;
    for (const [group, css] of Object.entries(GROUPS)) {
      const count = new Map();
      for (const el of document.querySelectorAll(css)) {
        const r = el.getBoundingClientRect();
        if (!r.width && !r.height) continue;
        const label = (el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent || el.tagName).trim().slice(0, 40);
        const named = scope(el) + label;
        const n = (count.get(named) ?? 0) + 1;
        count.set(named, n);
        const key = group + ': ' + named + (n > 1 ? ' #' + n : '');
        for (const [first, id] of [[byEl.get(el), 'el'], [byKey.get(key), 'key']]) {
          if (!first || !far(first.r, r)) continue;
          const tag = key + ' (' + id + ')';
          if (reported.has(tag)) continue;
          reported.add(tag);
          load.moved.push({ key, by: id, at: t, since: first.t, from: box(first.r), to: box(r) });
        }
        if (!byEl.has(el)) byEl.set(el, { r, t });
        if (!byKey.has(key)) byKey.set(key, { r, t });
      }
      const drawn = [...count.values()].reduce((a, b) => a + b, 0);
      load.watched[group] = Math.max(load.watched[group] ?? 0, drawn);
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})();`;

/** The web-vitals figure beside the plain sum: the worst burst of shifts less
 *  than a second apart and within five seconds. */
function worstWindow(shifts) {
  let worst = 0, cur = 0, start = -1, last = -1;
  for (const s of shifts) {
    if (start < 0 || s.t - last > 1000 || s.t - start > 5000) { cur = 0; start = s.t; }
    cur += s.value; last = s.t;
    worst = Math.max(worst, cur);
  }
  return worst;
}

const { ok, done } = checker();
const b = await launch('load-steady', { harness: 'scripts/load-harness.tsx', boot: true });
const results = [];

/** One load of a place, measured to the end: navigated to, or reloaded. */
async function measure(place, path, drawn, how) {
  b.drain();
  if (how === 'cold') await b.page('Page.navigate', { url: b.origin + path });
  else await b.page('Page.reload', {});
  await b.evaluate(`
    for (let i = 0; i < 200 && !(window.__load && document.readyState === 'complete'); i++)
      await new Promise((r) => setTimeout(r, 25));
    await new Promise((r) => setTimeout(r, ${LOAD_MS}));
    await document.fonts.ready;
    await new Promise((r) => setTimeout(r, 300));`);
  const got = await b.evaluate(`const l = window.__load;
    return { shifts: l.shifts, moved: l.moved, header: l.header, watched: l.watched, drawn: ${drawn},
             fonts: [...document.fonts].filter((f) => f.status === 'loaded').map((f) => f.family + ' ' + f.weight) };`);
  const cls = got.shifts.reduce((s, e) => s + e.value, 0);
  results.push({ place: `${place}, ${how}`, path, cls, worst: worstWindow(got.shifts), ...got, problems: b.drain() });
}

try {
  await b.size(1440, false);
  await b.page('Page.addScriptToEvaluateOnNewDocument', { source: PROBE });
  for (const [place, path, drawn] of PLACES) {
    await b.page('Page.navigate', { url: `${b.origin}/__blank.html` });
    await b.evaluate(`localStorage.clear(); sessionStorage.clear(); localStorage.setItem('rac.theme', 'dark');`);
    await measure(place, path, drawn, 'cold');
    await measure(place, path, drawn, 'refreshed');
  }

  console.log('── cumulative layout shift while the panel loads, 1440 × 900');
  for (const r of results) {
    console.log(`  ${r.place.padEnd(33)} CLS ${r.cls.toFixed(4)}  (worst window ${r.worst.toFixed(4)}, ${r.shifts.length} shifts, `
      + `${r.moved.length} controls moved; top line drawn at ${r.header ?? '—'} ms)`);
  }
  if (REPORT) {
    for (const r of results) {
      console.log(`\n── ${r.place} (${r.path}) — fonts loaded: ${[...new Set(r.fonts)].join(', ') || 'none'}`);
      for (const s of r.shifts) {
        console.log(`  ${String(s.t).padStart(5)} ms  ${s.value.toFixed(4)}`);
        for (const src of s.sources) console.log(`           ${src.node}  ${src.from} → ${src.to}`);
      }
      for (const m of r.moved) console.log(`  moved: ${m.key} [${m.by}] first at ${m.since} ms ${m.from} → ${m.to} at ${m.at} ms`);
    }
    process.exit(0);
  }

  for (const r of results) {
    const detail = (r.shifts.flatMap((s) => s.sources.map((src) => `${s.t} ms ${s.value.toFixed(4)} ${src.node} ${src.from} → ${src.to}`))
      .slice(0, 12).join('\n    '));
    ok(`${r.place}: the page drew what it is for`, r.drawn);
    ok(`${r.place}: cumulative layout shift ${r.cls.toFixed(4)} is under ${CLS_MAX}`, r.cls < CLS_MAX, detail);
    ok(`${r.place}: the top line's ${r.watched.header ?? 0} buttons and the composer's ${r.watched.composer ?? 0} controls `
      + 'stay where they were first drawn', r.moved.length === 0 && (r.watched.header ?? 0) >= 5 && (r.watched.composer ?? 0) >= 3,
    r.moved.map((m) => `${m.key} [${m.by}] ${m.from} → ${m.to} (${m.since} → ${m.at} ms)`).join('\n    '));
    ok(`${r.place}: no console errors on the way in`, !r.problems.length, r.problems.slice(0, 8).join('\n    '));
  }
} finally {
  b.close();
}
process.exit(done());
