/** A white-label brand from the computer's brand pack.
 *
 *  The language packs' twin (lib/lang.ts): the panel asks each computer it
 *  reaches for its brand (`brand.get`, see docs/PROTOCOL.md and
 *  docs/BRANDING.md) and keeps the answer in this browser, so the next visit
 *  is drawn in the brand before any socket is open. A computer without a pack
 *  answers with an empty brand, which never takes away the brand this browser
 *  has (`setBrand`).
 *
 *  What a brand changes is laid over Divan's own and checked again here,
 *  whatever the computer sent:
 *
 *    - colours: known tokens in valid colours become CSS custom property
 *      overrides, both the panel's `--dv-*` (lib/theme.ts) and the design
 *      sheet's own (`--canvas`, `--ink`… in styles/divan-tokens.css);
 *    - fonts: `@font-face` rules that answer for "Geist" and "Geist Mono",
 *      so every place that names the typeface draws the pack's;
 *    - icons: `brandIcon(name)`, which the kit's `Icon` draws in place of its
 *      own path of the same name;
 *    - name and logo: the document title, the favicon, and the mark and word
 *      in the top bar.
 *
 *  Without a brand none of it exists: no style element, the title and the
 *  favicon as index.html has them.
 */
import { useSyncExternalStore } from 'react';
import { DARK, SOURCE, type Scheme, type TokenName } from './theme';

export interface Brand {
  name?: string;
  short_name?: string;
  tagline?: string;
  tokens?: Partial<Record<Scheme, Record<string, unknown>>>;
  fonts?: Partial<Record<'ui' | 'mono', Record<string, string>>>;
  icons?: Record<string, string>;
  logo?: { mark?: string; favicon?: string };
}

/** What `brand.get` answers. */
export interface BrandAnswer {
  version: string;
  brand: Brand;
  assets: Record<string, string>;
}

const KEY = 'rac.brand';
const NONE: BrandAnswer = { version: '', brand: {}, assets: {} };

function usable(a: unknown): a is BrandAnswer {
  if (!a || typeof a !== 'object') return false;
  const b = (a as BrandAnswer).brand;
  return !!b && typeof b === 'object' && Object.keys(b).length > 0;
}

function read(): BrandAnswer {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(KEY) : null;
    const got = raw ? JSON.parse(raw) : null;
    return usable(got) ? { version: String(got.version ?? ''), brand: got.brand, assets: got.assets ?? {} } : NONE;
  } catch {
    return NONE;
  }
}

let current: BrandAnswer = read();
let version = 0;
const listeners = new Set<() => void>();

function changed(): void {
  version++;
  applyBrand();
  for (const l of [...listeners]) l();
}

/** What `brand.get` answered. An empty brand (a computer with no pack, or one
 *  saying the version this browser holds is current) keeps what is here; only
 *  another brand replaces a brand. */
export function setBrand(got: BrandAnswer | null | undefined): void {
  if (!usable(got)) return;
  const next = { version: String(got.version ?? ''), brand: got.brand, assets: got.assets ?? {} };
  if (JSON.stringify(next) === JSON.stringify(current)) return;
  current = next;
  try { localStorage.setItem(KEY, JSON.stringify(current)); } catch { /* private mode: this tab only */ }
  changed();
}

export const brand = (): Brand => current.brand;
export const brandVersion = (): string => current.version;
export const hasBrand = (): boolean => usable(current);

/** Re-render when the brand changes. */
export function useBrand(): number {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => { listeners.delete(l); }; },
    () => version,
    () => version,
  );
}

/** Forget the stored brand. */
export function clearBrand(): void {
  if (!usable(current)) return;
  current = NONE;
  try { localStorage.removeItem(KEY); } catch { /* private mode: this tab only */ }
  changed();
}

/** Tests: forget the brand, or install one. Nothing is written. */
export function resetBrand(next: BrandAnswer = NONE): void {
  current = next;
  changed();
}

// ── colours ─────────────────────────────────────────────────────────────────

/** The token names a pack may set: the panel's own, nothing else. */
export const TOKEN_KEYS = Object.keys(DARK).filter((k) => k !== 'scheme') as TokenName[];

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
const NUM = String.raw`\s*(?:\d+(?:\.\d+)?|\.\d+)%?\s*`;
const RGB = new RegExp(String.raw`^rgba?\(${NUM},${NUM},${NUM}(?:,${NUM})?\)$`);

/** A colour every client draws the same: `#rgb[a]`, `#rrggbb[aa]`, `rgb()`, `rgba()`. */
export function validColour(v: unknown): v is string {
  return typeof v === 'string' && v.length <= 64 && (HEX.test(v) || RGB.test(v));
}

/** The pack's colours for one scheme: known tokens in valid colours only. */
export function brandOverrides(scheme: Scheme, b: Brand = current.brand): Partial<Record<TokenName, string>> {
  const raw = b?.tokens?.[scheme];
  const out: Partial<Record<TokenName, string>> = {};
  if (!raw || typeof raw !== 'object') return out;
  for (const k of TOKEN_KEYS) {
    const v = (raw as Record<string, unknown>)[k];
    if (validColour(v)) out[k] = v;
  }
  return out;
}

