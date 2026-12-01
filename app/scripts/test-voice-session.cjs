/** The phone's half of the streaming call (#150), driven against a real daemon.
 *
 *  `src/voice-session.ts` — the code the call screen runs — talks over the app's own socket client
 *  (`src/ws.ts`) to an isolated daemon (`daemon/scripts/voice_peer.py`: its own DIVAN_HOME and loopback
 *  port, the replaying recogniser and the scripted fast layer of `test_voice.py`). The native engine is a
 *  fake that runs on the wall clock: its microphone releases the bench's Turkish fixtures (synthetic, the
 *  Mac's Yelda voice; nothing recorded from a person) in 50 ms frames, mixed with what its player is
 *  playing at −24 dB — the speaker-mode echo left after cancellation that the plan's bench used — and its
 *  player plays each item in real time and reports started/done.
 *
 *  This is simulated audio. It proves the protocol, the turn handling, the barge-in budget and the
 *  resource handling; it says nothing about how the iPhone's own canceller or speaker sound.
 *
 *  Run: node scripts/test-voice-session.cjs [--json out.json]   (also folded into test-ustabasi.cjs).
 *  Needs the daemon's Python (PY, else ~/projects/divan/daemon/.venv312/bin/python, else
 *  python3); without one the checks say SKIP, and `--require-daemon` makes that a failure.
 */
const { transform } = require('sucrase');
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const root = path.join(__dirname, '..');
const repo = path.join(root, '..');
if (!require.extensions['.ts']) {
  require.extensions['.ts'] = (mod, filename) => mod._compile(transform(fs.readFileSync(filename, 'utf8'),
    { transforms: ['typescript', 'imports'], filePath: filename }).code, filename);
}
const VS = require(path.join(root, 'src/voice-session.ts'));
const { RacClient } = require(path.join(root, 'src/ws.ts'));

const RATE = 16000;
const FRAME = 800;                      // 50 ms microphone frames, as the native engine sends them
const ECHO_DB = -24;
const checks = [];
const check = (name, ok) => checks.push([name, !!ok]);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const norm = (s) => (s || '').toLocaleLowerCase('tr').replace(/[^\p{L}\p{N} ]/gu, ' ').split(/\s+/).filter(Boolean).join(' ');
const report = {};

// ── fixtures ────────────────────────────────────────────────────────────────
function readWav(file) {
  const b = fs.readFileSync(file);
  let at = 12;
  while (at < b.length) {
    const id = b.toString('ascii', at, at + 4);
    const n = b.readUInt32LE(at + 4);
    if (id === 'data') return new Int16Array(b.buffer.slice(b.byteOffset + at + 8, b.byteOffset + at + 8 + n));
    at += 8 + n;
  }
  throw new Error(`no data in ${file}`);
}

function tone(ms, db = -20, hz = 180) {
  const n = Math.round((RATE * ms) / 1000);
  const amp = 32768 * 10 ** (db / 20) * 1.41;
  const out = new Int16Array(n);
  for (let i = 0; i < n; i++) out[i] = amp * Math.sin((2 * Math.PI * hz * i) / RATE);
  return out;
}

// ── the fake native engine ──────────────────────────────────────────────────
class FakeEngine {
  constructor({ echoDb = ECHO_DB, denied = false } = {}) {
    this.echo = 10 ** (echoDb / 20);
    this.denied = denied;
    this.ls = new Set();
    this.isRunning = false;
    this.queue = [];
    this.current = null;
    this.source = [];
    this.log = [];                         // [t, what, detail]
    this.plays = [];                       // { id, t }
    this.flushes = [];
    this.startCount = 0;
    this.stopCount = 0;
    this.rng = 7;
  }
  on(l) { this.ls.add(l); return () => this.ls.delete(l); }
  emit(e) { for (const l of [...this.ls]) l(e); }
  running() { return this.isRunning; }
  async start() {
    this.startCount++;
    if (this.denied) { const e = new Error('microphone permission denied'); e.code = 'mic_denied'; throw e; }
    if (this.slow) await wait(this.slow);
    this.isRunning = true;
    this.stopsAtStart = this.stopCount;
    this.t0 = Date.now();
    this.emitted = 0;
    this.timer = setInterval(() => this.tick(), 10);
    this.log.push([Date.now(), 'start']);
  }
  stop() {
    this.stopCount++;
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    this.isRunning = false;
    this.queue = [];
    this.current = null;
    this.log.push([Date.now(), 'stop']);
  }
  play(id, pcm, rate) {
    const step = rate / RATE;
    const out = step === 1 ? pcm : Int16Array.from({ length: Math.floor(pcm.length / step) }, (_, i) => pcm[Math.floor(i * step)]);
    this.plays.push({ id, t: Date.now() });
    this.queue.push({ id, pcm: out, pos: 0 });
  }
  /** What VoiceEngine.swift's rebuild() does on AVAudioEngineConfigurationChange (a headset plugged in):
   *  the old player and everything on it is gone with no done, and only a route 'rebuilt' is said. */
  rebuild(output = 'Headphones') {
    this.queue = [];
    this.current = null;
    this.rebuilds = (this.rebuilds || 0) + 1;
    this.emit({ kind: 'route', reason: 'rebuilt', flushed: true, output });
  }
  /** What VoiceEngine.swift does about a phone call or Siri: it lets go of the audio by itself, keeps
   *  listening for the end of it, and takes the audio back by itself. */
  interrupt(began) {
    if (began) { if (this.timer) clearInterval(this.timer); this.timer = null; this.isRunning = false; this.queue = []; this.current = null; }
    this.emit({ kind: 'interruption', began });
    if (!began && this.observing()) { this.isRunning = true; this.t0 = Date.now(); this.emitted = 0; this.timer = setInterval(() => this.tick(), 10); }
  }
  /** A stopped engine observes nothing any more. */
  observing() { return this.stopCount === this.stopsAtStart; }
  report() { return { starts: this.startCount }; }
  flush() {
    this.flushes.push(Date.now());
    this.queue = [];
    this.current = null;
  }
  /** Speech into the microphone, from the next frame on; resolves with the wall time it began. */
  say(samples) {
    return new Promise((resolve) => this.source.push({ samples, pos: 0, began: resolve }));
  }
  noise() {
    this.rng = (this.rng * 1103515245 + 12345) & 0x7fffffff;
    return ((this.rng / 0x7fffffff) * 2 - 1) * 32768 * 10 ** (-62 / 20) * 1.7;
  }
  tick() {
    const due = Math.floor((Date.now() - this.t0) / 50);
    while (this.isRunning && this.emitted < due) {
      const t = this.t0 + this.emitted * 50;
      const frame = new Int16Array(FRAME);
      for (let i = 0; i < FRAME; i++) {
        let v = this.noise();
        const src = this.source[0];
        if (src) {
          if (src.pos === 0 && src.began) { src.began(t); src.began = null; }
          v += src.samples[src.pos++];
          if (src.pos >= src.samples.length) this.source.shift();
        }
        v += this.out(t) * this.echo;
        frame[i] = Math.max(-32768, Math.min(32767, Math.round(v)));
      }
      this.emitted++;
      this.emit({ kind: 'frame', pcm: frame, t_ms: t });
    }
  }
  /** One output sample; started/done events on the frame they happen in. */
  out(t) {
    if (!this.current) {
      this.current = this.queue.shift() || null;
      if (this.current) this.emit({ kind: 'playback', id: this.current.id, state: 'started', t_ms: t });
    }
    const c = this.current;
    if (!c) return 0;
    const v = c.pcm[c.pos++];
    if (c.pos >= c.pcm.length) {
      this.current = null;
      this.emit({ kind: 'playback', id: c.id, state: 'done', t_ms: t });
    }
    return v;
  }
}

