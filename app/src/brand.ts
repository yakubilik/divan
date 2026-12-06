/** A white-label brand from the computer's brand pack.
 *
 *  The language packs' twin (lang.ts): what the computer's `brand.get` answers
 *  (docs/PROTOCOL.md, docs/BRANDING.md) is kept on the phone, so the next
 *  launch is drawn in the brand before any socket is open. A computer without
 *  a pack answers with an empty brand, and that never takes away a brand the
 *  phone already has (`setBrand`), the same rule as a language pack.
 *
 *  What a brand may change is narrow and checked again here, whatever the
 *  computer sent: colour tokens the app has, in a colour it can draw
 *  (`brandTokens`, merged over Divan's own in tokens.ts), the UI and mono
 *  typefaces (`brandFamily`, once their files are loaded), named icons
 *  (`brandIcon`), and the name and logo. Without a brand every one of them is
 *  Divan's own, unchanged.
 *
 *  Plain data, no React and no react-native: the checks read it without a
 *  phone, and theme.ts subscribes through `onBrand`. */
import { DARK, LIGHT, type Scheme, type Tokens } from './tokens';

export interface Brand {
  name?: string;
  short_name?: string;
  tagline?: string;
  tokens?: Partial<Record<Scheme, Record<string, unknown>>>;
  fonts?: Partial<Record<FontRole, Record<string, string>>>;
  icons?: Record<string, string>;
  logo?: { mark?: string; favicon?: string };
}

/** What `brand.get` answers. */
export interface BrandAnswer {
  version: string;
  brand: Brand;
  assets: Record<string, string>;
}

export type FontRole = 'ui' | 'mono';

/** Where the brand is kept between launches. */
export interface BrandStorage {
  read: () => Promise<string | null>;
  write: (text: string) => Promise<void> | void;
}

const NONE: BrandAnswer = { version: '', brand: {}, assets: {} };

let current: BrandAnswer = NONE;
let storage: BrandStorage | null = null;
let version = 0;
/** Font families registered with the phone, by `fontName`. */
let loaded = new Set<string>();
const listeners = new Set<() => void>();

function changed(): void {
  version++;
  for (const l of [...listeners]) l();
}

function usable(a: unknown): a is BrandAnswer {
  if (!a || typeof a !== 'object') return false;
  const b = (a as BrandAnswer).brand;
  return !!b && typeof b === 'object' && Object.keys(b).length > 0;
}

/** Read the kept brand (once, at launch) and keep the next one there. */
export async function keepBrandIn(s: BrandStorage): Promise<void> {
  storage = s;
  try {
    const raw = await s.read();
    const got = raw ? JSON.parse(raw) : null;
    // A brand a connection delivered while the file was being read wins.
    if (usable(got) && !usable(current)) {
      current = { version: String(got.version ?? ''), brand: got.brand, assets: got.assets ?? {} };
      changed();
    }
  } catch { /* nothing kept, or unreadable: the next connection brings it */ }
}

/** What `brand.get` answered. An empty brand (a computer with no pack, or one
 *  telling us the version we hold is current) keeps the brand the phone has;
 *  only another brand replaces a brand. */
export function setBrand(got: BrandAnswer | null | undefined): void {
  if (!usable(got)) return;
  const next = { version: String(got.version ?? ''), brand: got.brand, assets: got.assets ?? {} };
  if (JSON.stringify(next) === JSON.stringify(current)) return;
  current = next;
  try { void Promise.resolve(storage?.write(JSON.stringify(current))).catch(() => {}); } catch { /* this launch only */ }
  changed();
}

/** The brand this phone holds, if any. */
export const brand = (): Brand => current.brand;
export const brandVersion = (): string => current.version;
export const hasBrand = (): boolean => usable(current);

/** A number that changes whenever the brand does (`useSyncExternalStore`). */
export function brandChanges(): number {
  return version;
}

