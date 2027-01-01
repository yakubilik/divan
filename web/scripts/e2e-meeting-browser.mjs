#!/usr/bin/env node
/** A meeting recorded in a real browser, with the connection cut halfway.
 *
 *     node scripts/e2e-meeting-browser.mjs '<panel url>' meeting.wav [offline seconds]
 *
 *  Not part of `npm test`: it needs a running daemon that can transcribe and a
 *  Chrome. A throwaway daemon does (see e2e-dictate-browser.mjs for starting
 *  one and getting the panel url); without a signed-in Claude account its
 *  summary fails and the script says so. The recording, 16 kHz mono 16-bit,
 *  is the microphone, given to the page the way e2e-dictate-browser.mjs does,
 *  and played at the pace it was spoken: make it longer than two minutes to
 *  see a piece cut at a pause.
 *
 *  What it checks: the meeting starts, the network goes away for a while in
 *  the middle and the recording carries on, the pieces recorded meanwhile are
 *  sent once it is back, the end is sent, this browser's copy is cleared, and
 *  the computer has every second of it written down and summed up. Where the
 *  computer has people of its Divan to pick, every one of them is picked as in
 *  the room before it starts, and the summary and the decisions come as PDFs
 *  (MEETING_PDFS=<dir> keeps them). */
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const [panel, wavArg, offlineArg] = process.argv.slice(2);
if (!panel || !wavArg) {
  console.error('usage: e2e-meeting-browser.mjs <panel url> <meeting.wav> [offline seconds]');
  process.exit(2);
}
const offlineS = Number(offlineArg ?? 30);
const chrome = [process.env.CHROME, '/opt/browsers/chrome-bin'].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

const b = readFileSync(resolve(wavArg));
const at = b.indexOf('data');
const pcm = b.subarray(at + 8, at + 8 + b.readUInt32LE(at + 4));
const seconds = pcm.length / 32000;
const url = new URL(panel);
const token = new URLSearchParams(url.hash.slice(1)).get('t');

/** The microphone: the recording's samples, 128 at a time, at the pace spoken. */
const MIC = `(() => {
  const raw = atob('${pcm.toString('base64')}');
  const pcm = new Int16Array(raw.length / 2);
  for (let i = 0; i < pcm.length; i++) pcm[i] = ((raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8)) << 16) >> 16;
  navigator.mediaDevices.getUserMedia = async () => {
    const track = { kind: 'audio', stopped: false, stop() { this.stopped = true; } };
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
      const t0 = performance.now();
      let given = 0;
      this.timer = setInterval(() => {
        if (stream.track.stopped || ctx.state === 'closed') { clearInterval(this.timer); return; }
        const due = Math.floor((performance.now() - t0) * 16);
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
})()`;