/** A voice that takes 40 ms to start and speaks about 0.3 s a word, at −20 dBFS. */
const fakeVoice = {
  name: 'test',
  async *synth(text, cancelled) {
    await wait(40);
    if (cancelled()) return;
    const words = text.split(/\s+/).filter(Boolean).length;
    yield { pcm: tone(Math.max(200, words * 300)), rate: RATE };
  },
};

// ── a phone ─────────────────────────────────────────────────────────────────
/** How long `hello` may take. The isolated daemon answers its first one after
 *  probing the machine's tools, which on a loaded Mac took 21–28 s — inside the
 *  client's 30 s default only just, and past it often enough to fail the run. */
const HELLO_MS = 120_000;
async function phone(peer, device, { mode = 'talk', engine = new FakeEngine(), greeting, chatId } = {}) {
  const client = new RacClient();
  client.connect('127.0.0.1', peer.port, peer.token);
  for (let i = 0; i < 1500 && client.status !== 'online'; i++) await wait(20);   // a loaded Mac is slow to answer
  await client.call('hello', { device_name: device, lang: 'tr' }, HELLO_MS);
  const events = [];
  const told = [];
  client.on((ev) => { if (ev.event?.startsWith('voice.')) events.push({ ...ev, at: Date.now() }); });
  const realTell = client.tell.bind(client);
  client.tell = (type, data) => { if (type !== 'voice.audio') told.push({ type, data, at: Date.now() }); return realTell(type, data); };
  const calls = [];
  const realCall = client.call.bind(client);
  client.call = (type, data, ms) => { calls.push({ type, data, at: Date.now() }); return realCall(type, data, ms); };
  const wire = {
    call: (t, d, ms) => client.call(t, d, ms), tell: (t, d) => client.tell(t, d),
    on: (l) => client.on(l), onStatus: (l) => client.onLink(l), online: () => client.status === 'online',
  };
  const s = new VS.VoiceSession({ wire, engine, voice: fakeVoice, log: () => {} });
  const states = [];
  s.subscribe((sn) => { if (states[states.length - 1] !== sn.state) states.push(sn.state); });
  await s.start({ chatId, lang: 'tr-TR', client: { build: 'test', device, mode }, greeting });
  const timeline = path.join(peer.timelines, `${device}.json`);
  const spans = [];
  const p = {
    client, s, engine, events, told, calls, states,
    /** Speak a fixture into the microphone: its words go on the recogniser's timeline first. */
    async say(fx, from = 0) {
      // After whatever is still going into the microphone, so the words land where the audio does.
      while (engine.source.length) await wait(5);
      const off = s.timelineMs();
      for (const sp of fx.spans) spans.push([off + sp.start_ms - from, off + sp.end_ms - from, sp.text]);
      fs.writeFileSync(timeline, JSON.stringify(spans));
      const samples = from ? fx.samples.subarray(Math.round((from * RATE) / 1000)) : fx.samples;
      const began = await engine.say(samples);
      // The first 20 ms frame that is actually voiced (a span starts at its soft consonant, ~100 ms earlier).
      let voiced = 0;
      for (let i = 0; i + 320 <= samples.length; i += 320) {
        if (VS.frameDb(samples, i, i + 320) >= -40) { voiced = (i * 1000) / RATE; break; }
      }
      return { began, onset: began + voiced, spanOnset: began + (fx.spans[0]?.start_ms ?? 0) - from, ms: (samples.length * 1000) / RATE };
    },
    async until(pred, ms = 20000) {
      for (let t = 0; t < ms; t += 20) { if (pred()) return true; await wait(20); }
      return pred();
    },
    of: (name) => events.filter((e) => e.event === name),
    async close() { await s.stop(); client.disconnect(); },
  };
  return p;
}