/** The design sheet's property a token is the owner of: the first token that
 *  names it, and never a shadow (a colour is not a shadow). `redBg` and
 *  `runBg` are drawn in `--hairline` but do not get to repaint it. */
const SHEET: Partial<Record<TokenName, string>> = (() => {
  const out: Partial<Record<TokenName, string>> = {};
  const taken = new Set<string>();
  for (const k of TOKEN_KEYS) {
    const prop = SOURCE[k];
    if (taken.has(prop) || prop.startsWith('--shadow')) continue;
    taken.add(prop);
    out[k] = prop;
  }
  return out;
})();

/** The overrides as CSS: one rule per scheme that sets something. The
 *  selectors outrank both `[data-theme]` (lib/theme.ts) and
 *  `.dv-root[data-theme]` (divan-tokens.css), wherever this sheet lands. */
export function brandColourCss(b: Brand = current.brand): string {
  const rules: string[] = [];
  for (const scheme of ['dark', 'light'] as Scheme[]) {
    const over = brandOverrides(scheme, b);
    const decls: string[] = [];
    for (const [k, v] of Object.entries(over) as [TokenName, string][]) {
      decls.push(`--dv-${k}:${v}`);
      const prop = SHEET[k];
      if (prop) decls.push(`${prop}:${v}`);
    }
    if (decls.length) {
      rules.push(`html[data-theme="${scheme}"],html[data-theme="${scheme}"] [data-theme="${scheme}"]{${decls.join(';')}}`);
    }
  }
  return rules.join('\n');
}

// ── fonts ───────────────────────────────────────────────────────────────────

const FAMILY = { ui: 'Geist', mono: 'Geist Mono' } as const;
const FORMAT: Record<string, string> = { ttf: 'truetype', otf: 'opentype', woff2: 'woff2' };

/** `@font-face` rules that make the pack's files answer for Geist and Geist
 *  Mono, weight by weight. Declared after the design sheet's own, they win;
 *  a role the pack has no font for keeps Geist. */
export function brandFontCss(b: Brand = current.brand, assets = current.assets): string {
  const out: string[] = [];
  for (const role of ['ui', 'mono'] as const) {
    for (const [w, ref] of Object.entries(b?.fonts?.[role] ?? {})) {
      const uri = assets[ref];
      const m = typeof uri === 'string' ? /^data:font\/(ttf|otf|woff2);base64,[A-Za-z0-9+/=]+$/.exec(uri) : null;
      if (!/^[1-9]00$/.test(w) || !m) continue;
      out.push(`@font-face{font-family:"${FAMILY[role]}";font-style:normal;font-weight:${w};font-display:swap;`
        + `src:url("${uri}") format("${FORMAT[m[1]]}")}`);
    }
  }
  return out.join('\n');
}

// ── icons, name and logo ────────────────────────────────────────────────────

function image(ref: string | undefined, kinds = /^data:image\/(png|svg\+xml);base64,[A-Za-z0-9+/=]+$/): string | null {
  const uri = ref ? current.assets[ref] : undefined;
  return typeof uri === 'string' && kinds.test(uri) ? uri : null;
}

/** The pack's SVG for a named icon, as a data URI, or null to draw Divan's own. */
export function brandIcon(name: string | undefined): string | null {
  if (!name) return null;
  return image(current.brand?.icons?.[name], /^data:image\/svg\+xml;base64,[A-Za-z0-9+/=]+$/);
}

/** The name the panel calls itself by. */
export function brandName(fallback = 'Divan'): string {
  return current.brand?.name || fallback;
}

/** The short name, for the top bar's word. */
export function brandShortName(fallback = 'Divan'): string {
  return current.brand?.short_name || current.brand?.name || fallback;
}

/** The logo mark, or null for the Divan seal. */
export const brandLogo = (): string | null => image(current.brand?.logo?.mark);

/** The favicon: the pack's own, else its mark, else null for index.html's. */
export const brandFavicon = (): string | null => image(current.brand?.logo?.favicon) ?? brandLogo();

// ── the document ────────────────────────────────────────────────────────────

const STYLE_ID = 'dv-brand';
let originalTitle: string | null = null;
const originalIcons = new Map<HTMLLinkElement, string>();

/** Put the brand on the document: the style element, the title and the
 *  favicon, or take them all back to Divan's when there is no brand. */
export function applyBrand(): void {
  if (typeof document === 'undefined') return;
  const css = hasBrand() ? [brandFontCss(), brandColourCss()].filter(Boolean).join('\n') : '';
  let style = document.getElementById(STYLE_ID) as HTMLStyleElement | null;
  if (css) {
    if (!style) {
      style = document.createElement('style');
      style.id = STYLE_ID;
    }
    // Last in the head, after the design sheets, every time.
    document.head.appendChild(style);
    if (style.textContent !== css) style.textContent = css;
  } else {
    style?.remove();
  }

  if (originalTitle === null) originalTitle = document.title;
  const name = current.brand?.name;
  document.title = hasBrand() && name ? name : originalTitle;

  const icon = hasBrand() ? brandFavicon() : null;
  for (const link of Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]'))) {
    if (!originalIcons.has(link)) originalIcons.set(link, link.getAttribute('href') ?? '');
    const want = icon ?? originalIcons.get(link) ?? '';
    if (link.getAttribute('href') !== want) link.setAttribute('href', want);
  }
}

applyBrand();
