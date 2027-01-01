import { requireNativeModule } from 'expo-modules-core';
import { Platform } from 'react-native';

/** Where a linked computer can be found, as its pairing code said: the pin of
 *  its certificate, the door's own addresses, and for when none of them
 *  answers a relay (`host:port`) or a tunnel's host name (docs/LINK.md). */
export interface LinkRoute {
  fp: string;
  addrs: string[];
  relay?: string | null;
  tunnel?: string | null;
}

/** What the door answers a pairing with, less the certificate, which stays in
 *  the keychain beside the key it is for. */
export interface LinkPaired {
  device_id: string;
  token: string;
  name: string;
  port: number;
}

/** What `open` returns for a local loopback listener: its port and the fresh
 *  secret that proves the listener belongs to this process. */
export interface OpenedLink {
  port: number;
  secret?: string;
}

interface LinkModule {
  pair(fp: string, code: string, addrs: string[], relay: string | null, tunnel: string | null): Promise<LinkPaired>;
  open(fp: string, addrs: string[], relay: string | null, tunnel: string | null): Promise<number | OpenedLink>;
  forget(fp: string): Promise<void>;
}

const native: LinkModule | null = (() => {
  if (Platform.OS !== 'ios') return null;
  try {
    return requireNativeModule<LinkModule>('RacLink');
  } catch {
    console.warn('link: the native module is not in this build');
    return null;
  }
})();

/** Whether this build can use a link code at all. */
export const linkAvailable = native !== null;

const missing = () => Promise.reject(Object.assign(new Error('link is not in this build'), { code: 'unavailable' }));

/** Spend a pairing code. Rejects with the door's own reason as `code`
 *  (`bad_code`), or `unreachable` when nothing answered with the right
 *  certificate. */
export function pairLink(route: LinkRoute, code: string): Promise<LinkPaired> {
  return native ? native.pair(route.fp, code, route.addrs, route.relay ?? null, route.tunnel ?? null) : missing();
}

/** The port on 127.0.0.1 that leads to this computer. Cheap to ask again, and
 *  asked again on every return to the foreground. */
export function openLink(route: LinkRoute): Promise<number | OpenedLink> {
  return native ? native.open(route.fp, route.addrs, route.relay ?? null, route.tunnel ?? null) : missing();
}

/** Drop the key and certificate for a computer that was removed. */
export function forgetLink(fp: string): Promise<void> {
  return native ? native.forget(fp) : Promise.resolve();
}