const turnOf = (id) => Number(String(id).split(':')[0]);

/** No piece of a turn handed to the player after that turn was cancelled or a newer turn began. */
function staleFree(p) {
  for (const pl of p.engine.plays) {
    const turn = turnOf(pl.id);
    if (turn === 0) continue;
    const cancelled = p.events.find((e) => e.event === 'voice.cancel' && e.data.turn_id === turn);
    const newer = p.events.find((e) => (e.data.turn_id ?? 0) > turn);
    const bargeAt = p.s.barges.find((b) => b.turn === turn)?.stopped;
    for (const at of [cancelled?.at, newer?.at, bargeAt]) if (at != null && pl.t > at + 5) return `${pl.id} played ${pl.t - at} ms after its turn ended`;
  }
  return null;
}

// ── the peer ────────────────────────────────────────────────────────────────
function python() {
  const cands = [process.env.PY, path.join(os.homedir(), 'projects/divan/daemon/.venv312/bin/python'), 'python3'];
  return cands.find((c) => c && (c === 'python3' || fs.existsSync(c)));
}

function startPeer() {
  return new Promise((resolve, reject) => {
    const proc = spawn(python(), [path.join(repo, 'daemon/scripts/voice_peer.py')], { stdio: ['pipe', 'pipe', 'pipe'] });
    let out = '', err = '';
    proc.stdout.on('data', (d) => {
      out += d;
      const line = out.split('\n').find((l) => l.startsWith('{'));
      if (line) resolve({ ...JSON.parse(line), proc });
    });
    proc.stderr.on('data', (d) => { err += d; });
    proc.on('exit', (code) => reject(new Error(`voice_peer exited ${code}: ${err.slice(-800)}`)));
  });
}

function fixtures(dir) {
  const m = JSON.parse(fs.readFileSync(path.join(dir, 'manifest.json'), 'utf8'));
  const out = {};
  for (const f of m.fixtures) out[f.id] = { ...f, samples: readWav(path.join(dir, `${f.id}.wav`)) };
  return { voice: m.voice, fx: out };
}

const SPEECH = ['short-greeting', 'short-status', 'long-request', 'pause-500', 'pause-1000', 'pause-1500',
  'pause-2000', 'two-pauses', 'correction', 'correction-pause', 'tech-names', 'tech-agents'];

// ── 1 · the replay set, one phone per scenario, all at once ─────────────────
async function replay(peer, fx) {
  const phones = {};
  for (const id of [...SPEECH, 'silence']) phones[id] = await phone(peer, `replay-${id}`);
  await wait(300);
  await Promise.all(Object.entries(phones).map(([id, p]) => p.say(fx[id])));
  const longest = Math.max(...Object.keys(phones).map((id) => fx[id].duration_ms));
  await wait(longest + 1500);
  await Promise.all(Object.values(phones).map((p) => p.until(() => p.s.state === 'listening' && !p.s.playingNow(), 8000)));

  const whole = [], played = [], streamed = [], stale = [], statesOk = [], measured = [];
  for (const id of SPEECH) {
    const p = phones[id];
    const want = norm(fx[id].spans.map((sp) => sp.text).join(' '));
    const turns = p.of('voice.turn').filter((e) => norm(e.data.committed_text));
    if (turns.length !== 1 || norm(turns[0].data.committed_text) !== want) whole.push(`${id}: ${JSON.stringify(turns.map((e) => e.data.committed_text))}`);
    const tid = turns[0]?.data.turn_id;
    const says = p.of('voice.say').filter((e) => e.data.turn_id === tid);
    const lastSay = says.find((e) => e.data.last);
    const first = p.engine.plays.find((pl) => turnOf(pl.id) === tid);
    const tm = p.s.timings.get(tid);
    if (!first || !tm?.firstAudible) played.push(id);
    else if (!lastSay || !(tm.firstAudible < lastSay.at)) streamed.push(`${id}: audible ${tm.firstAudible - (lastSay?.at ?? 0)} ms vs last piece`);
    if (tm?.endToAudible != null) measured.push(tm.endToAudible);
    const bad = staleFree(p);
    if (bad) stale.push(`${id}: ${bad}`);
    // The screen's state is the daemon's: every state it showed came from a voice.state, in that order.
    const daemonStates = p.of('voice.state').map((e) => e.data.state).filter((s, i, a) => s !== a[i - 1]);
    const shown = p.states.filter((s) => s !== 'idle' && s !== 'starting');
    if (JSON.stringify(shown) !== JSON.stringify(['listening', ...daemonStates.filter((s, i) => !(i === 0 && s === 'listening'))])
        || !['hearing', 'thinking', 'speaking'].every((s) => shown.includes(s))) statesOk.push(`${id}: ${shown.join('>')} vs ${daemonStates.join('>')}`);
  }
  const quiet = phones.silence;
  check(`replay: every Turkish utterance — long, corrected, with 0.5–2 s thinking pauses — commits once and whole, never clipped (${SPEECH.length}/${SPEECH.length}) ${whole.join('; ')}`, !whole.length);
  check(`replay: silence stays silence — no transcript, no turn, nothing said or played (${quiet.of('voice.transcript').length}/${quiet.of('voice.turn').length}/${quiet.of('voice.say').length}/${quiet.engine.plays.length})`,
    !quiet.of('voice.transcript').length && !quiet.of('voice.turn').length && !quiet.of('voice.say').length && !quiet.engine.plays.length);
  check(`replay: each answer is heard before its last piece has arrived — streamed, not whole ${played.concat(streamed).join('; ')}`, !played.length && !streamed.length);
  check(`replay: no chunk of a cancelled or superseded turn is played (early replies on the pause scenarios dropped) ${stale.join('; ')}`, !stale.length);
  check(`replay: the screen's states are the session's voice.state events, through listening, hearing, thinking and speaking ${statesOk.join('; ')}`, !statesOk.length);
  const sum = VS.latencySummary(SPEECH.flatMap((id) => [...phones[id].s.timings.values()]));
  check(`replay: speech end → first audible is measured on the phone's clock for every committed turn (n=${sum.n}, median ${sum.median} ms, p95 ${sum.p95} ms)`,
    sum.n === SPEECH.length && sum.median > 0);
  check('replay: the clock offset to the daemon is measured with voice.ping',
    SPEECH.every((id) => phones[id].s.clockOffset() && Math.abs(phones[id].s.clockOffset().ms) < 1000));
  report.replay = { endToAudibleMs: measured, summary: sum, note: 'stand-in recogniser and fast layer, fake 40 ms voice: protocol and phone timing only' };
  await Promise.all(Object.values(phones).map((p) => p.close()));
}

