/** The person's passwords, as the phone reads them (docs/PROTOCOL.md,
 *  "Passwords"). The daemon decrypts; the phone sees a password only in the
 *  answer to `vault.reveal`, and keeps it nowhere but in the state of the
 *  screen that asked (`app/password.tsx`).
 *
 *  What is in here decides something — what a search finds, what a save
 *  sends, which characters a generated password is drawn from — so that
 *  `scripts/test-passwords.cjs` can hold it to that without a phone. */
import { useCallback, useState } from 'react';
import { useFocusEffect } from 'expo-router';
import { uuid } from 'expo-modules-core';
import { useStore } from './store';
import { client } from './ws';
import { errText } from './i18n';

export interface VaultItem {
  id: string; name: string; username: string; uri: string;
  has_password: boolean; has_notes: boolean;
  /** In an organization's collection, seen by every member given it. */
  shared: boolean; collections: string[];
  /** False: this account may only read it. */
  edit: boolean;
  /** False: its collection hides the password from this account, and
   *  `vault.reveal` refuses it (`vault_hidden`). Absent from a daemon that
   *  predates it, which hid nothing. */
  view_password?: boolean;
  revised: string;
}
export interface VaultCollection { id: string; name: string; org: string; read_only: boolean }
export interface VaultList { items: VaultItem[]; collections: VaultCollection[]; unreadable: number }
export interface Secret { password: string; notes: string }

/** How long a revealed password stays on the screen. */
export const REVEAL_MS = 30_000;

/** The last list each computer answered with — names, usernames and
 *  addresses, never a password — in memory only, so that a computer that has
 *  stopped answering still shows what it had. */
const last = new Map<string, VaultList>();
export function lastList(host: string | null): VaultList | null {
  return host ? last.get(host) ?? null : null;
}

/** The list of the computer this phone is holding, asked again each time a
 *  screen that reads it comes into view: after an item was added, changed or
 *  moved to the trash, the screen it was done from is back in view. */
export function useVault() {
  const conn = useStore((s) => s.conn);
  const host = useStore((s) => s.activeHostId);
  const [, bump] = useState(0);
  const [failure, setFailure] = useState<{ code: string | null; message: string } | null>(null);
  const online = conn === 'online';
  const reload = useCallback(() => {
    if (!online || !host) return;
    let live = true;
    setFailure(null);
    client.call<VaultList>('vault.list', {}).then((r) => {
      last.set(host, { items: r?.items ?? [], collections: r?.collections ?? [], unreadable: r?.unreadable ?? 0 });
      if (live) bump((n) => n + 1);
    }).catch((e: any) => {
      if (live) setFailure({ code: e?.code ?? null, message: errText(e?.code, e?.message) });
    });
    return () => { live = false; };
  }, [online, host]);
  useFocusEffect(reload);
  return { list: lastList(host), failure, online, connecting: conn === 'connecting', reload };
}

/** Whether an item is one a search is looking for: the words typed, in its
 *  name, its username or its address, whatever the case. */
export function matches(item: VaultItem, q: string): boolean {
  const want = q.trim().toLowerCase();
  return !want || [item.name, item.username, item.uri].some((v) => (v || '').toLowerCase().includes(want));
}

/** A collection as the share picker names it. */
export function collectionLabel(c: VaultCollection): string {
  return c.org ? `${c.org} / ${c.name}` : c.name;
}

/** What the form holds. `notes` is null while an item's notes are still being
 *  read (they come only with its password), or when they could not be. */
export interface Draft { name: string; username: string; password: string; uri: string; notes: string | null; collection: string }

/** What `vault.save` is sent. A new item carries what was filled in, and a
 *  `collection_id` only when it is to be shared. A change carries the item's
 *  id and only what was changed: the daemon keeps a field that is left out,
 *  so an empty password field leaves the password as it is, and notes that
 *  were never read are never written over. */
export function savePayload(d: Draft, item: VaultItem | null, notesBefore = ''): Record<string, string> {
  const out: Record<string, string> = {};
  const name = d.name.trim(), username = d.username.trim(), uri = d.uri.trim();
  if (!item) {
    out.name = name;
    if (username) out.username = username;
    if (d.password) out.password = d.password;
    if (uri) out.uri = uri;
    if (d.notes) out.notes = d.notes;
    if (d.collection) out.collection_id = d.collection;
    return out;
  }
  out.id = item.id;
  if (name !== item.name) out.name = name;
  if (username !== item.username) out.username = username;
  if (uri !== item.uri) out.uri = uri;
  if (d.password) out.password = d.password;
  if (d.notes !== null && d.notes !== notesBefore) out.notes = d.notes;
  return out;
}

// ── a new password ──────────────────────────────────────────────────────────

const LOWER = 'abcdefghijklmnopqrstuvwxyz';
const UPPER = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
const DIGITS = '0123456789';
const SYMBOLS = '!@#$%^&*-_=+?.,:;~';
const ALPHABET = LOWER + UPPER + DIGITS + SYMBOLS;

/** Bytes from the system's secure generator, and never from `Math.random`.
 *
 *  A phone has no `crypto.getRandomValues`: neither React Native nor Expo
 *  installs one, which is why `ws.ts`'s nonce falls back to `Math.random`
 *  there. What every Expo build does have is the native UUID v4 of
 *  `expo-modules-core`, made by Foundation's `UUID()` on iOS and
 *  `SecureRandom` on Android — both the platform's secure generator. Of its 32
 *  hex digits, 30 are random (the version digit and the variant digit are
 *  not), which is 15 bytes a UUID. */
export function secureBytes(n: number): Uint8Array {
  const out = new Uint8Array(n);
  const c: any = (globalThis as any).crypto;
  if (c && typeof c.getRandomValues === 'function') { c.getRandomValues(out); return out; }
  let hex = '';
  while (hex.length < n * 2) {
    const u = String(uuid?.v4?.() ?? '').replace(/-/g, '');
    if (!/^[0-9a-f]{32}$/i.test(u)) throw new Error('no secure random source');
    hex += u.slice(0, 12) + u.slice(13, 16) + u.slice(17);
  }
  for (let i = 0; i < n; i++) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}

/** Twenty characters, every one of them equally likely, with at least one
 *  lowercase and one uppercase letter, a digit and a symbol — what a sign-up
 *  form asks for. A draw without all four is drawn again rather than patched,
 *  which keeps every acceptable password equally likely. */
export function generatePassword(length = 20, bytes: (n: number) => Uint8Array = secureBytes): string {
  // A byte at or over the largest multiple of the alphabet's size would favour
  // its first characters, so it is thrown away.
  const limit = 256 - (256 % ALPHABET.length);
  for (;;) {
    let out = '';
    while (out.length < length) {
      for (const b of bytes(length * 2)) {
        if (b < limit && out.length < length) out += ALPHABET[b % ALPHABET.length];
      }
    }
    if ([LOWER, UPPER, DIGITS, SYMBOLS].every((set) => [...out].some((ch) => set.includes(ch)))) return out;
  }
}
