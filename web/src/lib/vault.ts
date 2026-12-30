/** The person's passwords, as the daemon hands them over (docs/PROTOCOL.md,
 *  "Passwords"): the shapes of `vault.*`, and the few rules about them with one
 *  right answer. The screen is `screens/Passwords.tsx`.
 *
 *  A list never carries a password or a note; those come one item at a time
 *  from `vault.reveal`, and are held by the view that asked and nowhere here. */

export interface VaultItem {
  id: string;
  name: string;
  username: string;
  uri: string;
  has_password: boolean;
  has_notes: boolean;
  /** In an organization's collection, seen by every member given it. */
  shared: boolean;
  /** The names of the collections it is in. */
  collections: string[];
  /** False: this account may only read it. */
  edit: boolean;
  /** False: its collection hides the password (and so the notes) from this
   *  account, and `vault.reveal` refuses with `vault_hidden`. Absent from a
   *  daemon older than the field, which hid nothing. */
  view_password?: boolean;
  revised: string;
}

export interface VaultCollection { id: string; name: string; org: string; read_only: boolean }

export interface VaultList { items: VaultItem[]; collections: VaultCollection[]; unreadable: number }

export interface VaultSecret { password: string; notes: string }

/** How long a revealed password stays in a view before it is dropped. */
export const REVEAL_MS = 30_000;

/** What the mailed code opened: a key every `vault.*` request carries, and when
 *  it ends. Kept for this tab, so a reload inside the ten minutes does not cost
 *  another mail; it opens nothing after them, and is not a password. */
export interface VaultUnlock { unlock: string; until: number }
const slot = (hostKey: string) => `divan.vault.${hostKey}`;

export function unlockOf(hostKey: string): VaultUnlock | null {
  try {
    const kept = JSON.parse(sessionStorage.getItem(slot(hostKey)) ?? 'null');
    return kept?.until > Date.now() ? kept : null;
  } catch {
    return null;
  }
}

export function keepUnlock(hostKey: string, unlock: string, seconds: number): void {
  sessionStorage.setItem(slot(hostKey), JSON.stringify({ unlock, until: Date.now() + seconds * 1000 }));
}

/** The items a search box leaves: every word typed is somewhere in the name,
 *  the username or the address. */
export function matching(items: VaultItem[], query: string): VaultItem[] {
  const words = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return items;
  return items.filter((i) => {
    const hay = `${i.name}\n${i.username}\n${i.uri}`.toLocaleLowerCase();
    return words.every((w) => hay.includes(w));
  });
}

/** An address that may be opened as a link: http and https only. Anything else
 *  an item carries (`javascript:`, an app's own scheme, a bare host name) is
 *  shown as text, never put in an `href`. */
export function linkOf(uri: string): string | null {
  try {
    const u = new URL(uri.trim());
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.href : null;
  } catch {
    return null;
  }
}

/** A collection as the Share with list names it: `org / collection`. */
export const collectionLabel = (c: VaultCollection): string => (c.org ? `${c.org} / ${c.name}` : c.name);

const SETS = ['ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz', '0123456789', '!#$%&*+-=?@^_~'];
const ALPHABET = SETS.join('');

/** Twenty characters from the browser's own random source. Each is drawn
 *  without modulo bias (a draw past the last whole run of the alphabet is
 *  thrown back), and a password missing a letter case, a digit or a symbol is
 *  drawn again, since a site that asks for one of each would refuse it. */
export function newPassword(length = 20): string {
  const limit = Math.floor(0x1_0000_0000 / ALPHABET.length) * ALPHABET.length;
  for (;;) {
    let out = '';
    while (out.length < length) {
      for (const n of crypto.getRandomValues(new Uint32Array(length))) {
        if (n < limit && out.length < length) out += ALPHABET[n % ALPHABET.length];
      }
    }
    if (SETS.every((set) => [...out].some((ch) => set.includes(ch)))) return out;
  }
}