// ── 2 · barge-in over a long answer, speaker-mode echo, then a route change ──
async function barge(peer, fx) {
  const p = await phone(peer, 'barge', { mode: 'slow' });
  try {
    await p.say(fx['short-status']);
    await p.until(() => p.engine.plays.length >= 3 && p.s.playingNow(), 15000);
    await wait(1200);                                  // well into the answer, echo going into the microphone
    const before = { barges: p.s.barges.length, hearing: p.of('voice.state').filter((e) => e.data.state === 'hearing').length };
    const answered = turnOf(p.engine.plays[p.engine.plays.length - 1].id);
    const cut = await p.say(fx['short-greeting']);     // a greeting over the answer
    await p.until(() => p.s.barges.length > before.barges, 3000);
    const b = p.s.barges[before.barges];
    const flushAt = p.engine.flushes.find((t) => t >= cut.onset - 50);
    const budget = flushAt != null ? flushAt - cut.onset : null;
    await p.until(() => p.of('voice.turn').some((e) => norm(e.data.committed_text) === norm(fx['short-greeting'].spans[0].text)), 12000);
    await p.until(() => p.s.state === 'listening' && !p.s.playingNow(), 10000);
    check(`barge-in: no barge and no new turn from the reply's own echo at ${ECHO_DB} dB before the caller spoke`,
      before.barges === 0 && before.hearing === 1);
    check(`barge-in: the player stops ${budget} ms after the caller's voice starts (≤ 300 ms; ${flushAt - cut.spanOnset} ms from the start of the word's span; detection → stop ${b ? b.stopped - b.detected : '–'} ms)`,
      b && budget != null && budget <= 300 && b.turn === answered);
    const told = p.told.find((t) => t.type === 'voice.barge');
    check(`barge-in: voice.barge carries the turn and what was heard of it (${told ? told.data.played_ms : '–'} ms), the daemon cancels that turn`,
      told && told.data.turn_id === answered && told.data.played_ms > 0
      && p.events.some((e) => e.event === 'voice.cancel' && e.data.turn_id === answered && e.data.reason === 'barge'));
    const turns = p.of('voice.turn').map((e) => norm(e.data.committed_text));
    check(`barge-in: the cut-in is captured whole as the next turn and the reply's echo never becomes one — ${JSON.stringify(turns)}`,
      turns.length === 2 && turns[1] === norm(fx['short-greeting'].spans[0].text));
    const bad = staleFree(p);
    check(`barge-in: nothing of the interrupted answer is played after the stop ${bad || ''}`, !bad
      && !p.told.some((t) => t.type === 'voice.playback' && t.data.turn_id === answered && t.data.state === 'started' && t.at > b.stopped));
    report.barge = { onsetToStopMs: budget, spanOnsetToStopMs: flushAt - cut.spanOnset, detectToStopMs: b ? b.stopped - b.detected : null, playedMs: told?.data.played_ms };

    // A headset goes in while an answer is playing. The engine rebuilds itself the way VoiceEngine.swift
    // does: the player is emptied with no done, and all that is said is route 'rebuilt'.
    const starts = p.s.starts.length;
    const stops = p.engine.stopCount;
    await p.say(fx['short-status']);
    await p.until(() => p.s.playingNow(), 12000);
    const playing = p.s.playingNow();
    const routeTurn = turnOf(p.engine.plays[p.engine.plays.length - 1].id);
    const rebuiltAt = Date.now();
    p.engine.rebuild();
    const quietNow = !p.s.playingNow();
    const stoppedTold = p.told.some((t) => t.type === 'voice.playback' && t.data.turn_id === routeTurn
      && t.data.state === 'stopped' && t.at >= rebuiltAt);
    await p.until(() => p.s.state === 'listening', 8000);
    const settled = p.s.state;
    const turnsBefore = p.of('voice.turn').length;
    await wait(300);
    await p.say(fx['short-greeting']);
    await p.until(() => p.of('voice.turn').length > turnsBefore, 12000);
    const last = p.of('voice.turn').slice(-1)[0];
    check(`route change (engine rebuilt mid-answer, no done from the player): the piece is reported stopped, nothing counts as playing, the daemon leaves "speaking" (${settled}), the same session hears the next utterance, no second voice.start (${p.s.starts.length - starts} new)`,
      playing && quietNow && stoppedTold && settled === 'listening' && p.s.starts.length === starts
      && p.engine.stopCount === stops && p.engine.running()
      && norm(last?.data.committed_text) === norm(fx['short-greeting'].spans[0].text));
    // Restarting is the engine's own (media services reset included): when it says it has failed it has tried.
    p.engine.emit({ kind: 'failed', reason: 'nomic' });
    await p.until(() => p.s.state === 'ended', 2000);
    check('engine failure: the call ends, the microphone is let go of and the daemon is told, no second voice.start',
      p.s.state === 'ended' && p.s.snapshot().ended === 'audio' && !p.engine.running() && p.engine.stopCount > stops
      && p.s.starts.length === starts && p.calls.some((c) => c.type === 'voice.stop'));
  } finally { await p.close(); }
}

