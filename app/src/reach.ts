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

/** A linked computer was removed: its key and certificate go with it. */
export function unreach(h: Reachable): void {
  if (!h.link) return;
  ports.delete(h.link.fp);
  void forgetLink(h.link.fp).catch(() => {});
}
