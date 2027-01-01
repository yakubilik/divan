#!/usr/bin/env node
/** A voice call from the panel in a real browser, timed the way a caller
 *  hears it: `daemon/scripts/talk_phone.py`'s number, last word to first
 *  sound, for the web panel.
 *
 *     node scripts/e2e-call-browser.mjs '<panel url>' first.wav [second.wav [third.wav]] \
 *         [--home <DIVAN_HOME>] [--shots <dir>]
 *
 *  Not part of `npm test`: it needs a running daemon with calls on and its
 *  talk engine warm, Claude signed in on that computer, and a Chrome. A
 *  throwaway daemon does: build the panel (`npm run build`), then
 *
 *     printf 'talk = true\nauto_update = false\n' > /tmp/d/config.toml
 *     cd daemon && DIVAN_HOME=/tmp/d DIVAN_PORT=8931 .venv/bin/python -m divan serve --bind 127.0.0.1
 *     DIVAN_HOME=/tmp/d DIVAN_PORT=8931 .venv/bin/python -m divan web --no-open
 *
 *  (`talk_engine = "<socket>"` in that config.toml borrows an engine that is
 *  already up instead of loading the models again.) Each recording is one
 *  thing the caller says, 16 kHz mono 16-bit (`afconvert -f WAVE -d
 *  LEI16@16000 -c 1`); every one is a turn the computer answers with Claude,
 *  so keep them few.
 *
 *  The recordings are the microphone, and the speaker is a recorder. A
 *  headless browser started from a background session on a Mac gets no audio
 *  device (`getUserMedia` waits for a permission no one can give, and an
 *  `AudioContext` never starts), so the page is given both before its own
 *  code runs: an `AudioContext` whose clock is the page's, a microphone that
 *  hands the panel silence, and a recording when it is asked to, 128 samples
 *  at a time at the pace they were spoken, and a speaker that writes down
 *  when every piece of answer was scheduled to sound and how loud it was.
 *  Everything between is the panel's (`lib/call.ts`, the call window) and the
 *  daemon's: the frames, the socket, the engine, Claude, the voice.
 *
 *  The call is placed by a mouse press on the Machines page's Call button.
 *  Each recording is said once the computer has finished speaking, and the
 *  call is hung up after the last answer. Measured, on the capture clock:
 *
 *  · press to `ready`, and to the greeting's first sound;
 *  · for each answer, the caller's last word (the recording's last loud 20 ms)
 *    to its first sound at the speaker, and the panel's own `first` (counted
 *    from where the computer put the end of speech, `eos_t`);
 *  · the frames sent: numbered from 1 with no gap, 20 ms apart.
 *
 *  With `--home`, the call's line in that daemon's `logs/talk.jsonl` is
 *  printed as well: the computer's own numbers for the same turns. */
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const args = process.argv.slice(2);
const opt = (name) => { const i = args.indexOf(name); if (i < 0) return null; const v = args[i + 1]; args.splice(i, 2); return v; };
const home = opt('--home');
const shotsArg = opt('--shots');
const [panel, ...wavs] = args;
if (!panel || !wavs.length || wavs.length > 3) {
  console.error('usage: e2e-call-browser.mjs <panel url> <said.wav> [said.wav [said.wav]] [--home dir] [--shots dir]');
  process.exit(2);
}
const shots = shotsArg ? resolve(shotsArg) : null;
const chrome = [
  process.env.CHROME,
  '/opt/browsers/chrome-bin',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

/** A recording's samples, off its RIFF chunks. */
function readWav(path) {
  const b = readFileSync(path);
  let fmt = null;
  for (let at = 12; at + 8 <= b.length;) {
    const id = b.toString('ascii', at, at + 4);
    const size = b.readUInt32LE(at + 4);
    if (id === 'fmt ') fmt = { channels: b.readUInt16LE(at + 10), rate: b.readUInt32LE(at + 12), bits: b.readUInt16LE(at + 22) };
    if (id === 'data') {
      if (!fmt || fmt.channels !== 1 || fmt.rate !== 16000 || fmt.bits !== 16) break;
      return b.subarray(at + 8, at + 8 + size);
    }
    at += 8 + size + (size % 2);
  }
  console.error(`${path}: needs 16 kHz mono 16-bit PCM (afconvert -f WAVE -d LEI16@16000 -c 1)`);
  process.exit(2);
}
const recordings = wavs.map((p) => readWav(resolve(p)));
/** First and last loud 20 ms of a recording, in ms: where the words are. */
const spans = recordings.map((data) => {
  const s = new Int16Array(data.buffer.slice(data.byteOffset, data.byteOffset + data.length));
  const loud = [];
  for (let f = 0; (f + 1) * 320 <= s.length; f++) {
    let peak = 0;
    for (let i = f * 320; i < (f + 1) * 320; i++) peak = Math.max(peak, Math.abs(s[i]));
    if (peak > 1200) loud.push(f);
  }
  return { ms: Math.round(s.length / 16), speech: loud.length ? [loud[0] * 20, (loud.at(-1) + 1) * 20] : [0, 0] };
});

/** The latencies the page's audio context says it has: what the panel adds to
 *  a sound's time to put it on the capture clock. */
const OUT_LATENCY = 0.02;
const IN_LATENCY = 0.01;

const WATCH = `(() => {
  const rec = window.__call = { talk: [], sent: [], up: [], down: 0, out: [], mic: [], cues: [], said: [] };
  const now = () => performance.now();
  const phrases = ${JSON.stringify(recordings.map((r) => r.toString('base64')))}.map((b64) => {
    const raw = atob(b64);
    const pcm = new Int16Array(raw.length / 2);
    for (let i = 0; i < pcm.length; i++) pcm[i] = ((raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8)) << 16) >> 16;
    return pcm;
  });
  let wanted = null;
  let speaking = null;
  window.__say = (i) => { wanted = i; };

  navigator.mediaDevices.getUserMedia = async (asked) => {
    rec.mic.push({ ev: 'asked', at: now(), asked });
    const track = { kind: 'audio', stopped: false, getSettings: () => ({ latency: ${IN_LATENCY} }),
      stop() { if (!this.stopped) rec.mic.push({ ev: 'closed', at: now() }); this.stopped = true; } };
    return { track, getTracks: () => [track], getAudioTracks: () => [track] };
  };
  window.AudioContext = class {
    constructor() {
      this.sampleRate = 48000; this.t0 = now(); this.state = 'running';
      rec.t0ms = this.t0;
      this.outputLatency = ${OUT_LATENCY}; this.baseLatency = 0.005;
      this.destination = { speaker: true }; this.audioWorklet = { addModule: async () => {} };
    }
    get currentTime() { return (now() - this.t0) / 1000; }
    createMediaStreamSource(stream) { return { connect: (node) => node.play(stream, this) }; }
    createBuffer(channels, length, rate) {
      const data = new Float32Array(length);
      return { length, sampleRate: rate, getChannelData: () => data };
    }
    createBufferSource() {
      const ctx = this;
      const s = {
        buffer: null, rec: null, connect() {},
        start(at) {
          const d = s.buffer.getChannelData(0);
          let peak = 0;
          for (let i = 0; i < d.length; i += 4) peak = Math.max(peak, Math.abs(d[i]));
          s.rec = { at, n: d.length, rate: s.buffer.sampleRate, peak, given: ctx.currentTime, stopped: null };
          rec.out.push(s.rec);
        },
        stop() { if (s.rec && s.rec.stopped === null) s.rec.stopped = ctx.currentTime; },
      };
      return s;
    }
    resume() { return Promise.resolve(); }
    close() { this.state = 'closed'; return Promise.resolve(); }
  };
  window.AudioWorkletNode = class {
    constructor() { this.port = { onmessage: null }; }
    play(stream, ctx) {
      rec.mic.push({ ev: 'open', at: now() });
      let given = 0;
      // The context's own clock decides how much has been heard; a block is
      // handed over once its last sample has, as a worklet does, with the
      // frame it begins at. The recordings are 16 kHz: each sample is held
      // for three of the context's.
      this.timer = setInterval(() => {
        if (stream.track.stopped || ctx.state === 'closed') { clearInterval(this.timer); return; }
        const due = Math.floor(ctx.currentTime * 48000);
        while (given + 128 <= due) {
          const block = new Float32Array(128);
          for (let i = 0; i < 128; i++) {
            if (!speaking && wanted !== null) {
              speaking = { i: wanted, pos: 0 };
              rec.said.push({ i: wanted, from48: given + i, at: now() });
              wanted = null;
            }
            if (!speaking) continue;
            const pcm = phrases[speaking.i];
            const k = Math.floor(speaking.pos / 3);
            speaking.pos += 1;
            if (k < pcm.length) { block[i] = pcm[k] / 32768; continue; }
            rec.said.at(-1).to48 = given + i;
            speaking = null;
          }
          this.port.onmessage?.({ data: { block, frame: given } });
          given += 128;
        }
      }, 4);
    }
    disconnect() { clearInterval(this.timer); }
  };

  const WS = window.WebSocket;
  window.WebSocket = class extends WS {
    constructor(url, protocols) {
      super(url, protocols);
      if (!String(url).includes('/talk')) return;
      this.__talk = true;
      rec.talk.push({ t: 'dial', at: now(), url: String(url).replace(/token=[^&]+/, 'token=…') });
      this.addEventListener('message', (e) => {
        if (typeof e.data === 'string') rec.talk.push({ ...JSON.parse(e.data), at: now() });
        else rec.down += 1;
      });
      this.addEventListener('close', (e) => rec.talk.push({ t: 'closed', code: e.code, at: now() }));
    }
    send(data) {
      if (this.__talk) {
        if (typeof data === 'string') rec.sent.push({ ...JSON.parse(data), at: now() });
        else {
          const v = new DataView(data);
          rec.up.push({ kind: v.getUint8(0), seq: v.getUint32(1), t: v.getUint32(5), bytes: data.byteLength });
        }
      }
      return super.send(data);
    }
  };
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    rec.cues.push({ src: String(this.src).split('/').pop(), at: now() });
    return play.call(this).catch(() => {});
  };
  addEventListener('click', (e) => { if (e.target.closest?.('[data-call-button]')) rec.press = now(); }, true);
})()`;

const profile = mkdtempSync(join(tmpdir(), 'call-browser-'));
const browser = spawn(chrome, [
  '--headless=new', '--use-mock-keychain', '--no-first-run', '--no-default-browser-check', '--remote-debugging-port=0',
  `--user-data-dir=${profile}`, '--window-size=1280,860', '--mute-audio',
  '--autoplay-policy=no-user-gesture-required',
  '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  'about:blank',
], { stdio: ['ignore', 'ignore', 'pipe'] });
const endpoint = await new Promise((done) => {
  let buf = '';
  browser.stderr.on('data', (d) => { buf += d; const m = buf.match(/ws:\/\/[^\s]+/); if (m) done(m[0]); });
});
const ws = new WebSocket(endpoint);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const waiting = new Map();
ws.onmessage = (e) => { const m = JSON.parse(e.data); const w = waiting.get(m.id); if (w) { waiting.delete(m.id); w(m.result ?? m.error); } };
const cdp = (method, params = {}, sessionId) => new Promise((done) => {
  const n = ++id; waiting.set(n, done); ws.send(JSON.stringify({ id: n, method, params, sessionId }));
});
const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
const page = (m, p) => cdp(m, p, sessionId);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (expr) => (await page('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }))?.result?.value;
async function until(expr, ms = 20000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await js(expr)) return true; await sleep(50); }
  return false;
}
async function press(selector) {
  const r = await js(`(() => { const b = document.querySelector(${JSON.stringify(selector)}); if (!b) return null;
    b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
  if (!r) throw new Error(`nothing to press: ${selector}`);
  for (const type of ['mousePressed', 'mouseReleased']) {
    await page('Input.dispatchMouseEvent', { type, x: r.x, y: r.y, button: 'left', clickCount: 1 });
  }
}
async function shoot(name) {
  if (!shots) return;
  mkdirSync(shots, { recursive: true });
  const png = await page('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(shots, name), Buffer.from(png.data, 'base64'));
  console.log(`  · ${join(shots, name)}`);
}
/** Every utterance the computer finished has been played to its end, the
 *  call is listening, and nothing has sounded for `ms`. */
const quiet = (ms) => `(() => { const r = window.__call;
  const told = r.talk.filter((m) => m.t === 'utt_end' && !m.cut).map((m) => m.utt);
  const played = new Set(r.sent.filter((m) => m.t === 'played').map((m) => m.utt));
  return told.length > 0 && told.every((u) => played.has(u))
    && document.querySelector('[data-call-window]')?.dataset.callPhase === 'listening'
    && (r.lastOut ?? 0) + ${ms} < performance.now(); })()`;

const ms = (x) => (x == null ? null : Math.round(x));
let failed = false;
const exchanges = [];
try {
  await page('Page.enable');
  await page('Page.addScriptToEvaluateOnNewDocument', { source: WATCH });
  await page('Emulation.setDeviceMetricsOverride', { width: 1280, height: 860, deviceScaleFactor: 1, mobile: false });
  const u = new URL(panel);
  await page('Page.navigate', { url: `${u.origin}/machine/machines${u.hash}` });
  if (!(await until(`!!document.querySelector('[data-call-button="general"]')`, 30000))) {
    throw new Error('no Call button on the Machines page: is talk on, and the engine able to run?');
  }
  await sleep(1500);
  await shoot('machines-call-button.png');

  // Every piece scheduled is remembered with when it ends, on the page's clock.
  await js(`(() => { const r = window.__call; const push = r.out.push.bind(r.out);
    r.out.push = (o) => { r.lastOut = Math.max(r.lastOut ?? 0, performance.now() + (o.at + o.n / o.rate - o.given) * 1000); return push(o); }; })()`);
  await press('[data-call-button="general"]');
  if (!(await until(`window.__call.talk.some((m) => m.t === 'ready')`, 20000))) {
    throw new Error(`the call never said ready: ${JSON.stringify(await js('window.__call.talk.slice(-4)'))}`);
  }
  // The greeting, played out, and a moment of quiet.
  if (!(await until(quiet(800), 30000))) throw new Error('the greeting was never played to its end');

  for (let i = 0; i < recordings.length; i++) {
    const before = await js('window.__call.talk.length');
    await js(`window.__say(${i})`);
    await until(`window.__call.said[${i}]?.to48 != null`, spans[i].ms + 5000);
    const answered = await until(`(() => { const r = window.__call;
      const asked = r.said[${i}].from48 / 48;
      const answer = r.talk.slice(${before}).find((m) => m.t === 'utt' && m.eos_t != null && m.eos_t >= asked);
      return r.talk.slice(${before}).some((m) => m.t === 'bye' || m.t === 'closed')
        || (answer && r.sent.some((m) => m.t === 'played' && m.utt === answer.utt)); })()`, 40000);
    const r = await js('window.__call');
    const said = r.said[i];
    const asked = said.from48 / 48;
    const lastWord = asked + spans[i].speech[1];
    const fresh = r.talk.slice(before);
    const answer = fresh.find((m) => m.t === 'utt' && m.eos_t != null && m.eos_t >= asked);
    const first = answer && r.sent.find((m) => m.t === 'first' && m.utt === answer.utt);
    // The first piece scheduled after the answer's `utt` came: when it sounds, on the capture clock.
    const piece = answer && r.out.find((o) => o.given * 1000 + r.t0ms >= answer.at - 5);
    const heardAt = piece ? (piece.at + OUT_LATENCY + IN_LATENCY) * 1000 : null;
    const you = fresh.filter((m) => m.t === 'caption' && m.who === 'you' && (m.final || m.dropped)).map((m) => m.text + (m.dropped ? ` [${m.dropped}]` : ''));
    const divan = fresh.filter((m) => m.t === 'caption' && m.who === 'divan' && m.final).map((m) => m.text);
    const row = {
      answered,
      last_word_ms: ms(lastWord),
      eos_t: answer?.eos_t ?? null,
      first_sound_ms: ms(heardAt != null ? heardAt - lastWord : null),
      panel_first_ms: first?.ms ?? null,
      panel_first_t_ms: first?.t_ms ?? null,
      heard: you,
      said: divan,
      // A farewell is answered with `bye`, and the goodbye said before it has
      // no end of speech to time from.
      ended: fresh.find((m) => m.t === 'bye' || m.t === 'closed')?.reason ?? null,
    };
    exchanges.push(row);
    console.log(`exchange ${i + 1}`, JSON.stringify(row));
    if (i === 0) await shoot('call-window.png');
    if (fresh.some((m) => m.t === 'bye' || m.t === 'closed')) break;
    if (i + 1 < recordings.length && !(await until(quiet(800), 30000))) throw new Error('the answer was never played to its end');
  }
  await shoot('call-window-end.png');
  if (await js(`!!document.querySelector('[data-call-window][data-call-phase]:not([data-call-phase="ended"])')`)) {
    await press('[data-call-window] footer button:last-child');
  }
  await until(`window.__call.talk.some((m) => m.t === 'closed') || document.querySelector('[data-call-phase="ended"]')`, 5000);
  await sleep(500);

  const r = await js('window.__call');
  const dial = r.talk.find((m) => m.t === 'dial');
  const ready = r.talk.find((m) => m.t === 'ready');
  const hello = r.sent.find((m) => m.t === 'hello');
  const greeting = r.out[0];
  const frames = r.up;
  const inOrder = frames.every((f, k) => f.kind === 1 && f.seq === k + 1 && f.bytes === 9 + 640
    && (k === 0 || f.t - frames[k - 1].t === 20));
  console.log('\nthe call');
  console.log(`  hello                     ${JSON.stringify(hello && { kind: hello.kind, lang: hello.lang, codecs: hello.codecs })}`);
  console.log(`  dialled                   ${dial?.url}`);
  console.log(`  press to ready            ${ms(ready && r.press && ready.at - r.press)} ms (codec ${ready?.codec})`);
  console.log(`  press to greeting sound   ${ms(greeting && r.press && (greeting.at + OUT_LATENCY) * 1000 + r.t0ms - r.press)} ms`);
  console.log(`  frames up                 ${frames.length}, numbered from 1 with no gap and 20 ms apart: ${inOrder}`);
  console.log(`  frames down               ${r.down}; pieces scheduled ${r.out.length}`);
  console.log(`  first / played sent       ${r.sent.filter((m) => m.t === 'first').length} / ${r.sent.filter((m) => m.t === 'played').length}`);
  console.log(`  ended                     ${JSON.stringify(r.talk.filter((m) => m.t === 'bye' || m.t === 'closed').map((m) => m.reason ?? m.code))}`);
  for (const [k, row] of exchanges.entries()) {
    console.log(row.ended && row.eos_t == null
      ? `  exchange ${k + 1}: the computer ended the call (${row.ended}), its goodbye untimed`
      : `  exchange ${k + 1}: last word to first sound ${row.first_sound_ms} ms (panel's own first: ${row.panel_first_ms} ms from eos_t)`);
  }
  if (home) {
    const lines = readFileSync(join(home, 'logs', 'talk.jsonl'), 'utf8').trim().split('\n');
    const call = JSON.parse(lines.at(-1));
    console.log('\nthe computer\'s line for it (logs/talk.jsonl)');
    console.log(`  ${JSON.stringify({ kind: call.kind, lang: call.lang, codec: call.codec, ended: call.ended, turns: call.turns,
      phone_ms_median: call.phone_ms_median, engine_ms_median: call.engine_ms_median, reconnects: call.reconnects, phone: call.phone })}`);
    for (const t of call.turn_log ?? []) {
      console.log(`  turn ${t.n ?? '?'}: ${JSON.stringify(Object.fromEntries(Object.entries(t).filter(([k]) =>
        ['utt', 'stt_ms', 'silence_ms', 'llm_first_ms', 'llm_ms', 'tts_first_ms', 'out_ms', 'phone_ms', 'held_ms'].includes(k))))}`);
    }
  }
  // Every exchange but a last one the computer ended with `bye` must be timed.
  const timed = exchanges.filter((e, k) => !(k === exchanges.length - 1 && e.ended && e.eos_t == null));
  failed = !ready || hello?.kind !== 'general' || hello?.codecs?.join() !== 'pcm16' || !inOrder
    || !timed.length
    || timed.some((e) => e.first_sound_ms == null || e.panel_first_ms == null);
  console.log(failed ? '\nFAILED: the call did not open, or an answer was not heard and timed' : '\nevery answer heard and timed');
} catch (e) {
  failed = true;
  console.error(e?.stack ?? e);
  console.error(JSON.stringify(await js(`({ talk: window.__call?.talk?.slice(-8), sent: window.__call?.sent?.slice(-6),
    window: document.querySelector('[data-call-window]')?.innerText, text: document.body.innerText.slice(0, 800) })`)));
  const png = await page('Page.captureScreenshot', { format: 'png' });
  if (png?.data) {
    writeFileSync(join(tmpdir(), 'call-browser-failure.png'), Buffer.from(png.data, 'base64'));
    console.error(`the page: ${join(tmpdir(), 'call-browser-failure.png')}`);
  }
} finally {
  browser.kill();
  await new Promise((r) => { browser.once('exit', r); setTimeout(r, 3000); });
  rmSync(profile, { recursive: true, force: true });
}
process.exit(failed ? 1 : 0);