// ── 3 · interruption, background and foreground, hang-up, permission ────────
async function resources(peer, fx) {
  const p = await phone(peer, 'resources', { greeting: 'Hello, listening.' });
  try {
    await p.until(() => p.told.some((t) => t.type === 'voice.playback' && t.data.turn_id === 0 && t.data.state === 'done'), 5000);
    // Order, not a clock window: ready goes out in the same tick as the first started (or earlier, at its
    // cap), so it is never later than the next message; a millisecond bound fails on a loaded machine.
    const readyAt = p.told.findIndex((t) => t.type === 'voice.ready');
    const startedAt = p.told.findIndex((t) => t.type === 'voice.playback' && t.data.state === 'started');
    check(`greeting: said by the phone on the call's own player, reported as turn 0, and voice.ready sent once it was audible (ready #${readyAt}, started #${startedAt})`,
      p.engine.plays.some((pl) => pl.id.startsWith('0:')) && p.told.filter((t) => t.type === 'voice.ready').length === 1
      && startedAt >= 0 && readyAt >= 0 && readyAt <= startedAt + 1);
    await wait(500);
    check('greeting: its echo is not heard as a turn', !p.of('voice.turn').length && !p.of('voice.state').some((e) => e.data.state === 'hearing'));

    // A phone call takes the audio session; it comes back.
    const stopsBefore = p.engine.stopCount;
    p.engine.interrupt(true);
    const releasedOnInterrupt = !p.engine.running() && p.engine.stopCount === stopsBefore;
    p.engine.interrupt(false);
    await p.until(() => p.engine.running(), 2000);
    const tookBack = p.engine.running();
    check('interruption: the engine is left to take the audio back by itself when the phone call ends, without the app coming to the front', tookBack);
    // In the background iOS stopped the engine; the app comes to the front.
    p.engine.stop();
    await p.s.foreground();
    const back = p.engine.running();
    await p.say(fx['short-greeting']);
    await p.until(() => p.of('voice.turn').length === 1, 12000);
    check(`interruption and foreground: the microphone is let go and taken back, the same session hears the next utterance, one voice.start (${p.calls.filter((c) => c.type === 'voice.start').length})`,
      releasedOnInterrupt && back && p.calls.filter((c) => c.type === 'voice.start').length === 1
      && norm(p.of('voice.turn')[0].data.committed_text) === norm(fx['short-greeting'].spans[0].text));

    // The socket drops in the middle of an answer and comes back.
    await p.until(() => p.s.playingNow(), 8000);
    const sid = p.s.sessionId;
    const dropTurn = p.s.snapshot().turn;
    p.client.ws.close();
    await p.until(() => p.s.state === 'reconnecting', 2000);
    const playsAtDrop = p.engine.plays.length;
    const flushedAtDrop = p.engine.flushes.length > 0;
    await p.until(() => p.s.starts.length === 2 && p.s.state !== 'reconnecting', 8000);
    await wait(600);
    check(`reconnect: "reconnecting" while the socket is down, the session resumed by id (${JSON.stringify(p.s.starts.map((s) => s.resumed))}), nothing of the interrupted answer replayed`,
      flushedAtDrop && p.s.sessionId === sid && p.s.starts[1]?.resumed === true
      && p.engine.plays.slice(playsAtDrop).every((pl) => turnOf(pl.id) > dropTurn) && p.states.includes('reconnecting'));

    // Hang up.
    const stopped = await p.s.stop();
    const sent = p.told.length;
    await wait(300);
    check(`hang-up: microphone and player released at once, voice.stop answered with the session's timings (${stopped?.turns?.length} turns), a second hang-up does nothing`,
      !p.engine.running() && stopped?.ok && Array.isArray(stopped.turns) && (await p.s.stop()) === null && p.told.length === sent
      && p.s.state === 'ended');
  } finally { p.client.disconnect(); }

  // Permission denied: nothing is opened on the daemon and nothing is held on the phone.
  const denied = new FakeEngine({ denied: true });
  const q = await phone(peer, 'denied', { engine: denied });
  check(`permission denied: the call ends as "denied" without a voice.start and holds no microphone (${q.calls.filter((c) => c.type === 'voice.start').length} starts)`,
    q.s.snapshot().ended === 'denied' && !q.calls.some((c) => c.type === 'voice.start') && !denied.running());
  q.client.disconnect();

  await starting(peer);

  // Starting twice is one session.
  const r = await phone(peer, 'twice');
  await r.s.start({ lang: 'tr-TR', client: { build: 'test', device: 'twice' } });
  check('a second start on a call that is up does not open a second session',
    r.calls.filter((c) => c.type === 'voice.start').length === 1);
  await r.close();
}