const profile = mkdtempSync(join(tmpdir(), 'meeting-browser-'));
const browser = spawn(chrome, [
  '--headless=new', '--use-mock-keychain', '--no-first-run', '--no-default-browser-check', '--remote-debugging-port=0',
  `--user-data-dir=${profile}`, '--window-size=1280,900', '--mute-audio',
  '--disable-background-timer-throttling', '--disable-renderer-backgrounding', 'about:blank',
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
const js = async (expr) => (await page('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }))?.result?.value;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (what, expr, ms) => {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(250)) if (await js(expr)) return;
  throw new Error(`timed out waiting for ${what}`);
};
// By where a button is, not what it says: the panel may be in any language.
const NEW = '.dv-meet-head button';
const PEOPLE = '.dv-meet-people button';
const START = '.dv-meet-section .dv-meet-actions button';
const END = '.dv-meet-live-main button';
const has = (sel) => `!!document.querySelector(${JSON.stringify(sel)})`;
const click = async (sel) => {
  if (!await js(`(() => { const b = document.querySelector(${JSON.stringify(sel)}); b?.click(); return !!b; })()`)) {
    throw new Error(`nothing at ${sel} on the page`);
  }
};
const say = (m) => console.log(`${new Date().toISOString().slice(11, 19)} ${m}`);
const api = async (path) => (await fetch(`${url.origin}/meeting/${path}`, { headers: { Authorization: `Bearer ${token}` } })).json();

let failed = false;
try {
  await page('Page.enable');
  await page('Network.enable');
  await page('Page.addScriptToEvaluateOnNewDocument', { source: MIC });
  await page('Page.navigate', { url: `${url.origin}/meetings${url.hash}` });
  await until('the meetings page', has(NEW), 30000);
  const before = new Set((await api('list')).meetings.map((m) => m.id));
  await click(NEW);
  await until('the recording or who is in it', `${has(END)} || ${has(PEOPLE)}`, 15000);
  if (await js(has(PEOPLE))) {
    const n = await js(`(() => { const b = [...document.querySelectorAll(${JSON.stringify(PEOPLE)})];
      b.forEach((x) => x.click()); return b.length; })()`);
    say(`${n} people picked as in the room`);
    await click(START);
  }
  await until('the recording', has(END), 15000);
  say(`recording ${seconds.toFixed(0)} s; offline from 20 s for ${offlineS} s`);
  await sleep(20000);
  await page('Network.emulateNetworkConditions', { offline: true, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
  say('offline');
  await sleep(offlineS * 1000);
  await page('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
  say('online');
  await sleep(Math.max(0, (seconds - 20 - offlineS) * 1000 + 1500));
  await click(END);
  await until('the recording to stop', `!${has(END)}`, 15000);
  say('ended');
  const started = Date.now();
  let m;
  for (;;) {
    m = (await api('list')).meetings.find((x) => !before.has(x.id));
    if (m && (m.status === 'done' || m.failed)) break;
    if (Date.now() - started > 300000) throw new Error(`not written down in 5 minutes: ${JSON.stringify(m)}`);
    await sleep(1000);
  }
  say(`end to ${m.status}${m.failed ? ' (summary failed)' : ''} in ${((Date.now() - started) / 1000).toFixed(1)} s`);
  const full = await api(`get?id=${m.id}`);
  const kept = await js(`new Promise((done) => { const r = indexedDB.open('divan-meetings'); r.onsuccess = () => {
    const tx = r.result.transaction(['meetings', 'pieces']); let n = 0;
    tx.objectStore('meetings').count().onsuccess = (e) => { n += e.target.result; };
    tx.objectStore('pieces').count().onsuccess = (e) => { n += e.target.result; };
    tx.oncomplete = () => done(n); }; })`);
  console.log(`pieces ${full.received}, written ${full.written}, ${full.seconds} s of ${seconds.toFixed(1)} s, `
    + `${full.lines.length} lines, ${Object.keys(full.speakers).length} voices, ${full.notes.length} notes, left in the browser: ${kept}`);
  for (const l of full.lines) console.log(`  ${l.start.toFixed(1).padStart(6)} S${l.speaker + 1}: ${l.text}`);
  console.log(full.summary || '(no summary)');
  console.log(`participants: ${full.participants.map((p) => p.name).join(', ') || 'none'}`);
  console.log(`decisions:\n${full.decisions ?? '(none written)'}`);
  for (const kind of ['summary', 'decisions']) {
    if (m.failed || (kind === 'decisions' && full.decisions === null)) continue;
    const r = await fetch(`${url.origin}/meeting/pdf?id=${m.id}&kind=${kind}`, { headers: { Authorization: `Bearer ${token}` } });
    const pdf = Buffer.from(await r.arrayBuffer());
    if (!r.ok || pdf.subarray(0, 4).toString() !== '%PDF') { failed = true; console.error(`FAIL: no ${kind} PDF (${r.status})`); continue; }
    if (process.env.MEETING_PDFS) writeFileSync(join(process.env.MEETING_PDFS, `${kind}.pdf`), pdf);
    say(`${kind} PDF: ${pdf.length} bytes`);
  }
  if (Math.abs(full.seconds - seconds) > 2) { failed = true; console.error('FAIL: seconds missing'); }
  if (kept) { failed = true; console.error('FAIL: the browser still holds the meeting'); }
  if (m.failed) console.error('NOTE: no summary (no Claude account on this daemon?)');
} catch (e) {
  failed = true;
  console.error('FAIL:', e.message);
  // What was on the page, for whoever reads the failure: MEETING_SHOT=<file.png>.
  if (process.env.MEETING_SHOT) {
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    if (shot?.data) writeFileSync(process.env.MEETING_SHOT, Buffer.from(shot.data, 'base64'));
  }
} finally {
  const gone = new Promise((done) => browser.once('exit', done));
  browser.kill();
  await gone;
  rmSync(profile, { recursive: true, force: true, maxRetries: 5 });
}
process.exit(failed ? 1 : 0);
