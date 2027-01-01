// Where a paired computer is dialled.
//
// A computer paired the ordinary way is dialled at the address it was paired
// with. One paired through the link door (docs/LINK.md) is not: its address
// is a port on this phone, opened by the link module, behind which every
// connection is TLS to the door, pinned at pairing, by whichever way reaches
// it — its own addresses, a relay, a tunnel. The app keeps speaking plain
// `ws://` and `http://`, to 127.0.0.1, and this file is the one place that
// knows which computers that is true of.
import { forgetLink, openLink } from '../modules/link';
import type { HostConfig } from './protocol';
import { callOnce, rememberDevice } from './ws';

export interface Address { host: string; port: number }

type Reachable = Pick<HostConfig, 'host' | 'port' | 'link'>;

const ports = new Map<string, number>();
const opening = new Map<string, Promise<number>>();

/** The address to dial, now, for what cannot wait (a URL built while
 *  rendering). Null for a linked computer whose port has not been opened yet:
 *  `reach` opens it, and the socket's own connect asks for it first. */
export function addressOf(h: Reachable): Address | null {
  if (!h.link) return { host: h.host, port: h.port };
  const port = ports.get(h.link.fp);
  return port ? { host: '127.0.0.1', port } : null;
}

/** The address to dial, opening the local port first where there is one to
 *  open. Cheap to ask again, and asked again on every return to the
 *  foreground: iOS may have taken the listener while the app was suspended,
 *  and the port that comes back is then not always the one that went. */
export async function reach(h: Reachable): Promise<Address> {
  if (!h.link) return { host: h.host, port: h.port };
  const fp = h.link.fp;
  let going = opening.get(fp);
  if (!going) {
    going = openLink(h.link).finally(() => opening.delete(fp));
    opening.set(fp, going);
  }
  const port = await going;
  ports.set(fp, port);
  return { host: '127.0.0.1', port };
}

/** One authenticated request to a paired computer, including its pinned link. */
export async function callHost<T = any>(h: HostConfig, type: string, data: Record<string, unknown>): Promise<T> {
  if (!h.link && h.device_id) rememberDevice?.(h.token, h.device_id);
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
  ports.delete(h.link.fp);
  void forgetLink(h.link.fp).catch(() => {});
}
