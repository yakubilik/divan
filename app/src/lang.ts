/** Words of languages other than English, from the computer's language pack.
 *
 *  The repository holds English only. What the phone has to say or hear in
 *  another language (a call held in Turkish, its yes and no, the reply chips
 *  read out of a question's grammar, the Turkish voice's lexicon) it asks the
 *  computer for once connected (`lang.get`, see docs/PROTOCOL.md) and keeps on
 *  the phone, so the next launch has it before any socket is open. A computer
 *  without a pack answers with none: a phone that never had one falls back to
 *  English, one that has another computer's keeps it (`setPacks`).
 *
 *  The same module as web/src/lib/lang.ts, but kept in a file the store hands
 *  over (`keepPacksIn`) rather than localStorage, and with no React in it: the
 *  layout subscribes through `onPacks`.
 */
/** One pack: `app/call` and the like. Keys are English, values the words. */
export type Pack = Record<string, unknown>;
type Packs = Record<string, Record<string, Pack>>;

/** Where the packs are kept between launches. */
export interface PackStorage {
  read: () => Promise<string | null>;
  write: (text: string) => Promise<void> | void;
}

const KNOWN_PACKS = new Set(['app/i18n', 'app/i18n-talk', 'app/waiting', 'app/call', 'app/tts', 'app/tts-words']);
const MAX_PACK_STRING = 2000;
const MAX_PACK_ENTRIES = 2500;
const MAX_REGEX_CHARS = 512;
const MAX_QUANT_BOUND = 64;

let byHost: Record<string, Packs> = {};
let currentHost: string | null = null;
let storage: PackStorage | null = null;
let version = 0;
const listeners = new Set<() => void>();

function changed(): void {
  version++;
  for (const l of listeners) l();
}

function sanitizeValue(v: unknown, depth = 0): unknown {
  if (v == null || typeof v === 'boolean') return v;
  if (typeof v === 'number') return Number.isFinite(v) ? v : undefined;
  if (typeof v === 'string') return v.length <= MAX_PACK_STRING ? v : undefined;
  if (depth >= 4) return undefined;
  if (Array.isArray(v)) {
    return v.slice(0, MAX_PACK_ENTRIES).map((x) => sanitizeValue(x, depth + 1)).filter((x) => x !== undefined);
  }
  if (typeof v === 'object') {
    const out: Record<string, unknown> = {};
    let count = 0;
    for (const [k, item] of Object.entries(v as Record<string, unknown>)) {
      if (!k || k.length > 120 || k === '__proto__' || k === 'constructor' || k === 'prototype') continue;
      const clean = sanitizeValue(item, depth + 1);
      if (clean === undefined) continue;
      out[k] = clean;
      if (++count >= MAX_PACK_ENTRIES) break;
    }
    return out;
  }
  return undefined;
}

function sanitizePackMap(got: unknown): Record<string, Pack> {
  if (!got || typeof got !== 'object' || Array.isArray(got)) return {};
  const out: Record<string, Pack> = {};
  for (const [name, value] of Object.entries(got as Record<string, unknown>)) {
    if (!KNOWN_PACKS.has(name) || !value || typeof value !== 'object' || Array.isArray(value)) continue;
    const clean = sanitizeValue(value, 0);
    if (clean && typeof clean === 'object' && !Array.isArray(clean)) out[name] = clean as Pack;
  }
  return out;
}

function sanitizeLangs(got: unknown): Packs {
  if (!got || typeof got !== 'object' || Array.isArray(got)) return {};
  const out: Packs = {};
  for (const [lang, map] of Object.entries(got as Record<string, unknown>)) {
    if (!/^[a-z]{2,8}$/.test(lang)) continue;
    const clean = sanitizePackMap(map);
    if (Object.keys(clean).length) out[lang] = clean;
  }
  return out;
}

function hasScopedHosts(): boolean {
  return Object.keys(byHost).some((k) => k !== '');
}

function serializePacks(): string {
  if (!hasScopedHosts()) return JSON.stringify(byHost[''] ?? {});
  const hosts: Record<string, Packs> = {};
  for (const [id, p] of Object.entries(byHost)) {
    if (id !== '' && Object.keys(p).length) hosts[id] = p;
  }
  return JSON.stringify({ hosts });
}

function persistPacks(): void {
  try { void Promise.resolve(storage?.write(serializePacks())).catch(() => {}); } catch { /* kept for this launch only */ }
}

/** Which paired computer's packs `pack()` and `hasLang()` read by default. */
export function setPackHost(hostId: string | null): void {
  const next = hostId || null;
  if (next === currentHost) return;
  currentHost = next;
  changed();
}

/** Drop every language pack kept for a removed or revoked computer. */
export function forgetPacks(hostId: string): void {
  if (!hostId || !byHost[hostId]) return;
  delete byHost[hostId];
  persistPacks();
  changed();
}

/** Read the kept packs (once, at launch) and keep the next ones there. */
export async function keepPacksIn(s: PackStorage): Promise<void> {
  storage = s;
  try {
    const raw = await s.read();
    const got = raw ? JSON.parse(raw) : null;
    if (!got || typeof got !== 'object' || Array.isArray(got)) return;
    if (got.hosts && typeof got.hosts === 'object' && !Array.isArray(got.hosts)) {
      const next: Record<string, Packs> = {};
      for (const [id, langs] of Object.entries(got.hosts as Record<string, unknown>)) {
        if (!id || id.length > 160) continue;
        const clean = sanitizeLangs(langs);
        if (Object.keys(clean).length) next[id] = clean;
      }
      // Packs a connection delivered while the file was being read win.
      for (const [id, langs] of Object.entries(byHost)) {
        next[id] = { ...(next[id] ?? {}), ...langs };
      }
      byHost = next;
      changed();
    } else if (!hasScopedHosts() && currentHost == null) {
      const clean = sanitizeLangs(got);
      if (Object.keys(clean).length) {
        byHost = { '': { ...clean, ...(byHost[''] ?? {}) } };
        changed();
      }
    }
  } catch { /* nothing kept, or unreadable: the next connection brings them */ }
}

