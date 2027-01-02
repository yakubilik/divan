#!/usr/bin/env node
/** The question windows on the Chat place, measured in a real browser.
 *
 *     CHROME=/path/to/chrome node scripts/test-asking-chats-ui.mjs
 *
 *  The whole panel, served over http, opened on /chats with a ticket stopped on
 *  a question. Reads off the page that the Dashboard's floating window is there
 *  with the project, the agent and the question whole; that the chat list has
 *  no entry for it; that it clears the chat composer's send button at a desktop
 *  size; that an answer goes out as the ticket's note with the window staying;
 *  and that putting it away on one screen has it put away on the other. With
 *  USTABASI_SHOTS set it leaves `chats-asking.png` there.
 */
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('asking-chats-ui', { harness: 'scripts/asking-chats-harness.tsx', bare: true });
const { page, evaluate } = b;

try {
  const until = (cond) => evaluate(`
    for (let i = 0; i < 150; i++) { if (${cond}) return true; await new Promise((r) => setTimeout(r, 100)); }
    return false;`);
  const goTo = (path) => evaluate(`
    history.pushState(null, '', ${JSON.stringify(path)});
    dispatchEvent(new PopStateEvent('popstate', { state: null }));
    await new Promise((r) => setTimeout(r, 300));`);

  await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
  await page('Page.navigate', { url: `${b.origin}/chats` });
  console.log('── the Chats screen at 1440×900');
  const up = await until(`document.querySelector('[data-asking-window] [data-panel]') && document.querySelector('.dv-chatlist') && document.querySelector('button[aria-label="Send"]')`);
  ok('the Chats screen is drawn with the question’s floating window open over it', up);
  if (up) {
    const m = await evaluate(`
      const win = document.querySelector('[data-asking-window] [data-panel]');
      const r = win.getBoundingClientRect();
      const send = document.querySelector('[data-chat-column] button[aria-label="Send"]');
      const s = send.getBoundingClientRect();
      const at = document.elementFromPoint(s.left + s.width / 2, s.top + s.height / 2);
      const tabs = [...document.querySelectorAll('[data-asking-tab]')].map((t) => t.getBoundingClientRect());
      const hit = (a) => a.left < s.right && a.right > s.left && a.top < s.bottom && a.bottom > s.top;
      return {
        path: location.pathname, id: win.closest('[data-asking-window]').getAttribute('data-asking-window'),
        text: win.textContent, points: [...win.querySelectorAll('[data-asking-line="agent"] li')].map((l) => l.textContent),
        win: { l: r.left, t: r.top, r: r.right, b: r.bottom }, vw: innerWidth, vh: innerHeight,
        send: { l: s.left, t: s.top, r: s.right, b: s.bottom, reachable: at === send || send.contains(at) },
        covered: hit(r) || tabs.some(hit),
        list: document.querySelector('.dv-chatlist').textContent,
        rows: document.querySelectorAll('.dv-chatlist [data-chat-title]').length,
      };`);
    ok('…on /chats, the ticket’s window', m.path.startsWith('/chats') && m.id === 'studio:k2', `${m.path} ${m.id}`);
    ok('…with the project and the agent in its head', m.text.includes('Quire · Engineering') && m.text.includes('Coder'), m.text.slice(0, 160));
    ok('…and the question whole, each point', m.points.length === 2 && m.points[0].startsWith('Can you sign in')
      && m.points[1].includes('which one?'), JSON.stringify(m.points));
    ok('the window is wholly on screen, docked at the bottom right',
      m.win.l >= 0 && m.win.t >= 0 && m.win.r <= m.vw && m.win.b <= m.vh && m.win.r > m.vw - 40, JSON.stringify(m.win));
    ok('the chat list has no entry for the ticket or its question',
      m.rows > 0 && !/Strix/.test(m.list), m.list.slice(0, 200));
    ok('neither the window nor its tab covers the composer’s send button, and the button takes a press',
      !m.covered && m.send.reachable, `${JSON.stringify(m.send)} win ${JSON.stringify(m.win)}`);
    // Narrower than the width that keeps a column free for it, the window
    // floats over the page; it covered the send disc there, which looked as if
    // the button had gone. The chat's box now comes in from the right instead.
    const narrower = [];
    for (const width of [1024, 900]) {
      await page('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 2, mobile: false });
      await evaluate('await new Promise((r) => setTimeout(r, 400));');
      narrower.push({ width, ...await evaluate(`
        const send = document.querySelector('[data-chat-column] button[aria-label="Send"]');
        const s = send.getBoundingClientRect();
        const at = document.elementFromPoint(s.left + s.width / 2, s.top + s.height / 2);
        const over = [...document.querySelectorAll('[data-asking-window] [data-panel], [data-asking-tab]')]
          .map((x) => x.getBoundingClientRect())
          .some((a) => a.left < s.right && a.right > s.left && a.top < s.bottom && a.bottom > s.top);
        return { over, reachable: at === send || send.contains(at), send: [s.left, s.right] };`) });
    }
    await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
    await evaluate('await new Promise((r) => setTimeout(r, 400));');
    ok('…nor at 1024 and 900 pixels wide, where the window floats over the page: the box comes in from the right',
      narrower.every((n) => !n.over && n.reachable), JSON.stringify(narrower));
    if (process.env.USTABASI_SHOTS) {
      await evaluate('await new Promise((r) => setTimeout(r, 300));');
      const shot = await page('Page.captureScreenshot', { format: 'png' });
      writeFileSync(join(process.env.USTABASI_SHOTS, 'chats-asking.png'), Buffer.from(shot.data, 'base64'));
      console.log(`  · picture in ${process.env.USTABASI_SHOTS}/chats-asking.png`);
    }

    console.log('── answered there, and one store with the Dashboard');
    const sent = await evaluate(`
      const input = document.querySelector('[data-asking-window] input[type="text"]');
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'I will sign in');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 50));
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      await new Promise((r) => setTimeout(r, 500));
      return { notes: window.__notes, id: document.querySelector('[data-asking-window]')?.getAttribute('data-asking-window'),
               lines: [...document.querySelectorAll('[data-asking-window] [data-asking-line]')].map((e) => e.getAttribute('data-asking-line')) };`);
    ok('the answer is one ustabasi.note on ticket 42, and the window stays with it under the question',
      sent.notes.length === 1 && sent.notes[0].key === 'studio' && sent.notes[0].data.id === 42
        && sent.notes[0].data.text === 'I will sign in' && sent.id === 'studio:k2' && sent.lines.join(',') === 'agent,you',
      JSON.stringify(sent));
    await evaluate(`document.querySelector('[data-asking-window] button[aria-label="Put this away"]').click();
      await new Promise((r) => setTimeout(r, 200));`);
    await goTo('/');
    const dash = await evaluate(`return { greet: !!document.querySelector('h1.dv-greet'),
      win: !!document.querySelector('[data-asking-window]'), tab: !!document.querySelector('[data-asking-tab="studio:k2"]') };`);
    ok('put away on the Chats screen, it is put away on the Dashboard: its tab, no window',
      dash.greet && !dash.win && dash.tab, JSON.stringify(dash));
    await evaluate(`document.querySelector('[data-asking-tab="studio:k2"]').firstElementChild.click();
      await new Promise((r) => setTimeout(r, 200));`);
    const both = await evaluate(`const w = document.querySelector('[data-asking-window]');
      return { id: w?.getAttribute('data-asking-window'),
               lines: [...(w?.querySelectorAll('[data-asking-line]') ?? [])].map((e) => e.getAttribute('data-asking-line')) };`);
    ok('opened on the Dashboard, it is the same conversation, the answer from the Chats screen in it',
      both.id === 'studio:k2' && both.lines.join(',') === 'agent,you', JSON.stringify(both));
    await evaluate(`document.querySelector('[data-asking-window] button[aria-label="Close"]').click();
      await new Promise((r) => setTimeout(r, 200));`);
    await goTo('/chats');
    const gone = await evaluate(`return { list: !!document.querySelector('.dv-chatlist'),
      win: !!document.querySelector('[data-asking-window]'), tab: !!document.querySelector('[data-asking-tab]') };`);
    ok('closed on the Dashboard, it is closed on the Chats screen', gone.list && !gone.win && !gone.tab, JSON.stringify(gone));
  }
} finally {
  await b.close();
}

process.exit(done());
