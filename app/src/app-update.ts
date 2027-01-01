import Constants from 'expo-constants';
import { Linking, Platform } from 'react-native';
import app from '../app.json';

/** Whether the App Store has a newer Divan than the one running.
 *
 *  Asked of Apple's public lookup by the app's own bundle id, at launch and on
 *  every return to the foreground (components/update-wall.tsx). The answer is
 *  one of three, and only `behind` changes anything: an app that cannot tell
 *  (offline, a non-200, a body without a version, a version it cannot read)
 *  opens exactly as it would have without asking. A newer version that needs a
 *  later iOS than the phone has is `current`: there is nothing to update to. */
export type Verdict =
  | { kind: 'behind'; store: StorePage }
  | { kind: 'current' }
  | { kind: 'unknown' };

/** Where the App Store page is: the app's numeric id, and Apple's own https
 *  link to it, both out of the lookup's answer, so no id is kept in here. */
export type StorePage = { id: number | null; url: string | null };

/** "1.2.10" as [1, 2, 10]; null for anything that is not dot-separated digits. */
export function parseVersion(v: unknown): number[] | null {
  if (typeof v !== 'string' || !/^\d+(\.\d+)*$/.test(v.trim())) return null;
  return v.trim().split('.').map(Number);
}

/** Part by part, as numbers, a missing part counting as 0: 1.1.10 is newer
 *  than 1.1.9, and 1.2 than 1.1.9. Null when either cannot be read. */
export function isNewer(live: unknown, own: unknown): boolean | null {
  const a = parseVersion(live);
  const b = parseVersion(own);
  if (!a || !b) return null;
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d) return d > 0;
  }
  return false;
}

/** The bundle id the running build was made with, read the way push.ts reads
 *  the project id: from the expo config the build carries. */
function ownBundleId(): string | null {
  return Constants.expoConfig?.ios?.bundleIdentifier ?? null;
}

export async function checkStore(
  bundleId: string | null = ownBundleId(),
  own: string = app.expo.version,
  get: typeof fetch = fetch,
): Promise<Verdict> {
  if (Platform.OS !== 'ios' || !bundleId) return { kind: 'unknown' };
  try {
    const res = await get(`https://itunes.apple.com/lookup?bundleId=${encodeURIComponent(bundleId)}`,
      { headers: { 'Cache-Control': 'no-cache' } });
    if (res.status !== 200) return { kind: 'unknown' };
    const hit = (await res.json())?.results?.[0];
    const newer = isNewer(hit?.version, own);
    if (newer === null) return { kind: 'unknown' };
    if (!newer) return { kind: 'current' };
    // A release this phone's iOS is too old for cannot be installed here: the
    // version running is the newest this phone can have.
    if (isNewer(hit.minimumOsVersion, String(Platform.Version)) === true) return { kind: 'current' };
    return { kind: 'behind', store: {
      id: Number.isInteger(hit.trackId) ? hit.trackId : null,
      url: typeof hit.trackViewUrl === 'string' && hit.trackViewUrl.startsWith('https://') ? hit.trackViewUrl : null,
    } };
  } catch {
    return { kind: 'unknown' };
  }
}

/** Ask the phone for the App Store app's page, and Safari's if it will not. */
export async function openStore(store: StorePage): Promise<void> {
  const https = store.url ?? (store.id ? `https://apps.apple.com/app/id${store.id}` : null);
  try {
    if (!store.id) throw new Error('no id');
    await Linking.openURL(`itms-apps://apps.apple.com/app/id${store.id}`);
  } catch {
    if (https) await Linking.openURL(https).catch(() => {});
  }
}