function tableFor(hostId?: string | null): Packs | undefined {
  const target = hostId === undefined ? currentHost : hostId;
  if (target) {
    return byHost[target] ?? (!hasScopedHosts() ? byHost[''] : undefined);
  }
  return !hasScopedHosts() ? byHost[''] : undefined;
}

/** The pack `name` of `lang` for `hostId` (or the active computer). */
export function pack<T = Pack>(lang: string, name: string, hostId?: string | null): T | undefined {
  return tableFor(hostId)?.[lang]?.[name] as T | undefined;
}

/** Whether this phone has any pack of `lang` for `hostId` (or the active computer). */
export function hasLang(lang: string, hostId?: string | null): boolean {
  const t = tableFor(hostId)?.[lang];
  return !!t && Object.keys(t).length > 0;
}

/** What `lang.get` answered for one computer: updates that computer's packs
 *  and keeps them on disk. An empty answer leaves that same computer's
 *  existing packs untouched and never touches any other computer's packs. */
export function setPacks(lang: string, got: Record<string, Pack> | null | undefined, hostId?: string | null): void {
  if (!/^[a-z]{2,8}$/.test(lang)) return;
  const key = (hostId === undefined ? currentHost : hostId) ?? '';
  if (key !== '' && byHost['']) delete byHost[''];
  const next = sanitizePackMap(got);
  const current = byHost[key] ?? {};
  // Pack by pack: a computer that has only some of them does not take away the rest.
  const merged = { ...(current[lang] ?? {}), ...next };
  if (JSON.stringify(current[lang] ?? {}) === JSON.stringify(merged)) return;
  byHost = { ...byHost, [key]: { ...current, [lang]: merged } };
  persistPacks();
  changed();
}

function isSafePattern(source: string): boolean {
  if (!source || source.length > MAX_REGEX_CHARS) return false;
  if (/\\[1-9]|\\k</.test(source)) return false;
  const stack: { hasRepeat: boolean; hasAlt: boolean }[] = [];
  let inClass = false;
  let lastWasQuant = false;
  for (let i = 0; i < source.length; i++) {
    const ch = source[i];
    if (ch === '\\') { i++; if (!inClass) lastWasQuant = false; continue; }
    if (inClass) { if (ch === ']') inClass = false; continue; }
    if (ch === '[') { inClass = true; lastWasQuant = false; continue; }
    if (ch === '(') { stack.push({ hasRepeat: false, hasAlt: false }); lastWasQuant = false; continue; }
    if (ch === '|') { if (stack.length) stack[stack.length - 1].hasAlt = true; lastWasQuant = false; continue; }
    if (ch === ')') {
      const g = stack.pop();
      if (!g) return false;
      const next = source[i + 1];
      if ((next === '+' || next === '*' || next === '{') && (g.hasRepeat || g.hasAlt)) return false;
      if (g.hasRepeat && stack.length) stack[stack.length - 1].hasRepeat = true;
      lastWasQuant = false;
      continue;
    }
    if (ch === '+' || ch === '*' || ch === '{') {
      if (lastWasQuant) return false;
      if (ch === '{') {
        const end = source.indexOf('}', i + 1);
        if (end < 0) return false;
        const body = source.slice(i + 1, end);
        const m = /^(\d+)(?:,(\d*))?$/.exec(body);
        if (m) {
          if (m[2] === '' || Number(m[1]) > MAX_QUANT_BOUND || (m[2] && Number(m[2]) > MAX_QUANT_BOUND)) {
            if (Number(m[1]) > MAX_QUANT_BOUND || (m[2] && Number(m[2]) > MAX_QUANT_BOUND)) return false;
          }
        }
        i = end;
      }
      if (stack.length) stack[stack.length - 1].hasRepeat = true;
      if (source[i + 1] === '?') i++;
      lastWasQuant = true;
      continue;
    }
    if (ch === '?') {
      if (lastWasQuant) return false;
      lastWasQuant = true;
      continue;
    }
    lastWasQuant = false;
  }
  return !inClass && stack.length === 0;
}

/** A regular expression a pack holds as its source, or null when it is
 *  missing, broken or carries nested repetition that can backtrack badly. */
export function packRegex(source: unknown, flags = 'i'): RegExp | null {
  if (typeof source !== 'string' || !isSafePattern(source)) return null;
  try { return new RegExp(source, flags); } catch { return null; }
}

/** A number that changes whenever the packs do (for `useSyncExternalStore`
 *  with `onPacks`; this module imports nothing, the web panel's tests compile it). */
export function packsVersion(): number {
  return version;
}

/** Call `fn` whenever the packs change (kept ones read, new ones delivered); returns the unsubscribe. */
export function onPacks(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/** Tests: forget every pack, or install some. Nothing is written. */
export function resetPacks(next: Packs = {}): void {
  currentHost = null;
  byHost = Object.keys(next).length ? { '': next } : {};
  changed();
}
