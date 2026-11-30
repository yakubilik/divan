// What the pairing screen is handed, read away from the screen that reads it.
//
// `divan pair` prints a QR code and a link, and the phone accepts the
// same thing typed, scanned or opened as a deep link. Which of those it is, and
// whether it is one at all, is the only judgement on that screen — everything
// else there is a camera and three boxes — and it is the judgement that decides
// whether this phone ever talks to a computer. So it lives here, where
// `scripts/test-divan-screens.cjs` can hold it to a real payload without a
// camera.
import type { HostConfig } from './protocol';

/** The port the daemon listens on unless it was told otherwise. Both halves of
 *  the screen fall back to it: a code that names no port, and a form left with
 *  the box as it was found. */
export const DEFAULT_PORT = 8790;

/** The scheme `divan pair` prints its link under. */
export const SCHEME = 'divan';

// ── LEGACY NAME BLOCK: begin ─────────────────────────────────────────────────
// The scheme from before the product was called Divan. It is accepted on
// input only, so an old QR code or a link out of an old build still pairs;
// nothing writes it. This is the one place the app spells the old name.
export const LEGACY_SCHEME = 'remoteaichat';
// ── LEGACY NAME BLOCK: end ───────────────────────────────────────────────────

/** Whether `text` is a pairing deep link, under the scheme or the legacy one. */
export function isPairLink(text: string): boolean {
  return [SCHEME, LEGACY_SCHEME].some((s) => text.startsWith(s + '://'));
}

/** Accepts what `divan pair` prints: the `divan://` deep link
 *  (or the same link under the legacy scheme), and the older JSON payload. Anything else is null — the screen says it does
 *  not recognise the code rather than pairing with half of one, because a host
 *  without a token is a connection that will be refused and a token without a
 *  host is nothing at all. */
export function parsePairCode(data: string): HostConfig | null {
  const text = (data || '').trim();
  if (isPairLink(text)) {
    const q = text.slice(text.indexOf('?') + 1);
    const p: Record<string, string> = {};
    for (const pair of q.split('&')) {
      const i = pair.indexOf('=');
      if (i > 0) p[decodeURIComponent(pair.slice(0, i))] = decodeURIComponent(pair.slice(i + 1));
    }
    if (!p.host || !p.token) return null;
    return { host: p.host, port: Number(p.port) || DEFAULT_PORT, token: p.token,
             name: p.name || p.host, device_id: p.device_id };
  }
  try {
    const j = JSON.parse(text);
    if (!j.host || !j.token) return null;
    return { host: j.host, port: Number(j.port) || DEFAULT_PORT, token: j.token,
             name: j.name || j.host, device_id: j.device_id };
  } catch {
    return null;
  }
}

/** What `divan pair --link` prints: no token and no address to trust, but
 *  the pin of the computer's certificate, a code that works once, and where
 *  its door is found (docs/LINK.md). */
export interface LinkCode {
  fp: string; code: string; name: string;
  addrs: string[]; relay: string | null; tunnel: string | null;
}

/** Accepts `divan://link?v=2&fp=…&code=…&a=…`, and nothing else: a pin that is
 *  not a pin, a code that is not one or a link that names no way to the
 *  computer is null, for the same reason half a pairing code is. */
export function parseLinkCode(data: string): LinkCode | null {
  const text = (data || '').trim();
  if (!text.startsWith(SCHEME + '://link?')) return null;
  const p: Record<string, string[]> = {};
  for (const pair of text.slice(text.indexOf('?') + 1).split('&')) {
    const i = pair.indexOf('=');
    if (i <= 0) continue;
    try {
      // Python writes a space as `+`.
      const key = decodeURIComponent(pair.slice(0, i));
      (p[key] ||= []).push(decodeURIComponent(pair.slice(i + 1).replace(/\+/g, ' ')));
    } catch { return null; }
  }
  const one = (k: string) => p[k]?.[0] ?? '';
  const fp = one('fp').toLowerCase();
  const code = one('code');
  if (one('v') !== '2' || !/^[0-9a-f]{64}$/.test(fp) || !/^[A-Za-z0-9_-]{16,128}$/.test(code)) return null;
  const addrs = (p.a ?? []).filter((a) => /^[^\s:]+(:[^\s]*)?:\d{1,5}$/.test(a) || /^\[[0-9a-fA-F:]+\]:\d{1,5}$/.test(a));
  const relay = one('r') || null;
  const tunnel = one('w').toLowerCase() || null;
  if (!addrs.length && !relay && !tunnel) return null;
  return { fp, code, name: one('name') || tunnel || addrs[0] || 'computer', addrs, relay, tunnel };
}

/** What the list shows as a linked computer's address: the name a person
 *  would recognise it by, since none of these is dialled as written. */
export function linkLabel(c: Pick<LinkCode, 'addrs' | 'relay' | 'tunnel'>): string {
  return c.tunnel || c.relay || c.addrs[0] || '';
}

/** A link-door code, carried whole through a route parameter. The router
 *  decodes a parameter more often than it was encoded, and a `%` or an `&` in
 *  a computer's name does not survive that; hex does. */
export function packLink(text: string): string {
  return unescapeBytes(encodeURIComponent(text)).map((b) => b.toString(16).padStart(2, '0')).join('');
}
export function unpackLink(hex: string): string {
  if (!/^([0-9a-f]{2})*$/.test(hex)) return '';
  try { return decodeURIComponent(hex.replace(/../g, '%$&')); } catch { return ''; }
}
function unescapeBytes(s: string): number[] {
  const out: number[] = [];
  for (let i = 0; i < s.length; i++) {
    if (s[i] === '%') { out.push(parseInt(s.slice(i + 1, i + 3), 16)); i += 2; } else out.push(s.charCodeAt(i));
  }
  return out;
}
