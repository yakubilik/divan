/** A reply bigger than the line can carry in 20 s, against a real daemon (#726).
 *
 *  From 22 Nov 2026 the phone's socket died about 20 s after every connect:
 *  "a client took over 20.0s to accept a message; dropping it", then the phone
 *  redialled and asked again. The message was the reply to the `chat.list` the
 *  phone sends on connect: 999 chats, 1.3 MB in one frame. The daemon's
 *  WebSocket writes a frame whole and makes the next send wait for it to drain,
 *  so on a link the phone drained at ~50 KB/s the next message — the answer to
 *  the phone's own heartbeat among them — waited past the limit, and the socket
 *  was dropped as a slow reader. Measured on the Mac on 28 Nov 2026 16:27: the
 *  phone's socket had taken ~1.1 MB in the 20 s, its window was shut, and
 *  130 KB sat in the Mac's send queue.
 *
 *  The daemon here (soak_peer.py) has 1000 chats sized like the real ones and a
 *  chat whose tool outputs come to 3 MB. The phone is `src/ws.ts` itself
 *  (ws-live-child.cjs), behind daemon/scripts/slow_line.py: the daemon's bytes
 *  come through at RATE and are read no faster, into small buffers, so they
 *  wait in the daemon as they did; and no compression, as the phone's socket
 *  offers none:
 *
 *    1. before: a socket that does not ask for parts (as every build before
 *       #726) asks for the list, and the daemon drops it as a slow reader,
 *       naming the list in the line;
 *    2. after: the phone as it is now gets the whole list in parts, on the same
 *       socket, with no drop and no reconnect;
 *    3. a 3 MB timeline (`chat.get`) arrives whole, every character of tool
 *       output in it, with no drop.
 *
 *  Needs the daemon's Python (PY, else daemon/.venv, else
 *  ~/projects/divan/daemon/.venv312); without one the checks say SKIP, and
 *  `--require-daemon` makes that a failure. Takes about two minutes: the
 *  point is a list that takes longer than 20 s to cross.
 *
 *  Run: node scripts/test-ws-big.cjs
 */
const { spawn } = require('child_process');
const path = require('path');
const kit = require('./ws-live-kit.cjs');

// Bytes a second towards the phone. The phone drained ~50 KB/s with ~130 KB
// between it and the daemon; loopback, even with the buffers pinned, holds
// ~470 KB, so the rate is lower here for the same wait in the daemon.
const RATE = 30 * 1024;
// For the bare socket of part 1 only. macOS autotunes the loopback receive
// buffer past the size slow_line pins: on 5 Dec 2026 a reader at 30 KB/s let a
// sender get 0.7-1 MB ahead in 20 s, so the 1.36 MB list left under 20 s of
// waiting in the daemon and nothing was dropped. At 4 KB/s even 1.2 MB held in
// the buffers leaves the daemon waiting longer than its limit.
const STALL = 4 * 1024;
const FAST = 512 * 1024;             // for the 3 MB timeline: slow, but not 100 s slow
const CHATS = 1000;

const checks = [];
const check = (name, ok, detail = '') => checks.push([name + (ok || !detail ? '' : `  — ${detail}`), !!ok]);
const drops = (lines) => lines.filter((l) => /took over [\d.]+s to accept a message/.test(l));

async function until(fn, ms, step = 250) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const v = fn();
    if (v) return v;
    await kit.wait(step);
  }
  return fn();
}

/** daemon/scripts/slow_line.py in front of the daemon. */
async function slowLine(py, to, rate) {
  const proc = spawn(py, [path.join(__dirname, '../../daemon/scripts/slow_line.py'), '--to', String(to),
    '--rate', String(rate)], { stdio: ['pipe', 'pipe', 'inherit'] });
  const port = await new Promise((resolve, reject) => {
    let out = '';
    const timer = setTimeout(() => reject(new Error('slow_line did not start')), 60000);
    proc.stdout.on('data', (b) => {
      out += b.toString();
      const nl = out.indexOf('\n');
      if (nl >= 0) { clearTimeout(timer); resolve(JSON.parse(out.slice(0, nl)).port); }
    });
    proc.on('exit', (code) => { clearTimeout(timer); reject(new Error(`slow_line exited ${code}`)); });
  });
  return {
    port,
    rate(n) { proc.stdin.write(`rate ${n}\n`); },
    close() {
      if (proc.exitCode !== null) return Promise.resolve();
      const gone = new Promise((r) => proc.once('exit', r));
      proc.stdin.end();
      const t = setTimeout(() => proc.kill('SIGKILL'), 5000);
      return gone.then(() => clearTimeout(t));
    },
  };
}

/** The joining itself, without a daemon: `PartJoiner` in src/ws.ts. */
function joiner() {
  const { transform } = require('sucrase');
  const fs = require('fs');
  if (!require.extensions['.ts']) {
    require.extensions['.ts'] = (mod, filename) => mod._compile(transform(fs.readFileSync(filename, 'utf8'),
      { transforms: ['typescript', 'imports'], filePath: filename }).code, filename);
  }
  const { PartJoiner } = require(path.join(__dirname, '../src/ws.ts'));
  const text = JSON.stringify({ id: 2, type: 'ok', data: { t: 'caf\u00e9 \u{1F680} '.repeat(50) } });
  const cut = (msg, n) => Array.from({ length: Math.ceil(text.length / n) }, (_, i) =>
    ({ type: 'part', msg, part: i, of: Math.ceil(text.length / n), data: text.slice(i * n, (i + 1) * n) }));
  const j = new PartJoiner();
  const ps = cut(1, 97);
  const outs = ps.map((p) => j.take(p));
  check('join: nothing until the last part, then the message exactly as sent',
    outs.slice(0, -1).every((o) => o === null) && outs[outs.length - 1] === text);
  // A message cut off (its socket went) and a new one begun: the new one wins.
  const k = new PartJoiner();
  cut(2, 97).slice(0, 3).forEach((p) => k.take(p));
  const again = cut(3, 97).map((p) => k.take(p));
  check('join: a message begun again from its first part is joined from there', again[again.length - 1] === text);
  // A part missing in the middle: never a message with a hole in it.
  const g = new PartJoiner();
  const gap = cut(4, 97).filter((p) => p.part !== 2).map((p) => g.take(p));
  check('join: a part missing means no message, not a broken one', gap.every((o) => o === null));
}