/** A session on a wire that is only looked at: what it asks, and when it is answered. */
function loose({ engine = new FakeEngine(), answer = async () => ({ session_id: 's1', turn_id: 0 }), peer = { id: 'mac' } } = {}) {
  const calls = [];
  const status = new Set();
  const wire = {
    call: async (type, data) => {
      calls.push({ type, data });
      if (type === 'voice.start') return answer(data);
      if (type === 'voice.ping') return { t_client_ms: data.t_client_ms, t_server_ms: Date.now() };
      return {};
    },
    tell: (type, data) => { calls.push({ type, data }); }, on: () => () => {},
    onStatus: (l) => { status.add(l); return () => status.delete(l); }, online: () => true, peer: () => peer.id,
  };
  const s = new VS.VoiceSession({ wire, engine, voice: fakeVoice, log: () => {} });
  return { s, engine, calls, status, of: (t) => calls.filter((c) => c.type === t) };
}
const OPTS = { lang: 'tr-TR', client: { build: 'test', device: 'loose' } };

/** Placing a call, and giving up on it half way; being switched to another computer; audio that cannot be had. */
async function starting(peer) {
  // The ring and the pickup are the engine's own, in order, and the session is opened after them.
  const ringing = loose();
  const tones = [{ id: 'ring', pcm: tone(200), rate: RATE }, { id: 'pickup', pcm: tone(60), rate: RATE }];
  const up = ringing.s.start({ ...OPTS, tones, greeting: 'Hello.' });
  await wait(120);
  const early = ringing.of('voice.start').length;
  await up;
  await wait(400);
  check(`placing: the ring and the pickup are played by the call's own engine, then the session is opened, then the greeting (${ringing.engine.plays.map((p) => p.id).join(', ')})`,
    early === 0 && ringing.of('voice.start').length === 1
    && JSON.stringify(ringing.engine.plays.map((p) => p.id)) === JSON.stringify(['tone:ring', 'tone:pickup', '0:0:0']));
  check('placing: a tone is not the caller being answered (nothing is reported as played but the greeting)',
    ringing.of('voice.playback').every((c) => c.data.turn_id === 0 && c.data.piece === 0));
  await ringing.s.stop();

  const cut = loose();
  const cutUp = cut.s.start({ ...OPTS, tones: [{ id: 'ring', pcm: tone(2000), rate: RATE }] });
  await wait(100);
  await cut.s.stop();
  await cutUp;
  check('placing: hung up while it rings, no session is opened and nothing is held',
    cut.s.state === 'ended' && !cut.of('voice.start').length && !cut.engine.running());

  // Hung up while the microphone is still coming up.
  const slow = new FakeEngine();
  slow.slow = 150;
  const mic = loose({ engine: slow });
  const micUp = mic.s.start(OPTS);
  await wait(30);
  await mic.s.stop();
  await micUp;
  check('placing: hung up while the microphone is coming up, it is let go of when it has come up, and no session is opened',
    mic.s.state === 'ended' && !slow.running() && !mic.of('voice.start').length);

  // Hung up while voice.start is on its way: the answer does not bring the call back.
  let reply;
  const late = loose({ answer: () => new Promise((r) => { reply = () => r({ session_id: 'late', turn_id: 0 }); }) });
  const lateUp = late.s.start({ ...OPTS, greeting: 'Hello.' });
  await wait(50);
  await late.s.stop();
  reply();
  await lateUp;
  await wait(150);
  check(`placing: hung up while voice.start was on its way, the late answer does not bring the call back (${late.s.state}), and the session it opened is closed`,
    late.s.state === 'ended' && !late.engine.running() && !late.engine.plays.length
    && late.of('voice.stop').some((c) => c.data.session_id === 'late') && late.status.size === 0);

  // Another computer is chosen while a call is up.
  const where = { id: 'air' };
  const moved = loose({ peer: where });
  await moved.s.start({ ...OPTS, chatId: 'a-chat-of-air' });
  const asked = moved.calls.length;
  where.id = 'navi';
  for (const l of [...moved.status]) l('online');
  await wait(50);
  check(`another computer: the call ends (${moved.s.state}, ${moved.s.snapshot().ended}) and that computer is asked nothing about it`,
    moved.s.state === 'ended' && moved.s.snapshot().ended === 'dropped' && !moved.engine.running()
    && !moved.calls.slice(asked).some((c) => c.type.startsWith('voice.') || c.type === 'client.note'));

  // A resume the computer refuses is not asked for again.
  let n = 0;
  const refused = loose({ answer: async () => { if (n++) throw Object.assign(new Error('no such chat'), { code: 'no_chat' }); return { session_id: 's1', turn_id: 0 }; } });
  await refused.s.start(OPTS);
  for (const l of [...refused.status]) l('offline');
  for (const l of [...refused.status]) l('online');
  await wait(1800);
  check(`reconnect: a resume the computer refuses is asked once (${n - 1}), and the call ends`, n === 2 && refused.s.state === 'ended');

  // The engine was started again under the greeting and goes on with it: nothing is dropped here either.
  const kept = loose();
  await kept.s.start({ ...OPTS, greeting: 'One two three.' });
  await wait(150);
  const playing = kept.s.playingNow();
  kept.engine.emit({ kind: 'route', reason: 'rebuilt', flushed: false, output: 'Speaker' });
  const still = kept.s.playingNow();
  await wait(1500);
  check('an engine started again with its queue kept: the piece goes on and is reported done, not stopped',
    playing && still && !kept.engine.flushes.length && kept.of('voice.playback').map((c) => c.data.state).join() === 'started,done');
  await kept.s.stop();

  // Audio that cannot be had: however the engine says so, the call does not go on listening to nothing.
  const dead = loose();
  await dead.s.start(OPTS);
  dead.engine.denied = true;                             // and starting it again would be refused
  dead.engine.emit({ kind: 'failed', reason: 'nomic' });
  await wait(50);
  check(`audio given up on by the engine: the call ends and says why (${dead.s.state}, ${dead.s.snapshot().ended}, ${dead.s.snapshot().error?.code})`,
    dead.s.state === 'ended' && dead.s.snapshot().ended === 'audio' && dead.s.snapshot().error?.code === 'audio_failed' && !dead.engine.running());

  // The app comes to the front and the engine cannot be started.
  const front = loose();
  await front.s.start(OPTS);
  front.engine.stop();
  front.engine.denied = true;
  await front.s.foreground();
  check(`in front again and the microphone cannot be had: the call ends (${front.s.state}, ${front.s.snapshot().ended}) instead of staying on "listening"`,
    front.s.state === 'ended' && front.s.snapshot().ended === 'audio');

  // …in the middle of a phone call: it cannot be had now, and is taken back when that ends.
  const phoned = loose();
  await phoned.s.start(OPTS);
  phoned.engine.interrupt(true);
  phoned.engine.denied = true;
  await phoned.s.foreground();
  const kept2 = phoned.s.state === 'listening' && phoned.engine.observing();
  phoned.engine.denied = false;
  phoned.engine.interrupt(false);
  await wait(50);
  check('in front again during a phone call: the call goes on, still waiting for the end of it, and has its microphone back then',
    kept2 && phoned.s.state === 'listening' && phoned.engine.running());
  await phoned.s.stop();

  // Another computer is chosen while it rings: with the line saying so, and without.
  for (const told of [true, false]) {
    const at = { id: 'air' };
    const ring = loose({ peer: at });
    const ringUp = ring.s.start({ ...OPTS, tones: [{ id: 'ring', pcm: tone(300), rate: RATE }] });
    await wait(80);
    at.id = 'navi';
    if (told) for (const l of [...ring.status]) l('online');
    await ringUp;
    check(`another computer, chosen while it rings (${told ? 'the line says so' : 'nothing says so'}): no session is opened there (${ring.of('voice.start').length}) and the call ends (${ring.s.state})`,
      ring.s.state === 'ended' && !ring.of('voice.start').length && !ring.engine.running());
  }

  // A computer without voice.start: the older call comes next, with players of its own.
  const letGo = new FakeEngine();
  let gone = false;
  const wasStop = letGo.stop.bind(letGo);
  letGo.stop = () => { wasStop(); return wait(80).then(() => { gone = true; }); };
  const oldMac = loose({ engine: letGo, answer: async () => { throw Object.assign(new Error('unknown type'), { code: 'unknown_type' }); } });
  await oldMac.s.start(OPTS);
  check('a computer without the streaming call: the audio session is let go of before the older call is begun',
    oldMac.s.snapshot().ended === 'unsupported' && gone);

  // Hung up while that release is still going on: the call is over, and no older call is placed after it.
  const slowGo = new FakeEngine();
  const slowStop = slowGo.stop.bind(slowGo);
  slowGo.stop = () => { slowStop(); return wait(150); };
  const left = loose({ engine: slowGo, answer: async () => { throw Object.assign(new Error('unknown type'), { code: 'unknown_type' }); } });
  const leftUp = left.s.start(OPTS);
  await wait(60);
  await left.s.stop();
  await leftUp;
  check(`hung up while the engine is being let go of: it stays hung up (${left.s.snapshot().ended})`,
    left.s.state === 'ended' && left.s.snapshot().ended === 'hangup');

  // Hang-up: silence before anything is asked of the engine for the report.
  const order = [];
  const asked2 = new FakeEngine();
  const s2 = asked2.stop.bind(asked2);
  asked2.stop = () => { order.push('stop'); s2(); };
  asked2.report = () => { order.push('report'); return {}; };
  const quick = loose({ engine: asked2 });
  await quick.s.start(OPTS);
  void quick.s.stop();
  check(`hang-up: the engine is stopped before it is asked for its numbers (${order.join(', ')})`, order[0] === 'stop' && order.includes('report'));

  // A voice's sample during a call.
  const trying = loose();
  await trying.s.start({ ...OPTS, greeting: 'Hello.' });
  await wait(900);
  trying.s.sample?.({ name: 'other', async *synth() { yield { pcm: tone(200), rate: RATE }; } }, 'This is me.');
  await wait(700);
  const sampled = trying.engine.plays.filter((p) => /sample/.test(p.id)).length;
  const told2 = trying.of('voice.playback').map((c) => c.data.state).slice(-2).join();
  check(`a voice's sample during a call is played by the call's own player (${sampled}), and the daemon told while it plays (${told2}); it is nobody's words`,
    sampled === 1 && told2 === 'started,stopped' && trying.s.conversation().length === 1 && trying.s.state === 'listening');
  await trying.s.stop();

  // The line in the daemon's log.
  const note = loose();
  await note.s.start({ ...OPTS, greeting: 'Hello.' });
  await wait(300);
  await note.s.stop();
  const end = note.of('client.note').find((c) => c.data.kind === 'voice-call.end')?.data.data;
  check(`the call leaves its numbers in the daemon's log at hang-up, inside its 600 characters, and none of its words (${JSON.stringify(end ?? null).length})`,
    end && end.fr > 0 && end.open != null && end.nat.starts === 1 && Array.isArray(end.lag)
    && JSON.stringify(end).length <= 600 && !JSON.stringify(end).includes('Hello'));

  // …of a call that failed every way there is, on a phone with a long-named voice and a long-named headset.
  const bad = new FakeEngine();
  const why = 'config*5,nomic*6,stopped*3,AVFAudioErrorDomain -10868,NSOSStatusErrorDomain 561017449,route*12';
  bad.report = () => ({ starts: 3, restarts: 5, why, config: 14, intr: 2, taken: 31, build_ms: 1287, frames: 12874, gap_ms: 18250, plays: 47,
    done: 39, vp: true, rate: 48000, in: 1, out: 'BluetoothHFP', mode: 'VoiceChat', vol: 63 });
  const failing = loose({ engine: bad });
  failing.s.voice.name = 'A Person (Personal Voice) \u011f';
  failing.s.voice = { ...failing.s.voice, name: 'A Person (Personal Voice) \u011f' };
  await failing.s.start({ ...OPTS, greeting: 'Hello.' });
  Object.assign(failing.s, { frames: 128740, loud: -13.4, lag: { max: 1834.2, late: 127 } });
  failing.s.barges.push({}, {}, {});
  bad.emit({ kind: 'failed', reason: 'nomic' });
  await wait(50);
  const badEnd = failing.of('client.note').find((c) => c.data.kind === 'voice-call.end')?.data.data;
  const wire = JSON.stringify(badEnd ?? null).replace(/[^\x20-\x7e]/g, '\\u0000');       // as the daemon writes it: ASCII
  check(`the line of a call that failed fits too, whole and with the reasons in it (${wire.length})`,
    badEnd && wire.length <= 600 && badEnd.ended === 'audio' && badEnd.nat.why === why && badEnd.nat.restarts === 5 && badEnd.nat.plays === 47 && badEnd.nat.done === 39);
  check('and names nobody: a voice can be one a person made of their own', badEnd && !wire.includes('Person'));
  if (VS.fitNote) {
    const huge = VS.fitNote({ ended: 'audio', fr: 1, nat: { why: 'x'.repeat(900) } });
    check('a line that cannot be made to fit says so instead of being cut in half', JSON.stringify(huge).length <= 600 && huge.ended === 'audio' && huge.long === true);
  }
}

