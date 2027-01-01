/** Office error reporting and Terminal sizing, Plane browser lock, ShareChip clipboard, and per-host Plane framing. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';

const require = createRequire(import.meta.url);
const web = fileURLToPath(new URL('../', import.meta.url));
const repo = fileURLToPath(new URL('../../', import.meta.url));

// ── 1 · Office report() deduplication, offline rejection handling, and Terminal room sizing
{
  const pageDir = join(repo, 'daemon', 'divan', 'office_page');
  const html = readFileSync(join(pageDir, 'index.html'), 'utf8');
  const officeSrc = readFileSync(join(pageDir, 'office.js'), 'utf8');
  const dom = new JSDOM(html, {
    url: 'http://fixture.invalid/office/?token=dummy-token',
    runScripts: 'outside-only',
    pretendToBeVisual: true,
  });
  try {
    const w = dom.window;
    const reports = [];
    let unhandled = 0;
    w.addEventListener('unhandledrejection', () => { unhandled++; });
    w.fetch = (url, opts) => {
      if (String(url).startsWith('report?')) {
        reports.push(opts?.body);
        return Promise.reject(new Error('Network offline'));
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
    };
    w.ImageData = class ImageData {
      constructor(width, height) {
        if (!width || !height || width <= 0 || height <= 0) {
          throw new DOMException('Invalid ImageData dimensions', 'IndexSizeError');
        }
        this.width = width;
        this.height = height;
        this.data = new Uint8ClampedArray(width * height * 4);
      }
    };
    w.HTMLCanvasElement.prototype.getContext = () => ({
      putImageData() {},
    });
    w.requestAnimationFrame = () => 1;

    // Evaluate report() and the error/rejection listeners from office.js.
    const reportEnd = officeSrc.indexOf("\nconst scroller = ");
    assert.ok(reportEnd > 0);
    const preamble = officeSrc
      .slice(officeSrc.indexOf('const token = '), reportEnd)
      + '\nwindow.__report = report;';
    w.eval(preamble);

    w.__report('first problem');
    w.__report('first problem');
    w.dispatchEvent(new w.ErrorEvent('error', { message: 'boom', filename: 'office.js', lineno: 10 }));
    w.dispatchEvent(new w.ErrorEvent('error', { message: 'boom', filename: 'office.js', lineno: 10 }));
    for (let i = 0; i < 40; i++) w.__report(`distinct-${i}`);
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(unhandled, 0, 'Offline report() rejections are handled without triggering unhandledrejection');
    assert.equal(reports.filter((x) => x === 'first problem').length, 1, 'Duplicate messages report only once');
    assert.equal(reports.length, 32, 'Per-page report count is bounded');

    // Evaluate the room layout and drawing functions against a fake pixtuoid Office engine.
    const roomStart = officeSrc.indexOf("const scroller = document.getElementById('scroller');");
    const bubbleStart = officeSrc.indexOf('const bubble = document.getElementById(\'bubble\');');
    const loopStart = officeSrc.indexOf('let last = 0;');
    const zoomStart = officeSrc.indexOf('// ── zoom and pan');
    assert.ok(roomStart > 0 && bubbleStart > roomStart && loopStart > bubbleStart && zoomStart > loopStart);

    const frameBytes = new Uint8Array(400 * 400 * 4);
    w.Office = {
      live() {
        const hooks = [];
        return {
          fit: () => [120, 80],
          desks_json: () => JSON.stringify([{ x: 10, y: 10 }, { x: 32, y: 10 }]),
          decor_json: () => '[]',
          scale: () => 2,
          step: (now, uw, uh) => {
            assert.ok(uw > 0 && uh > 0, `Office.step receives positive room units (${uw}x${uh})`);
            return true;
          },
          send_hook: (line) => { hooks.push(JSON.parse(line)); },
          frame_ptr: () => 0,
          frame_len: () => 12,
          overlay_json: () => JSON.stringify({
            labels: hooks.map((h, idx) => ({
              text: h.session_id || `cli-${idx}`,
              x: 12 + idx * 10,
              y: 20,
              ink: '#fff',
              plate: '#222',
            })),
          }),
          free() {},
        };
      },
    };
    const harnessSrc = [
      officeSrc.slice(roomStart, bubbleStart)
        .replace(/^import\('\.\.\/office-steps\.js.*$/m, ''),
      'function closeBubble() {} function openBubble() {} let drag = null, dragged = false;',
      officeSrc.slice(loopStart, zoomStart)
        .replace('addEventListener(\'keydown\', (e) => { if (e.key === \'Escape\') closeBubble(); });', ''),
      'wasm = { memory: { buffer: new ArrayBuffer(400 * 400 * 4) } }; started = true;',
      'window.__driveTerminal = () => {',
      '  roomFor("Terminal").pending.push([1000, JSON.stringify({ session_id: "cli-1", hook_event_name: "SessionStart" })]);',
      '  const later = roomFor("Quire"); later.people = 1;',
      '  loop(100);',
      '  const firstHidden = rooms.get("Terminal").el.hidden;',
      '  const visitors = rooms.get("Terminal").visitors;',
      '  const laterDrawn = later.canvas.width > 0;',
      '  loop(200);',
      '  return { firstHidden, visitors, secondHidden: rooms.get("Terminal").el.hidden, laterDrawn };',
      '};',
    ].join('\n');
    void frameBytes;
    w.eval(harnessSrc);
    const outcome = w.__driveTerminal();
    assert.equal(outcome.visitors, 1, 'Hidden Terminal room draws once and counts its CLI visitor');
    assert.equal(outcome.laterDrawn, true, 'Rooms created after Terminal still draw');
    assert.equal(outcome.secondHidden, false, 'Terminal room becomes visible on the next frame once visited');
  } finally {
    dom.window.close();
  }
}

// ── 2 · Plane browser label lock: XHR settlement and dotted/dotless I folding
{
  const gwSrc = readFileSync(join(repo, 'daemon', 'divan', 'plane_gateway.py'), 'utf8');
  const match = gwSrc.match(/_LOCK_JS = r"""\n([\s\S]*?)\n"""/);
  assert.ok(match, '_LOCK_JS found in plane_gateway.py');
  const makeLockScript = (whoList, msg) => match[1]
    .replace('%s', JSON.stringify(whoList))
    .replace('%s', JSON.stringify(msg));

  // audit: language-data — dotted and dotless I label folding between config and Plane
  const foldedWho = ['bot', 'human', 'insan', 'i\u0307nsan', 'ustaba\u015fi', 'ustaba\u015f\u0131'];
  const workspaceLabels = [
    { id: 'l-bug', name: 'bug' },
    { id: 'l-human-tr', name: ' \u0130nsan ' },
    { id: 'l-bot-tr', name: 'USTABA\u015eI' },
  ];
  // audit: end-language-data

  const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
    url: 'https://plane.example.test/skola/projects/',
    runScripts: 'outside-only',
  });
  try {
    const w = dom.window;
    const alerts = [];
    const sentBodies = [];
    w.alert = (m) => { alerts.push(m); };
    w.fetch = async () => ({ ok: true, json: async () => workspaceLabels });

    class FakeXHR extends w.EventTarget {
      constructor() {
        super();
        this.readyState = 0;
        this.status = 0;
        this.onreadystatechange = null;
        this.onerror = null;
        this.onloadend = null;
        this.addEventListener('readystatechange', (e) => { if (this.onreadystatechange) this.onreadystatechange(e); });
        this.addEventListener('error', (e) => { if (this.onerror) this.onerror(e); });
        this.addEventListener('loadend', (e) => { if (this.onloadend) this.onloadend(e); });
      }
      open(method, url) {
        this.readyState = 1;
        this._opened = [method, url];
      }
      send(body) {
        sentBodies.push(body);
        this.readyState = 4;
        this.status = 201;
        this.dispatchEvent(new w.Event('loadend'));
      }
      abort() {
        // Per the XHR spec, abort() on an unsent request (readyState 1, send flag unset) fires nothing.
      }
    }
    w.XMLHttpRequest = FakeXHR;
    w.eval(makeLockScript(foldedWho, 'Pick an owner label'));

    // Unowned create settles the XHR with error and loadend events after alerting.
    const events = [];
    await new Promise((resolve) => {
      const xhr = new w.XMLHttpRequest();
      xhr.open('POST', '/api/workspaces/skola/projects/p1/issues/');
      xhr.onreadystatechange = () => events.push(`state:${xhr.readyState}`);
      xhr.onerror = () => events.push('error');
      xhr.onloadend = () => { events.push('loadend'); resolve(); };
      xhr.send(JSON.stringify({ name: 'Unowned card', label_ids: ['l-bug'] }));
    });
    assert.deepEqual(alerts, ['Pick an owner label']);
    assert.equal(sentBodies.length, 0);
    assert.ok(events.includes('state:4') && events.includes('error') && events.includes('loadend'),
      `Blocked XHR settles cleanly (${events.join(', ')})`);

    // Dotted/dotless I label spellings pass the browser lock and reach native send().
    for (const id of ['l-human-tr', 'l-bot-tr']) {
      await new Promise((resolve, reject) => {
        const xhr = new w.XMLHttpRequest();
        xhr.open('POST', '/api/workspaces/skola/projects/p1/issues/');
        xhr.onerror = () => reject(new Error(`Unexpected block for ${id}`));
        xhr.onloadend = () => resolve();
        xhr.send(JSON.stringify({ name: `Owned ${id}`, label_ids: [id] }));
      });
    }
    assert.equal(alerts.length, 1);
    assert.equal(sentBodies.length, 2, 'Casing variants pass the browser label lock');
  } finally {
    dom.window.close();
  }
}

// ── 3 · ShareChip synchronous gesture clipboard write + 1-minute clear, and Plane host/origin/scheme checks
mkdirSync(join(web, '.test-build'), { recursive: true });
const out = mkdtempSync(join(web, '.test-build', 'board-share-'));
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://alpha.invalid:8790/',
  pretendToBeVisual: true,
});
let root;
try {
  const w = dom.window;
  for (const name of ['window', 'document', 'location', 'history', 'localStorage', 'Event', 'MouseEvent', 'KeyboardEvent', 'HTMLElement', 'Node']) {
    globalThis[name] = w[name];
  }
  Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;

  await build({
    stdin: {
      contents: [
        "export { ShareChip, ShareContext } from './src/components/ShareChip';",
        "export { PlaneBoard, PlaneFrame, frameBoardUrl } from './src/screens/Plane';",
        "export { Overview } from './src/screens/Overview';",
        "export { useFleet } from './src/lib/fleet';",
        "export { answered, entries, httpBoardUrl, merge, useDivanStore } from './src/lib/divan';",
      ].join('\n'),
      resolveDir: web,
      loader: 'tsx',
    },
    bundle: true,
    platform: 'node',
    format: 'cjs',
    packages: 'external',
    define: { 'import.meta.env.DEV': 'false' },
    outfile: join(out, 'bundle.cjs'),
    loader: { '.png': 'dataurl', '.css': 'empty' },
  });

  const React = require('react');
  const { createRoot } = require('react-dom/client');
  const B = require(join(out, 'bundle.cjs'));

  // Intercept 60s clipboard clear timers so we can trigger them deterministically.
  const clearTimers = [];
  const realSetTimeout = w.setTimeout.bind(w);
  w.setTimeout = (fn, ms, ...rest) => {
    if (ms === 60_000) {
      clearTimers.push(fn);
      return realSetTimeout(() => {}, 0);
    }
    return realSetTimeout(fn, ms, ...rest);
  };

  // Safari gesture simulation: clipboard.write / writeText / execCommand only work while inGesture is true.
  let inGesture = false;
  const written = [];
  class FakeClipboardItem {
    constructor(items) { this.items = items; }
  }
  globalThis.ClipboardItem = w.ClipboardItem = FakeClipboardItem;
  Object.defineProperty(w, 'isSecureContext', { value: true, configurable: true });
  Object.defineProperty(w.navigator, 'clipboard', {
    configurable: true,
    value: {
      write: async (items) => {
        if (!inGesture) throw new Error('NotAllowedError: user gesture expired');
        const blob = await items[0].items['text/plain'];
        written.push(await blob.text());
      },
      writeText: async (text) => {
        if (!inGesture) throw new Error('NotAllowedError: user gesture expired');
        written.push(text);
      },
    },
  });

  B.useFleet.setState({
    call: async (_host, type, data) => {
      assert.equal(type, 'secret.copy');
      await new Promise((r) => realSetTimeout(r, 10));
      return { value: `val-for-${data.service}` };
    },
  });

  root = createRoot(w.document.getElementById('root'));
  const nowSec = Date.now() / 1000;
  await React.act(async () => {
    root.render(
      React.createElement(
        B.ShareContext.Provider,
        { value: { hostKey: 'alpha', chatId: 'c1', sentAt: nowSec } },
        React.createElement(B.ShareChip, { service: 'rac-secret-demo', label: 'Demo key' }),
      ),
    );
  });

  const btn = () => w.document.querySelector('button[data-share="rac-secret-demo"]');
  await React.act(async () => {
    inGesture = true;
    btn().click();
    inGesture = false;
    await new Promise((r) => realSetTimeout(r, 30));
  });
  assert.equal(written.at(-1), 'val-for-rac-secret-demo', 'ClipboardItem write starts inside the synchronous click');
  assert.match(btn().textContent, /copied/);
  assert.ok(clearTimers.length >= 1, 'ShareChip schedules the 1-minute clipboard clear timer');

  // Fire the 1-minute timer and verify the next click in the panel clears the clipboard.
  for (const fn of clearTimers.splice(0)) fn();
  await React.act(async () => {
    inGesture = true;
    w.document.body.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
    inGesture = false;
    await new Promise((r) => realSetTimeout(r, 5));
  });
  assert.equal(written.at(-1), '', 'Clipboard is cleared on the first press after a minute');

  // Promise-backed copyForAMinute propagates secret_expired / secret_not_shared so ShareChip marks itself expired.
  for (const code of ['secret_expired', 'secret_not_shared']) {
    B.useFleet.setState({
      call: async (_host, type) => {
        assert.equal(type, 'secret.copy');
        await new Promise((r) => realSetTimeout(r, 10));
        const err = new Error(code);
        err.code = code;
        throw err;
      },
    });
    const svc = `rac-secret-${code.replace(/_/g, '-')}`;
    await React.act(async () => {
      root.render(
        React.createElement(
          B.ShareContext.Provider,
          { value: { hostKey: 'alpha', chatId: 'c1', sentAt: nowSec } },
          React.createElement(B.ShareChip, { key: svc, service: svc, label: 'Expiring key' }),
        ),
      );
    });
    const expBtn = () => w.document.querySelector(`button[data-share="${svc}"]`);
    assert.equal(expBtn().disabled, false);
    await React.act(async () => {
      inGesture = true;
      expBtn().click();
      inGesture = false;
      await new Promise((r) => realSetTimeout(r, 30));
    });
    assert.equal(expBtn().disabled, true, `ShareChip disables after ${code}`);
    assert.match(expBtn().textContent, /expired/);
  }
  B.useFleet.setState({
    call: async (_host, type, data) => {
      assert.equal(type, 'secret.copy');
      await new Promise((r) => realSetTimeout(r, 10));
      return { value: `val-for-${data.service}` };
    },
  });

  // Insecure origin fallback: first click fetches over the socket (gesture expired for execCommand),
  // second click copies synchronously from held memory inside the gesture.
  Object.defineProperty(w, 'isSecureContext', { value: false, configurable: true });
  let execCopied = [];
  w.document.execCommand = (cmd) => {
    if (cmd !== 'copy' || !inGesture) return false;
    const box = w.document.querySelector('textarea');
    execCopied.push(box ? box.value : '');
    return true;
  };
  await React.act(async () => {
    root.render(
      React.createElement(
        B.ShareContext.Provider,
        { value: { hostKey: 'alpha', chatId: 'c1', sentAt: nowSec } },
        React.createElement(B.ShareChip, { key: 'insecure', service: 'rac-secret-lan', label: 'LAN key' }),
      ),
    );
  });
  const lanBtn = () => w.document.querySelector('button[data-share="rac-secret-lan"]');
  await React.act(async () => {
    inGesture = true;
    lanBtn().click();
    inGesture = false;
    await new Promise((r) => realSetTimeout(r, 30));
  });
  assert.equal(execCopied.length, 0, 'Post-network execCommand is refused once the gesture expires');
  await React.act(async () => {
    inGesture = true;
    lanBtn().click();
    inGesture = false;
    await new Promise((r) => realSetTimeout(r, 10));
  });
  assert.equal(execCopied.at(-1), 'val-for-rac-secret-lan', 'Second click copies synchronously from memory');
  assert.match(lanBtn().textContent, /copied/);

  // ── 4 · Plane origin/scheme checks and product-host routing
  assert.equal(B.httpBoardUrl('javascript:alert(1)'), '');
  assert.equal(B.httpBoardUrl('data:text/html,<script>alert(1)</script>'), '');
  assert.equal(B.httpBoardUrl('http://host:8791@other.invalid/workspace/'), '');
  assert.equal(B.httpBoardUrl('https://plane.example.test/skola/'), 'https://plane.example.test/skola/');

  const gate = {
    base: 'https://plane.example.test',
    upstream: 'http://plane.internal',
    ticket: 'live-ticket',
  };
  assert.equal(
    B.frameBoardUrl('https://plane.example.test.other.invalid/skola/', gate, 'o1'),
    '',
    'Lookalike base host suffix never receives a board ticket',
  );
  assert.equal(
    B.frameBoardUrl('http://plane.internal.other.invalid/skola/', gate, 'o1'),
    '',
    'Lookalike upstream host suffix is never rewritten onto the gateway',
  );
  assert.equal(
    B.frameBoardUrl('http://plane.internal@other.invalid/skola/', gate, 'o1'),
    '',
    'Userinfo URL never matches upstream',
  );
  assert.equal(
    B.frameBoardUrl('http://unrelated.invalid/skola/', gate, 'o1'),
    '',
    'Foreign origin is never framed',
  );
  const validFrame = B.frameBoardUrl('http://plane.internal/skola/projects/p1/', gate, 'o1');
  assert.equal(new URL(validFrame).origin, 'https://plane.example.test');
  assert.equal(new URL(validFrame).searchParams.get('divan_pass'), 'live-ticket');

  // Two paired computers: alpha has Plane A, beta has Plane B (and gamma has no Plane).
  const hosts = {
    alpha: { cfg: { host: 'alpha.invalid', port: 8790, token: 'tok-a', name: 'Alpha' }, status: 'online', info: { name: 'Alpha' } },
    beta: { cfg: { host: 'beta.invalid', port: 8790, token: 'tok-b', name: 'Beta' }, status: 'online', info: { name: 'Beta' } },
    gamma: { cfg: { host: 'gamma.invalid', port: 8790, token: 'tok-g', name: 'Gamma' }, status: 'online', info: { name: 'Gamma' } },
  };
  const snaps = {
    alpha: B.answered({
      machine: 'Alpha',
      plane: 'http://plane-a.invalid/ws-a/projects/',
      projects: [{ id: 'pa', name: 'AlphaApp', slug: 'alpha-app', plane: 'http://plane-a.invalid/ws-a/projects/1/issues/' }],
    }, nowSec),
    beta: B.answered({
      machine: 'Beta',
      plane: 'http://plane-b.invalid/ws-b/projects/',
      projects: [{ id: 'pb', name: 'BetaApp', slug: 'beta-app', plane: 'http://plane-b.invalid/ws-b/projects/2/issues/' }],
    }, nowSec),
    gamma: B.answered({
      machine: 'Gamma',
      plane: '',
      projects: [{ id: 'pg', name: 'GammaApp', slug: 'gamma-app', plane: '' }],
    }, nowSec),
  };
  B.useFleet.setState({ hosts, order: ['alpha', 'beta', 'gamma'], focus: 'alpha', allHosts: true });
  B.useDivanStore.setState({ snaps });
  const merged = B.merge(B.entries(hosts, ['alpha', 'beta', 'gamma'], snaps), nowSec);
  const betaProj = merged.projects.find((p) => p.key === 'beta-app');
  const gammaProj = merged.projects.find((p) => p.key === 'gamma-app');
  assert.equal(betaProj.planeHost, 'beta');
  assert.equal(gammaProj.planeHost, null);

  const passRequests = [];
  const passOpts = [];
  globalThis.fetch = w.fetch = async (url, opts) => {
    passRequests.push(String(url));
    passOpts.push(opts);
    if (String(url).startsWith('http://beta.invalid:8790/')) {
      return {
        ok: true, status: 200,
        json: async () => ({ base: 'http://beta.invalid:8791', upstream: 'http://plane-b.invalid', ticket: 'beta-ticket', forward: true }),
      };
    }
    if (String(url).startsWith('http://gamma.invalid:8790/')) {
      return {
        ok: true, status: 200,
        json: async () => ({ base: '', upstream: '', forward: false }),
      };
    }
    return {
      ok: true, status: 200,
      json: async () => ({ base: 'http://alpha.invalid:8791', upstream: 'http://plane-a.invalid', ticket: 'alpha-ticket', forward: true }),
    };
  };

  // Beta's product board asks Beta, not Alpha.
  await React.act(async () => {
    root.render(React.createElement(B.PlaneBoard, {
      key: 'beta-board',
      url: betaProj.plane,
      hostKey: betaProj.planeHost ?? betaProj.hosts[0],
    }));
  });
  await React.act(async () => { await new Promise((r) => realSetTimeout(r, 20)); });
  assert.equal(passRequests.at(-1), 'http://beta.invalid:8790/plane/pass');
  assert.notEqual(passOpts.at(-1)?.credentials, 'include', 'Cross-origin board pass request stays compatible with wildcard CORS');
  assert.equal(passOpts.at(-1)?.headers?.Authorization, 'Bearer tok-b');
  const betaFrame = w.document.querySelector('iframe[data-plane]');
  assert.ok(betaFrame, 'Beta product board frames through Beta gateway');
  assert.equal(new URL(betaFrame.src).origin, 'http://beta.invalid:8791');
  assert.equal(new URL(betaFrame.src).pathname, '/ws-b/projects/2/issues/');
  assert.equal(new URL(betaFrame.src).searchParams.get('divan_pass'), 'beta-ticket');

  // Gamma's product has no Plane and shows "No board on Gamma" instead of Alpha's workspace.
  await React.act(async () => {
    root.render(React.createElement(B.PlaneBoard, {
      key: 'gamma-board',
      url: gammaProj.plane,
      hostKey: gammaProj.planeHost ?? gammaProj.hosts[0],
    }));
  });
  await React.act(async () => { await new Promise((r) => realSetTimeout(r, 20)); });
  assert.equal(w.document.querySelector('iframe[data-plane]'), null);
  assert.match(w.document.body.textContent, /No board on Gamma/);

  // Hostile snapshot URLs from a connected computer never become executable iframe srcs or window.open targets.
  let openedUrl = null;
  w.open = (u) => { openedUrl = u; };
  for (const bad of ['javascript:alert(1)', 'data:text/html,<script>alert(1)</script>', 'http://alpha.invalid:8791@other.invalid/']) {
    await React.act(async () => {
      root.render(React.createElement(B.PlaneBoard, {
        key: `bad-${bad}`,
        url: bad,
        hostKey: 'gamma',
      }));
    });
    await React.act(async () => { await new Promise((r) => realSetTimeout(r, 10)); });
    assert.equal(w.document.querySelector('iframe[data-plane]'), null);
    assert.equal(openedUrl, null);
  }

  console.log('Office reporting/Terminal sizing, Plane browser lock, ShareChip clipboard and Plane host/origin checks passed');
} finally {
  if (root) {
    const React = require('react');
    await React.act(async () => root.unmount());
  }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