async function run() {
  joiner();
  const py = kit.python();
  if (!py) {
    console.log('  SKIP  big reply checks: no daemon Python (set PY)');
    if (process.argv.includes('--require-daemon')) checks.push(['a daemon Python to run against', false]);
    return;
  }
  const peer = await kit.peer(py, ['--tick-ms', '1000', '--fill-chats', String(CHATS), '--big-chat-mb', '3',
    '--sndbuf', String(128 * 1024)]);
  let px = null;
  const phones = [];
  try {
    const { token, chat_id: chat, big_chat: big, big_chars: bigChars } = peer.info;
    px = await slowLine(py, peer.port, STALL);

    // ── 1 · before: the list in one frame ─────────────────────────────────
    // A bare socket that asks the way every build before #726 did — no parts —
    // and keeps sending its ping every second without ever giving up on the
    // socket, so that what is seen is the daemon's side of it. (`src/ws.ts`
    // of then gave up first, on its unanswered heartbeat, at the same 20 s:
    // the phone's "reconnected reason=probe" lines.)
    let mark = peer.log.length;
    const bare = new WebSocket(`ws://127.0.0.1:${px.port}/ws?token=${encodeURIComponent(token)}`);
    let n = 10;
    let pinger = null;
    let got = null;
    bare.onmessage = (m) => { if (String(m.data).startsWith('{"id": 2,')) got = String(m.data).length; };
    bare.onopen = () => {
      bare.send(JSON.stringify({ id: 2, type: 'chat.list', data: { include_archived: true } }));
      pinger = setInterval(() => { try { bare.send(JSON.stringify({ id: ++n, type: 'ping', data: {} })); } catch {} }, 1000);
    };
    const line = await until(() => drops(peer.log.slice(mark))[0], 60000);
    clearInterval(pinger);
    try { bare.close(); } catch {}
    check('before: the daemon drops a socket that takes the list in one frame', !!line && got === null,
      peer.log.slice(mark).filter((l) => /disconnected|took over/.test(l)).join(' | ') || `no drop in 60 s; list ${got}`);
    check('before: the drop line names the list, its size and what was sent before it',
      !!line && /chat\.list ok/.test(line) && /stuck_bytes=\d+/.test(line) && /sent_bytes=\d+/.test(line), line);
    if (line) console.log(`  before: ${line.replace(/^.*?WARNING /, '')}`);
    px.rate(RATE);

    // ── 2 · after: the same list, in parts ────────────────────────────────
    const phone = kit.phone();
    phones.push(phone);
    await phone.ask('connect', { port: px.port, token, chat });
    await phone.ask('check', {}, 30000);
    mark = peer.log.length;
    const heardAt = phone.heard.length;
    const r = await phone.ask('call', { type: 'chat.list', data: { include_archived: true }, ms: 180000 }, 200000);
    check('after: the whole list arrives', r.ok && r.chats >= CHATS, JSON.stringify(r));
    // Without this, 'no drop' below could pass on a line fast enough for the
    // list in one frame, and not tell the parts from the old way.
    check('after: the list came in parts, none of them near the whole list',
      r.ok && r.parts > 1 && r.biggest < r.chars / 4, `${r.parts} parts, biggest frame ${r.biggest} of ${r.chars}`);
    check('after: it took longer than the daemon gives one send, so the old way would have dropped it',
      r.ok && r.ms > 20000, `${r.ms} ms`);
    const after = peer.log.slice(mark);
    check('after: no slow_send drop', drops(after).length === 0 && !after.some((l) => /slow_send/.test(l)),
      drops(after).join(' | '));
    const links = phone.heard.slice(heardAt).filter((m) => m.kind === 'link' || m.kind === 'status');
    check('after: the same socket throughout, never offline', links.length === 0, JSON.stringify(links));
    const c = await phone.ask('check', {}, 30000);
    check('after: the phone is answered at once when the list is in', c.ms < 3000, `${c.ms} ms`);

    // ── 3 · a multi-MB timeline ───────────────────────────────────────────
    px.rate(FAST);
    mark = peer.log.length;
    const t = await phone.ask('call', { type: 'chat.get', data: { chat_id: big, since_seq: 0, limit: 2000 }, ms: 120000 }, 150000);
    check('timeline: a 3 MB chat.get arrives', t.ok && t.chars > 3 * 1024 * 1024, JSON.stringify(t));
    check('timeline: every character of tool output in it, nothing cut', t.output === bigChars,
      `${t.output} of ${bigChars}`);
    check('timeline: no slow_send drop', drops(peer.log.slice(mark)).length === 0, drops(peer.log.slice(mark)).join(' | '));
  } finally {
    for (const p of phones) await p.close();
    if (px) await px.close();
    await peer.close();
  }
}

run().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) { console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${name}`); if (!ok) failed++; }
  console.log(failed ? `\n${failed} failed` : `\nall ${checks.length} passed`);
  process.exit(failed ? 1 : 0);
}, (e) => { console.error(e); process.exit(1); });