// ── pure parts ──────────────────────────────────────────────────────────────
function units() {
  const d = new VS.BargeDetector();
  let fired = false;
  for (let i = 0; i < 100; i++) fired = d.feed(-38 + (i % 3)) || fired;     // a loud echo, a long one
  const bar = d.threshold();
  let n = 0;
  while (!d.feed(-18) && n < 50) n++;
  check(`barge detector: a −38 dBFS echo raises its bar to ${bar.toFixed(1)} dB and never fires; the caller at −18 dBFS fires after ${(n + 1) * VS.FRAME_MS} ms`,
    !fired && bar > -30 && (n + 1) * VS.FRAME_MS === VS.BARGE_MS);
  const bytes = Uint8Array.from({ length: 1000 }, (_, i) => (i * 37) % 256);
  check('base64 both ways matches Node\'s', VS.toBase64(bytes) === Buffer.from(bytes).toString('base64')
    && Buffer.compare(Buffer.from(VS.fromBase64(Buffer.from(bytes).toString('base64'))), Buffer.from(bytes)) === 0);
}

/** The whole run; `test-ustabasi.cjs` and `test-call-live.cjs` share the harness above without it. */
const run = () => (async () => {
  units();
  const py = python();
  let peer;
  try {
    peer = await startPeer();
  } catch (e) {
    const name = `voice session: SKIP, no daemon to drive (${String(e.message).slice(0, 160)})`;
    checks.push([name, !process.argv.includes('--require-daemon')]);
    return;
  }
  try {
    const { voice, fx } = fixtures(peer.fixtures);
    report.fixtures = { dir: peer.fixtures, voice, python: py };
    await replay(peer, fx);
    await barge(peer, fx);
    await resources(peer, fx);
  } catch (e) {
    checks.push([`voice session: ${e.stack || e}`, false]);
  } finally {
    peer.proc.stdin.end();
    await new Promise((r) => { peer.proc.on('exit', r); setTimeout(r, 5000); });
  }
  const at = process.argv.indexOf('--json');
  if (at > 0) fs.writeFileSync(process.argv[at + 1], JSON.stringify({ ...report, simulated_audio: true }, null, 1));
})();

module.exports = { checks, run, FakeEngine, fakeVoice, startPeer, fixtures, wait, norm, HELLO_MS };

if (require.main === module) {
  void run().then(() => {
    let bad = 0;
    for (const [name, ok] of checks) {
      console.log((ok ? '  ok    ' : '  FAIL  ') + name);
      if (!ok) bad++;
    }
    console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
    process.exit(bad ? 1 : 0);
  });
}
