// Where a paired computer is dialled.
//
// A computer paired the ordinary way is dialled at the address it was paired
// with. One paired through the link door (docs/LINK.md) is not: its address
// is a port on this phone, opened by the link module, behind which every
// connection is TLS to the door, pinned at pairing, by whichever way reaches
// it — its own addresses, a relay, a tunnel. The app keeps speaking plain
// `ws://` and `http://`, to 127.0.0.1, and this file is the one place that
// knows which computers that is true of.
import { useSyncExternalStore } from 'react';
import { AppState } from 'react-native';
import { forgetLink, openLink } from '../modules/link';
import type { HostConfig } from './protocol';
import { sha256Hex } from './sha256';
import { callOnce } from './ws';

export interface Address { host: string; port: number }

type Reachable = Pick<HostConfig, 'host' | 'port' | 'link'>;

const ports = new Map<string, number>();
const opening = new Map<string, Promise<number>>();
let epoch = 0;
let version = 0;
const subs = new Set<() => void>();
const suspendSubs = new Set<() => void>();
const bump = () => { version += 1; for (const fn of subs) fn(); };

function randomHex(bytes: number): string {
  const b = new Uint8Array(bytes);
  const c: any = (globalThis as any).crypto;
  if (c && typeof c.getRandomValues === 'function') c.getRandomValues(b);
  else for (let i = 0; i < bytes; i++) b[i] = Math.floor(Math.random() * 256);
  return Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
}

/** Ask the loopback listener on `port` to prove it is this app's own tunnel
 *  before any device token is sent to it. */
export async function linkProof(port: number, secret: string, ms = 1500): Promise<boolean> {
  if (!secret || !Number.isInteger(port) || port <= 0 || port > 65535) return false;
  const nonce = randomHex(16);
  const ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = setTimeout(() => ctl?.abort(), ms);
  try {
    const r = await Promise.race([
      fetch(`http://127.0.0.1:${port}/.divan-link?nonce=${nonce}`, ctl ? { signal: ctl.signal } : {}),
      new Promise<never>((_, rej) => setTimeout(() => rej(new Error('timeout')), ms + 50)),
    ]);
    if (!r.ok) return false;
    const j: any = await r.json();
    return typeof j?.proof === 'string' && j.proof === sha256Hex(`${secret}:${port}:${nonce}`);
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/** The app left the foreground: iOS may reclaim its loopback listeners, so no
 *  cached port is dialled again until `reach` opens and proves a fresh one. */
export function suspendLinks(): void {
  epoch += 1;
  opening.clear();
  if (ports.size > 0) {
    ports.clear();
    bump();
  }
  for (const fn of suspendSubs) fn();
}

export function onSuspendLinks(fn: () => void): () => void {
  suspendSubs.add(fn);
  return () => { suspendSubs.delete(fn); };
}

AppState?.addEventListener?.('change', (st) => {
  if (st === 'background') suspendLinks();
});

/** The address to dial, now, for what cannot wait (a URL built while
 *  rendering). Null for a linked computer whose port has not been opened and
 *  proved yet: `reach` opens it, and the socket's own connect asks for it first. */
export function addressOf(h: Reachable): Address | null {
  if (!h.link) return { host: h.host, port: h.port };
  const port = ports.get(h.link.fp);
  return port ? { host: '127.0.0.1', port } : null;
}

/** `addressOf` subscribed to port invalidation on background and reopen. */
export function useAddressOf(h: Reachable | null | undefined): Address | null {
  useSyncExternalStore((fn) => { subs.add(fn); return () => subs.delete(fn); }, () => version, () => version);
  return h ? addressOf(h) : null;
}

/** The address to dial, opening and proving the local port first where there
 *  is one to open. Asked again on every return to the foreground. */
export async function reach(h: Reachable): Promise<Address> {
  if (!h.link) return { host: h.host, port: h.port };
  const fp = h.link.fp;
  const atEpoch = epoch;
  let going = opening.get(fp);
  if (!going) {
    const link = h.link;
    going = (async () => {
      const opened = await openLink(link);
      const port = typeof opened === 'number' ? opened : opened?.port;
      const secret = typeof opened === 'number' ? undefined : opened?.secret;
      if (typeof port !== 'number' || !Number.isInteger(port) || port <= 0 || port > 65535) {
        throw Object.assign(new Error('could not open a local link port'), { code: 'listen' });
      }
      if (secret !== undefined && !(await linkProof(port, secret))) {
        throw Object.assign(new Error('local link port failed ownership proof'), { code: 'link_proof' });
      }
      return port;
    })().finally(() => {
      if (opening.get(fp) === going) opening.delete(fp);
    });
    opening.set(fp, going);
  }
  const port = await going;
  if (epoch !== atEpoch) {
    throw Object.assign(new Error('link suspended while opening'), { code: 'suspended' });
  }
  if (ports.get(fp) !== port) {
    ports.set(fp, port);
    bump();
  }
  return { host: '127.0.0.1', port };
}

/** One authenticated request to a paired computer, including its pinned link. */
export async function callHost<T = any>(h: HostConfig, type: string, data: Record<string, unknown>): Promise<T> {
  const at = await reach(h);
  return callOnce<T>(at.host, at.port, h.token, type, data);
}

/** `reach` for what is about to draw this computer's pictures: their URLs are
 *  built while rendering, from a port that has to be there by then. Opening it
 *  is local and takes milliseconds; a screen is not held for longer than
 *  `limitMs` when it does not come. */
export async function ready(h: Reachable | null | undefined, limitMs = 1500): Promise<void> {
  if (!h?.link) return;
  await Promise.race([reach(h).catch(() => {}), new Promise((r) => setTimeout(r, limitMs))]);
}

/** Whether two entries are one computer: for linked ones the pin says so, and
 *  what the list shows as an address says nothing (two computers behind one
 *  relay show the same). */
export function sameComputer(a: Reachable, b: Reachable): boolean {
  if (a.link || b.link) return !!a.link && !!b.link && a.link.fp === b.link.fp;
  return a.host === b.host && a.port === b.port;
}

/** A linked computer was removed: its key and certificate go with it, unless
 *  another entry is the same computer and still uses them. */
export function unreach(h: Reachable, left: Reachable[]): void {
  if (!h.link || left.some((x) => sameComputer(x, h))) return;
  if (ports.delete(h.link.fp)) bump();
  void forgetLink(h.link.fp).catch(() => {});
}
