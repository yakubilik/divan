#!/usr/bin/env node
/** The panel dictating over `/talk` in a real browser, timed the way a person
 *  feels it: `daemon/scripts/dictate_phone.py`'s numbers, for the web panel.
 *
 *     node scripts/e2e-dictate-browser.mjs '<panel url>' phrase.wav [runs] [shot-dir]
 *
 *  Not part of `npm test`: it needs a running daemon whose talk engine is warm,
 *  and a Chrome. A throwaway daemon does: build the panel (`npm run build`), then
 *
 *     printf 'talk = true\ndemo = true\nauto_update = false\n' > /tmp/d/config.toml
 *     cd daemon && DIVAN_HOME=/tmp/d DIVAN_PORT=8931 .venv/bin/python -m divan serve --bind 127.0.0.1
 *     DIVAN_HOME=/tmp/d DIVAN_PORT=8931 .venv/bin/python -m divan web --no-open
 *
 *  and wait for "models ready" in /tmp/d/talk/engine.log. The recording is
 *  16 kHz mono 16-bit (`afconvert -f WAVE -d LEI16@16000 -c 1`), speech with a
 *  second of silence before it and a few after.
 *
 *  The recording is the microphone. Chrome's own fake one
 *  (`--use-file-for-fake-audio-capture`) needs the computer's audio devices,
 *  which a headless browser started from a background session on a Mac does
 *  not get (`getUserMedia` waits for a permission no one can give, and an
 *  `AudioContext` never starts). So the page is given one before its own code
 *  runs: `getUserMedia`, `AudioContext` and `AudioWorkletNode` that hand the
 *  panel the recording's samples, 128 at a time, at the pace they were
 *  spoken. Everything from there is the panel's own (`lib/dictate.ts`,
 *  `lib/talk.ts`, `lib/dictation.ts`, the composer) and the daemon's: the
 *  frames, the socket, the engine, the words and the box. What is left out is
 *  the browser's audio capture before the first sample, a few tens of
 *  milliseconds on a real microphone.
 *
 *  The taps are mouse presses on the composer's microphone button: one to
 *  start, one once the recording has played out. Measured on the page's clock,
 *  the speech's place in the recording known from the file ("loud" as
 *  dictate_phone.py takes it):
 *
 *  · tap to the start sound, tap to the microphone, tap to `ready`;
 *  · the first words in the box, from the first word spoken;
 *  · previews that arrived while the person was still speaking;
 *  · the last final's words, from the last word spoken: when they arrived,
 *    and when the box held them;
 *  · the stop tap to the stop sound, and to `done`.
 *
 *  `DICTATE_BEFORE_RUN`, if set, is a shell command run before each tap, the
 *  page ready and waiting: one that returns when the computer is quiet enough
 *  to be measured, for instance. */
import { execSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const [panel, wavArg, runsArg, shotArg] = process.argv.slice(2);
if (!panel || !wavArg) {
  console.error('usage: e2e-dictate-browser.mjs <panel url> <phrase.wav> [runs] [shot-dir]');
  process.exit(2);
}
const runs = Number(runsArg ?? 3);
const shots = shotArg ? resolve(shotArg) : null;
const chrome = [
  process.env.CHROME,
  '/opt/browsers/chrome-bin',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

/** The recording's samples, off its RIFF chunks. */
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
const data = readWav(resolve(wavArg));
const samples = new Int16Array(data.buffer.slice(data.byteOffset, data.byteOffset + data.length));
const recordingMs = Math.round(samples.length / 16);
/** First and last loud 20 ms, in ms: where the words are (dictate_phone.py's `speech_span`). */
const speech = (() => {
  const loud = [];
  for (let f = 0; (f + 1) * 320 <= samples.length; f++) {
    let peak = 0;
    for (let i = f * 320; i < (f + 1) * 320; i++) peak = Math.max(peak, Math.abs(samples[i]));
    if (peak > 1200) loud.push(f);
  }
  return loud.length ? [loud[0] * 20, (loud.at(-1) + 1) * 20] : [0, 0];
})();

/** The microphone, and a watch on everything the page does that is timed, on
 *  `performance.now()`. Installed before the panel's own code runs. */
const WATCH = `(() => {
  const rec = window.__dict = { talk: [], sent: [], frames: [], cues: [], box: [], taps: [], mic: [] };
  const now = () => performance.now();

  const raw = atob('${data.toString('base64')}');
  const pcm = new Int16Array(raw.length / 2);
  for (let i = 0; i < pcm.length; i++) pcm[i] = ((raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8)) << 16) >> 16;
  navigator.mediaDevices.getUserMedia = async () => {
    rec.mic.push({ ev: 'asked', at: now() });
    const track = { kind: 'audio', stopped: false, stop() { if (!this.stopped) rec.mic.push({ ev: 'closed', at: now() }); this.stopped = true; } };
    return { track, getTracks: () => [track], getAudioTracks: () => [track] };
  };
  window.AudioContext = class {
    constructor(o) { this.sampleRate = o?.sampleRate ?? 48000; this.state = 'suspended'; this.audioWorklet = { addModule: async () => {} }; }
    createMediaStreamSource(stream) { return { connect: (node) => node.play(stream, this) }; }
    resume() { this.state = 'running'; return Promise.resolve(); }
    close() { this.state = 'closed'; return Promise.resolve(); }
  };
  window.AudioWorkletNode = class {
    constructor() { this.port = { onmessage: null }; }
    play(stream, ctx) {
      if (ctx.sampleRate !== 16000) throw new Error('the recording is 16 kHz; the panel asked for ' + ctx.sampleRate);
      const t0 = now();
      rec.mic.push({ ev: 'open', at: t0 });
      let given = 0;
      // A block is handed over once its last sample has been spoken, as a worklet does.
      this.timer = setInterval(() => {
        if (stream.track.stopped || ctx.state === 'closed') { clearInterval(this.timer); return; }
        const due = Math.floor((now() - t0) * 16);
        while (given + 128 <= due) {
          const block = new Float32Array(128);
          for (let i = 0; i < 128; i++) block[i] = given + i < pcm.length ? pcm[given + i] / 32768 : 0;
          given += 128;
          this.port.onmessage?.({ data: block });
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
      rec.talk.push({ t: 'dial', at: now() });
      this.addEventListener('message', (e) => {
        if (typeof e.data === 'string') rec.talk.push({ ...JSON.parse(e.data), at: now() });
      });
      this.addEventListener('close', (e) => rec.talk.push({ t: 'closed', code: e.code, at: now() }));
    }
    send(data) {
      if (this.__talk) {
        if (typeof data === 'string') rec.sent.push({ ...JSON.parse(data), at: now() });
        else {
          const v = new DataView(data);
          rec.frames.push({ kind: v.getUint8(0), seq: v.getUint32(1), t: v.getUint32(5), bytes: data.byteLength, at: now() });
        }
      }
      return super.send(data);
    }
  };
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    rec.cues.push({ src: String(this.src).split('/').pop(), at: now() });
    return play.call(this);
  };
  const value = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
  Object.defineProperty(HTMLTextAreaElement.prototype, 'value', { ...value, set(v) {
    value.set.call(this, v);
    if (this.id === 'composer-in') rec.box.push({ v, at: now() });
  } });
  addEventListener('click', (e) => { if (e.target.closest?.('button[aria-pressed]')) rec.taps.push(now()); }, true);
})()`;

const profile = mkdtempSync(join(tmpdir(), 'dictate-browser-'));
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
/** The new-chat composer's microphone (`components/Composer.tsx`). */
const MIC = `document.querySelector('#composer-in')?.parentElement?.querySelector('button[aria-pressed]') ?? document.querySelector('button[aria-pressed]')`;
async function press() {
  const r = await js(`(() => { const b = ${MIC}; if (!b) return null; const r = b.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
  if (!r) throw new Error('no microphone button on the page');
  for (const type of ['mousePressed', 'mouseReleased']) {
    await page('Input.dispatchMouseEvent', { type, x: r.x, y: r.y, button: 'left', clickCount: 1 });
  }
}
/** An empty box, written the way React hears typing, and a fresh record. */
const fresh = () => js(`(() => {
  const el = document.querySelector('#composer-in');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(el, '');
  el.dispatchEvent(new Event('input', { bubbles: true }));
  for (const k of Object.keys(window.__dict)) window.__dict[k] = [];
})()`);
/** Milliseconds since the microphone opened, or -1. */
const heardFor = `(() => { const o = window.__dict.mic.find((m) => m.ev === 'open'); return o ? performance.now() - o.at : -1; })()`;

const median = (xs) => { const s = [...xs].sort((a, b) => a - b); return s.length ? s[Math.floor((s.length - 1) / 2)] : null; };
const range = (xs) => (xs.length ? `${Math.min(...xs)}-${Math.max(...xs)}` : 'n/a');
const results = [];

function measure(rec) {
  const [tap, stopTap] = rec.taps;
  const open = rec.mic.find((m) => m.ev === 'open');
  const ready = rec.talk.find((m) => m.t === 'ready');
  const dial = rec.talk.find((m) => m.t === 'dial');
  const done = rec.talk.find((m) => m.t === 'done');
  const hello = rec.sent.find((m) => m.t === 'hello');
  const early = ready ? rec.frames.filter((f) => f.at - ready.at < 2).length : 0;
  const firstWord = open.at + speech[0];
  const lastWord = open.at + speech[1];
  const words = rec.talk.filter((m) => m.t === 'words');
  const finals = words.filter((m) => m.final && m.text);
  const fin = finals.at(-1);
  const firstBox = rec.box.find((b) => b.at > tap && b.v.trim());
  const finalBox = fin && rec.box.find((b) => b.at >= fin.at && b.v.trimEnd().endsWith(fin.text.trim()));
  const cue = (src, after) => rec.cues.find((c) => c.src === src && c.at >= after);
  const startCue = cue('enter_voice_mode.mp3', tap);
  const stopCue = stopTap ? cue('exit_voice_mode.mp3', stopTap) : null;
  const ms = (x) => (x == null ? null : Math.round(x));
  return {
    hello: hello && { mode: hello.mode, codecs: hello.codecs, lang: hello.lang },
    codec: ready?.codec,
    frames: rec.frames.length,
    frames_in_order: rec.frames.every((f, i) => f.kind === 1 && f.seq === i + 1 && f.t === i * 20 && f.bytes === 9 + 640),
    frames_before_ready: early,
    tap_to_start_sound_ms: ms(startCue && startCue.at - tap),
    tap_to_mic_ms: ms(open.at - tap),
    tap_to_dial_ms: ms(dial && dial.at - tap),
    tap_to_ready_ms: ms(ready && ready.at - tap),
    daemon_open_ms: ready?.open_ms ?? null,
    first_words_in_box_ms: ms(firstBox && firstBox.at - firstWord),
    previews_while_speaking: words.filter((m) => !m.final && m.text && m.at <= lastWord).length,
    final_arrived_ms: ms(fin && fin.at - lastWord),
    final_arrived_by_eos_ms: ms(fin?.eos_t != null ? fin.at - (open.at + fin.eos_t) : null),
    final_in_box_ms: ms(finalBox && finalBox.at - lastWord),
    stop_to_stop_sound_ms: ms(stopCue && stopCue.at - stopTap),
    stop_to_done_ms: ms(done && stopTap && done.at - stopTap),
    box: rec.box.at(-1)?.v ?? '',
    timeline: words.map((m) => [ms(m.at - open.at), m.final ? 'final' : 'preview', m.text]),
  };
}

let failed = false;
try {
  await page('Page.enable');
  await page('Page.addScriptToEvaluateOnNewDocument', { source: WATCH });
  await page('Emulation.setDeviceMetricsOverride', { width: 1280, height: 860, deviceScaleFactor: 1, mobile: false });
  const u = new URL(panel);
  await page('Page.navigate', { url: `${u.origin}/${u.hash}` });
  if (!(await until(`!!(${MIC}) && !!document.querySelector('#composer-in')`, 30000))) {
    throw new Error('the panel never drew its composer and microphone');
  }
  // `host.status` (and with it `talk`) arrives after the button is drawn.
  await sleep(2500);
  console.log(`the recording: ${recordingMs} ms, speech at ${speech[0]}-${speech[1]} ms`);

  for (let run = 1; run <= runs; run++) {
    await fresh();
    await sleep(500);
    if (process.env.DICTATE_BEFORE_RUN) execSync(process.env.DICTATE_BEFORE_RUN, { stdio: 'inherit' });
    await press();
    if (!(await until(`window.__dict.talk.some((m) => m.t === 'ready')`, 10000))) {
      throw new Error(`run ${run}: /talk never said ready (talk off on the computer, or the panel used POST /dictate)`);
    }
    // Played out, and the silence after it.
    await until(`${heardFor} >= ${recordingMs}`, recordingMs + 15000);
    await press();
    await until(`window.__dict.talk.some((m) => m.t === 'done' || m.t === 'closed') && document.querySelector('button[aria-pressed="false"]:not([disabled])')`, 10000);
    await sleep(300);
    const r = measure(await js('window.__dict'));
    results.push(r);
    const { timeline, ...line } = r;
    console.log(`run ${run}`, JSON.stringify(line));
    if (run === 1) for (const [at, kind, text] of timeline) console.log(`    ${String(at).padStart(6)} ms  ${kind.padEnd(7)}  ${text}`);
  }

  if (shots) {
    // The finished state: words in the box while the microphone is still on.
    mkdirSync(shots, { recursive: true });
    await fresh();
    await sleep(300);
    if (process.env.DICTATE_BEFORE_RUN) execSync(process.env.DICTATE_BEFORE_RUN, { stdio: 'inherit' });
    await press();
    await until(`${heardFor} >= ${Math.round(speech[0] + (speech[1] - speech[0]) * 0.7)}`, recordingMs + 10000);
    const png = await page('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(shots, 'panel-dictation.png'), Buffer.from(png.data, 'base64'));
    console.log(`  · ${join(shots, 'panel-dictation.png')}`);
    await press();
    await until(`document.querySelector('button[aria-pressed="false"]:not([disabled])')`, 10000);
  }

  // `0` runs: the picture only.
  if (results.length) {
    const col = (k) => results.map((r) => r[k]).filter((v) => v != null);
    console.log(`\n${results.length} runs`);
    for (const k of ['tap_to_start_sound_ms', 'tap_to_mic_ms', 'tap_to_ready_ms', 'daemon_open_ms', 'frames_before_ready',
      'first_words_in_box_ms', 'previews_while_speaking', 'final_arrived_ms', 'final_arrived_by_eos_ms', 'final_in_box_ms',
      'stop_to_stop_sound_ms', 'stop_to_done_ms']) {
      console.log(`  ${k.padEnd(26)} ${range(col(k)).padEnd(12)} median ${median(col(k))}`);
    }
    const worst = Math.max(...col('final_in_box_ms'));
    failed = !results.every((r) => r.hello?.mode === 'dictate' && r.codec === 'pcm16' && r.frames_in_order && r.final_in_box_ms != null)
      || worst > 1000;
    console.log(failed ? '\nFAILED: a run did not dictate over /talk in order, or its final took over a second'
      : `\nevery final in the box within ${worst} ms of the last word`);
  }
} catch (e) {
  failed = true;
  console.error(e?.stack ?? e);
  // What the page was doing, to read the failure by.
  console.error(JSON.stringify(await js(`({ dict: window.__dict && Object.fromEntries(Object.entries(window.__dict).map(([k, v]) => [k, v.slice(-5)])),
    mic: (${MIC})?.outerHTML?.slice(0, 300), text: document.body.innerText.slice(0, 1500) })`)));
  const png = await page('Page.captureScreenshot', { format: 'png' });
  if (png?.data) {
    writeFileSync(join(tmpdir(), 'dictate-browser-failure.png'), Buffer.from(png.data, 'base64'));
    console.error(`the page: ${join(tmpdir(), 'dictate-browser-failure.png')}`);
  }
} finally {
  browser.kill();
  await new Promise((r) => { browser.once('exit', r); setTimeout(r, 3000); });
  rmSync(profile, { recursive: true, force: true });
}
process.exit(failed ? 1 : 0);
