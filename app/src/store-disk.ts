// On-phone persistence for the store: keychain keys, cached language and brand
// packs, cached chat transcripts, and durable host-removal cleanup.
import type * as SecureStoreType from 'expo-secure-store';
import { Directory, File, Paths } from 'expo-file-system';
import { suspendLinks } from './reach';
import { clearExternalFiles } from './open-file';
import { forgetPacks, keepPacksIn } from './lang';
import { keepBrandIn } from './brand';
import { History, type HistoryStorage } from './history';
import type { Outbox } from './outbox';
import type { DefaultsByHost, RemovedHost, State, StoredHost } from './store';

export const HOSTS_KEY = 'rac.hosts';
export const ACTIVE_KEY = 'rac.activeHost';
export const DEFAULTS_KEY = 'rac.defaults';
export const PREFS_KEY = 'rac.prefs';
export const DOORS_KEY = 'rac.boardDoors';

/** The language packs, kept beside the outbox (lang.ts). */
const langFile = () => new File(Paths.document, 'lang-packs.json');
void keepPacksIn({
  read: async () => {
    try { const f = langFile(); return f.exists ? await f.text() : null; } catch { return null; }
  },
  write: (text) => {
    try { const f = langFile(); if (!f.exists) f.create(); f.write(text); } catch { /* this launch only */ }
  },
});

/** The brand pack, kept the same way (brand.ts): the next launch is drawn in it. */
const brandFile = () => new File(Paths.document, 'brand-pack.json');
void keepBrandIn({
  read: async () => {
    try { const f = brandFile(); return f.exists ? await f.text() : null; } catch { return null; }
  },
  write: (text) => {
    try { const f = brandFile(); if (!f.exists) f.create(); f.write(text); } catch { /* this launch only */ }
  },
});

/** Where transcripts are kept (history.ts): one file per chat, in the cache
 *  directory — a transcript here is a copy, the computer has the original, and
 *  iOS may empty this when the phone runs short of room. A phone without the
 *  directory (a test harness) keeps nothing, and every chat opens from the
 *  computer as it always did. */
const historyDir = () => new Directory(Paths.cache, 'chats');
const historyFile = (key: string) => new File(historyDir(), `${key}.json`);
export const HISTORY_STORAGE: HistoryStorage = {
  read: async (key) => {
    try { const f = historyFile(key); return f.exists ? await f.text() : null; } catch { return null; }
  },
  write: async (key, text) => {
    const d = historyDir();
    if (!d.exists) d.create({ intermediates: true, idempotent: true });
    const f = historyFile(key);
    if (!f.exists) f.create();
    f.write(text);
  },
  remove: async (key, strict) => {
    try { const f = historyFile(key); if (f.exists) f.delete(); } catch (e) { if (strict) throw e; }
  },
  list: async (strict) => {
    try {
      const d = historyDir();
      if (!d.exists) return [];
      return d.list().filter((x): x is File => x instanceof File && x.name.endsWith('.json'))
        .map((f) => ({ key: f.name.slice(0, -5), at: f.modificationTime ?? 0 }));
    } catch (e) { if (strict) throw e; return []; }
  },
};

/** The transcripts on this phone's disk. Module-level, like the requests in
 *  flight: nothing a screen draws, and `forgetChat` needs it too. */
export const history = new History({ storage: HISTORY_STORAGE });

/** Write what is waiting, now: the app is leaving the foreground. */
export function saveHistoryNow(): Promise<void> {
  suspendLinks();
  return history.flush();
}

export async function loadJSON<T>(secure: Pick<typeof SecureStoreType, 'getItemAsync'>, key: string, fallback: T): Promise<T> {
  try {
    const raw = await secure.getItemAsync(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    if (Array.isArray(fallback)) return (Array.isArray(parsed) ? parsed : fallback) as T;
    return { ...(fallback as any), ...parsed } as T;
  } catch { return fallback; }
}

export function createHostDisk({ set, get, secure, outbox, defaultsFor }: {
  set: (partial: Partial<State>) => void;
  get: () => State;
  secure: Pick<typeof SecureStoreType, 'getItemAsync' | 'setItemAsync' | 'deleteItemAsync'>;
  outbox: Outbox;
  defaultsFor: (byHost: DefaultsByHost, hostId: string | null) => State['defaults'];
}) {
  // Saved with the host list itself: a removed pairing cannot outlive its
  // cleanup intent, even if the app stops between the two disk writes.
  const pendingRemovals = new Set<string>();
  const removals = new Map<string, Promise<void>>();

  function storedHosts(hosts: StoredHost[], completed?: string): string {
    const removed: RemovedHost[] = [...pendingRemovals]
      .filter((id) => id !== completed && !hosts.some((h) => h.id === id))
      .map((id) => ({ id, removed: true }));
    return JSON.stringify([...hosts, ...removed]);
  }

  function finishRemoval(id: string): Promise<void> {
    if (!pendingRemovals.has(id)) return Promise.resolve();
    const running = removals.get(id);
    if (running) return running;
    const work = (async () => {
      try {
        try { clearExternalFiles(id); } catch (e) { console.warn('external files: cleanup failed', e); }
        forgetPacks(id);
        await outbox.forgetHost(id);
        await history.forgetHost(id, true);
        await secure.setItemAsync(HOSTS_KEY, storedHosts(get().hosts, id));
        pendingRemovals.delete(id);
      } catch (e) {
        outbox.blockHost(id);
        throw e;
      } finally { removals.delete(id); }
    })();
    removals.set(id, work);
    return work;
  }

  async function persistDefaults(byHost: DefaultsByHost) {
    set({ defaultsByHost: byHost, defaults: defaultsFor(byHost, get().activeHostId) });
    await secure.setItemAsync(DEFAULTS_KEY, JSON.stringify(byHost));
  }

  /** Move what is kept under a computer's old id to the id it was paired
   *  again under. Each part on its own: one that cannot be saved is logged
   *  and does not undo the pairing, which is already stored. */
  async function carryOver(from: string, to: string) {
    await outbox.rehost(from, to).catch((e) => console.warn('outbox: could not move to the new pairing', e));
    const byHost = get().defaultsByHost;
    if (byHost[from]) {
      const moved = { ...byHost, [to]: byHost[to] ?? byHost[from] };
      delete moved[from];
      await persistDefaults(moved).catch((e) => console.warn('defaults: could not move to the new pairing', e));
    }
    if (get().prefs.launchHost === from) {
      await get().setPrefs({ launchHost: to }).catch((e) => console.warn('prefs: could not move to the new pairing', e));
    }
  }

  return { pendingRemovals, storedHosts, finishRemoval, persistDefaults, carryOver };
}
