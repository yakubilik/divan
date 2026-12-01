import { Image, Platform } from 'react-native';
import Constants from 'expo-constants';
import { onCallEvent, voiceEngine } from '../modules/call';
import * as ema from './ema';
import { client } from './ws';
import { isTurkish } from './tts/speaker';
import { locale, pickVoice, PICKUP_VOLUME, RING_VOLUME } from './voice';
import { emaVoice, fromBase64, VoiceSession, type Engine, type EngineEvent, type Tone, type Voice, type Wire } from './voice-session';

/** The streaming call, wired to the phone: the app's socket, the native engine (VoiceEngine.swift) and
 *  the call's one voice. The rules live in src/voice-session.ts; this is only the plumbing, and `live` is
 *  the seam the screen test swaps for a fake engine and a test daemon. */

function wire(): Wire {
  return {
    call: (type, data, ms) => client.call(type, data, ms),
    tell: (type, data) => { client.tell(type, data); },
    on: (l) => client.on(l),
    // Unhushed: an answer interrupted by a dropped socket stops at once, even
    // when the socket is back before anybody would see a banner.
    onStatus: (l) => client.onLink(l),
    online: () => client.status === 'online',
    peer: () => client.peer(),
  };
}

/** The phone has one audio engine. Whoever started it last has it: a call that is over and only now gets
 *  round to letting go must not take it from the call placed after it. */
let holder: object | null = null;

function engine(): Engine {
  const n = voiceEngine!;
  const me = {};
  const ls = new Set<(e: EngineEvent) => void>();
  const send = (e: EngineEvent) => { for (const l of [...ls]) l(e); };
  let offs: (() => void)[] = [];
  const subscribe = () => {
    if (offs.length) return;
    offs = [
      onCallEvent('onMicFrame', ({ pcm, t_ms }) => {
        const b = fromBase64(pcm);
        send({ kind: 'frame', pcm: new Int16Array(b.buffer, b.byteOffset, b.byteLength >> 1), t_ms });
      }),
      onCallEvent('onPlayback', ({ id, state, t_ms }) => send({ kind: 'playback', id, state, t_ms })),
      onCallEvent('onAudioRoute', ({ reason, output, flushed }) => send({ kind: 'route', reason, output, flushed })),
      onCallEvent('onAudioInterruption', ({ began }) => send({ kind: 'interruption', began })),
      onCallEvent('onAudioFailed', ({ reason }) => send({ kind: 'failed', reason })),
    ];
  };
  return {
    async start() {
      subscribe();
      holder = me;
      try {
        await n.start(false);
      } catch (e: any) {
        const denied = /mic_denied/.test(String(e?.message ?? e));
        throw Object.assign(new Error(String(e?.message ?? e)), { code: denied ? 'mic_denied' : 'mic_failed' });
      }
    },
    stop() {
      for (const off of offs) off();
      offs = [];
      if (holder !== me) return;
      holder = null;
      return n.stop().catch(() => {});
    },
    running: () => n.running(),
    play: (id, pcm, rate) => n.play(id, new Uint8Array(pcm.byteOffset ? pcm.slice().buffer : pcm.buffer, 0, pcm.byteLength), rate),
    flush: () => n.flush(),
    on(l) { ls.add(l); return () => { ls.delete(l); }; },
    report: () => n.report?.() ?? {},
  };
}

/** The sounds of the line, as samples for the call's own player, as loud as `voice.ts` plays them. */
const TONES: [string, number, number][] = [['ring', require('../assets/sound/ring.wav'), RING_VOLUME],
  ['pickup', require('../assets/sound/pickup.wav'), PICKUP_VOLUME]];
let made: Promise<Tone[]> | null = null;