/** Call `fn` whenever the brand changes; returns the unsubscribe. */
export function onBrand(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/** Tests: forget the brand and the loaded fonts, or install a brand. Nothing is written. */
export function resetBrand(next: BrandAnswer = NONE): void {
  current = next;
  loaded = new Set();
  changed();
}

// ── colours ─────────────────────────────────────────────────────────────────

/** The token names a pack may set: Divan's own, nothing else. */
export const TOKEN_KEYS = Object.keys(DARK).filter((k) => k !== 'scheme') as Exclude<keyof Tokens, 'scheme'>[];

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
const NUM = String.raw`\s*(?:\d+(?:\.\d+)?|\.\d+)%?\s*`;
const RGB = new RegExp(String.raw`^rgba?\(${NUM},${NUM},${NUM}(?:,${NUM})?\)$`);

/** A colour every client draws the same: `#rgb[a]`, `#rrggbb[aa]`, `rgb()`, `rgba()`. */
export function validColour(v: unknown): v is string {
  return typeof v === 'string' && v.length <= 64 && (HEX.test(v) || RGB.test(v));
}

/** The pack's colours for one scheme: known tokens in valid colours only. */
export function brandOverrides(scheme: Scheme, b: Brand = current.brand): Partial<Tokens> {
  const raw = b?.tokens?.[scheme];
  const out: Partial<Tokens> = {};
  if (!raw || typeof raw !== 'object') return out;
  for (const k of TOKEN_KEYS) {
    const v = (raw as Record<string, unknown>)[k];
    if (validColour(v)) (out as Record<string, string>)[k] = v;
  }
  return out;
}

const merged: Record<Scheme, { key: string; tokens: Tokens } | null> = { light: null, dark: null };

/** Divan's tokens for a scheme with the brand's laid over them. Without a
 *  brand colour this is Divan's own object, the very same one. */
export function brandTokens(scheme: Scheme, b: Brand = current.brand): Tokens {
  const base = scheme === 'dark' ? DARK : LIGHT;
  const over = brandOverrides(scheme, b);
  if (Object.keys(over).length === 0) return base;
  const key = JSON.stringify(over);
  const hit = merged[scheme];
  if (hit && hit.key === key) return hit.tokens;
  const tokens = { ...base, ...over, scheme };
  merged[scheme] = { key, tokens };
  return tokens;
}

// ── fonts ───────────────────────────────────────────────────────────────────

/** The family a pack font is registered under: `Brand-<version>-ui-600`. The
 *  version is in the name because a family cannot be registered twice: a new
 *  pack's typeface must not be drawn with the old one's file. */
export const fontName = (role: FontRole, weight: string | number) =>
  `Brand-${current.version.slice(0, 8) || 'x'}-${role}-${weight}`;

/** The files the brand's fonts need, as data URIs, by family name. Only
 *  TrueType and OpenType: a phone cannot load a woff2 (that one is the panel's). */
export function brandFontFiles(b: Brand = current.brand, assets = current.assets): Record<string, string> {
  const out: Record<string, string> = {};
  for (const role of ['ui', 'mono'] as FontRole[]) {
    for (const [w, ref] of Object.entries(b?.fonts?.[role] ?? {})) {
      const uri = assets[ref];
      if (/^[1-9]00$/.test(w) && typeof uri === 'string' && /^data:font\/(ttf|otf);base64,/.test(uri)) {
        out[fontName(role, w)] = uri;
      }
    }
  }
  return out;
}

/** How a font file becomes a family the phone can draw: written somewhere and
 *  registered (expo-file-system and expo-font in the app, fakes in a test). */
export interface FontLoader {
  /** Put the file somewhere the font loader can read it; `ext` is `ttf` or `otf`. */
  write: (name: string, bytes: Uint8Array, ext: string) => Promise<string> | string;
  load: (families: Record<string, string>) => Promise<void>;
}

/** Register the brand's fonts. A family that fails to load is left out, and
 *  the text it would have drawn stays in Geist. */
export async function loadBrandFonts(loader: FontLoader): Promise<string[]> {
  const files = brandFontFiles();
  const done: string[] = [];
  let added = false;
  for (const [name, uri] of Object.entries(files)) {
    if (loaded.has(name)) { done.push(name); continue; }
    try {
      const ext = uri.startsWith('data:font/otf') ? 'otf' : 'ttf';
      const at = await loader.write(name, fromBase64(uri.slice(uri.indexOf(',') + 1)), ext);
      await loader.load({ [name]: at });
      loaded.add(name);
      done.push(name);
      added = true;
    } catch { /* this weight stays Geist */ }
  }
  // Only news is told: a loader that runs on every change must not run forever.
  if (added) changed();
  return done;
}

/** The brand family for a weight of a role, or null for Geist: the loaded
 *  weight nearest to the one asked for, a heavier one on a tie. */
export function brandFamily(role: FontRole, weight: number): string | null {
  const weights = Object.keys(current.brand?.fonts?.[role] ?? {})
    .map(Number).filter((w) => loaded.has(fontName(role, w)));
  if (!weights.length) return null;
  weights.sort((a, b) => Math.abs(a - weight) - Math.abs(b - weight) || b - a);
  return fontName(role, weights[0]);
}

// ── icons, name and logo ────────────────────────────────────────────────────

const svgCache = new Map<string, string | null>();

/** The pack's SVG for a named icon, as text, or null to draw Divan's own. */
export function brandIcon(name: string): string | null {
  const ref = current.brand?.icons?.[name];
  const uri = ref ? current.assets[ref] : undefined;
  if (typeof uri !== 'string' || !uri.startsWith('data:image/svg+xml;base64,')) return null;
  if (svgCache.has(uri)) return svgCache.get(uri)!;
  let text: string | null = null;
  try {
    text = utf8(fromBase64(uri.slice(uri.indexOf(',') + 1)));
    if (!/<svg[\s>]/.test(text) || /<script|javascript:|\bon[a-z]+\s*=/i.test(text)) text = null;
  } catch { text = null; }
  svgCache.set(uri, text);
  return text;
}

/** The name the app calls itself by: the brand's, or Divan. */
export function brandName(fallback = 'Divan'): string {
  return current.brand?.name || fallback;
}

/** The brand's logo mark as a data URI, or null for the Divan seal. */
export function brandLogo(): string | null {
  const ref = current.brand?.logo?.mark;
  const uri = ref ? current.assets[ref] : undefined;
  return typeof uri === 'string' && /^data:image\/(png|svg\+xml);base64,/.test(uri) ? uri : null;
}

/** The logo's SVG text when it is one (React Native draws an SVG through
 *  react-native-svg, not through <Image>). */
export function brandLogoSvg(): string | null {
  const uri = brandLogo();
  if (!uri || !uri.startsWith('data:image/svg+xml')) return null;
  try { return utf8(fromBase64(uri.slice(uri.indexOf(',') + 1))); } catch { return null; }
}

const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const LOOKUP = (() => {
  const t = new Int16Array(128).fill(-1);
  for (let i = 0; i < ALPHABET.length; i++) t[ALPHABET.charCodeAt(i)] = i;
  return t;
})();

/** Base64 to bytes, without atob or Buffer (neither is on every runtime this runs in). */
export function fromBase64(s: string): Uint8Array {
  const clean = s.replace(/[^A-Za-z0-9+/]/g, '');
  const out = new Uint8Array(Math.floor((clean.length * 3) / 4));
  let bits = 0, acc = 0, n = 0;
  for (let i = 0; i < clean.length; i++) {
    acc = ((acc << 6) | LOOKUP[clean.charCodeAt(i)]) & 0xffffff;
    bits += 6;
    if (bits >= 8) {
      bits -= 8;
      out[n++] = (acc >> bits) & 0xff;
    }
  }
  return out.subarray(0, n);
}

/** Bytes to text, as UTF-8 (TextDecoder is not on every phone runtime). */
function utf8(bytes: Uint8Array): string {
  let s = '';
  for (let i = 0; i < bytes.length; i++) s += '%' + bytes[i].toString(16).padStart(2, '0');
  return decodeURIComponent(s);
}