/** A 16-bit mono WAV's samples. */
export function readWav(buf: ArrayBuffer): { pcm: Int16Array; rate: number } | null {
  const v = new DataView(buf);
  let rate = 0;
  for (let at = 12; at + 8 <= buf.byteLength;) {
    const id = String.fromCharCode(v.getUint8(at), v.getUint8(at + 1), v.getUint8(at + 2), v.getUint8(at + 3));
    const n = v.getUint32(at + 4, true);
    if (id === 'fmt ') {
      if (v.getUint16(at + 8, true) !== 1 || v.getUint16(at + 10, true) !== 1 || v.getUint16(at + 22, true) !== 16) return null;
      rate = v.getUint32(at + 12, true);
    } else if (id === 'data') {
      const size = Math.min(n, buf.byteLength - at - 8) & ~1;
      return rate ? { pcm: new Int16Array(buf.slice(at + 8, at + 8 + size)), rate } : null;
    }
    at += 8 + n + (n & 1);
  }
  return null;
}

/** Read once. A phone that cannot read its own clips places the call without them. */
function tones(): Promise<Tone[]> {
  made ??= Promise.all(TONES.map(async ([id, mod, volume]) => {
    const r = await fetch(Image.resolveAssetSource(mod).uri);
    const w = readWav(await r.arrayBuffer());
    return w ? [{ id, rate: w.rate, pcm: w.pcm.map((x) => Math.round(x * volume)) }] : [];
  })).then((all) => all.flat(), () => { made = null; return []; });
  return made;
}

function emaCallVoice(): Voice | null {
  const v = ema.voice();
  return v ? emaVoice(v) : null;
}

/** The system voice, synthesised into the call's own player so it is echo-cancelled like EMA. */
function systemVoice(lang: string, id: string | null, name: string): Voice {
  return {
    name,
    async *synth(text, cancelled) {
      // A synthesiser that never delivers its last buffer must not hold up every piece after it.
      const r = await Promise.race([
        voiceEngine!.synthesize(text, locale(lang), id, 0.96),
        new Promise<never>((_, reject) => setTimeout(() => reject(new Error('system voice timed out')), 8000)),
      ]);
      if (cancelled()) return;
      const b = fromBase64(r.pcm);
      yield { pcm: new Int16Array(b.buffer, b.byteOffset, b.byteLength >> 1), rate: r.rate };
    },
  };
}

/** The voice the whole call speaks in, chosen once: EMA for Turkish when it loads, otherwise the system
 *  voice from the first word to the last. Never a switch half way through a call. */
export async function callVoice(lang: string, emaOn: boolean): Promise<{ voice: Voice; ema: boolean }> {
  if (isTurkish(locale(lang)) && emaOn && ema.available() && (await ema.warm())) {
    const v = emaCallVoice();
    if (v) return { voice: v, ema: true };
  }
  const sys = await pickVoice(lang);
  return { voice: systemVoice(lang, sys?.identifier ?? null, sys?.name ?? 'system'), ema: false };
}

let current: VoiceSession | null = null;

/** Remember the call that is up, so a screen that mounts again joins it instead of placing a second one. */
function track(s: VoiceSession): VoiceSession {
  current = s;
  s.subscribe((sn) => { if (sn.state === 'ended' && current === s) current = null; });
  return s;
}

export const live = {
  /** This build has the engine. */
  available: (): boolean => voiceEngine != null,
  create: (voice: Voice): VoiceSession =>
    track(new VoiceSession({ wire: wire(), engine: engine(), voice, log: (l) => console.log(l) })),
  /** The call that is up, if any. */
  active: (): VoiceSession | null => current,
  track,
  voice: callVoice,
  /** A voice to hear a sample of, during a call: EMA, or the system voice of this name. */
  sampler: (lang: string, system: { identifier: string; name: string } | null): Voice | null =>
    (system ? systemVoice(lang, system.identifier, system.name) : emaCallVoice()),
  /** The ring and the pickup, for `start`. */
  tones,
  client: () => ({ build: String(Constants.expoConfig?.ios?.buildNumber ?? Constants.expoConfig?.version ?? 'dev'),
                   device: `${Platform.OS}` }),
};
