import { Linking, Platform, Share } from 'react-native';
import { Directory, File, Paths } from 'expo-file-system';
import type { HostConfig } from './protocol';
import { reach } from './reach';
import { httpBase } from './ws';
import { t } from './i18n';
import { cacheKey } from './render-cache';

const activeCopies = new Set<string>();
const hostGenerations = new Map<string, number>();
let cacheGeneration = 0;
const HANDOFF_GRACE_MS = 24 * 60 * 60 * 1000;

function deleteCopy(entry: Directory | File) {
  if (entry.exists) entry.delete();
}

function pruneExternalFiles(scope?: string, all = false) {
  const root = new Directory(Paths.cache, 'external-files');
  if (root.exists) for (const entry of root.list()) {
    if (scope && !entry.name.startsWith(`${scope}~`)) continue;
    if (activeCopies.has(entry.uri)) continue;
    const created = Number(entry.name.split('~')[1]);
    const age = Date.now() - created;
    if (!all && Number.isFinite(created) && age >= 0 && age < HANDOFF_GRACE_MS) continue;
    deleteCopy(entry);
  }
}

/** Startup prunes old copies; unpairing affects only that computer. */
export function clearExternalFiles(hostId?: string) {
  const scope = hostId == null ? undefined : cacheKey(hostId);
  if (scope) hostGenerations.set(scope, (hostGenerations.get(scope) ?? 0) + 1);
  else cacheGeneration++;
  if (Platform.OS !== 'web') pruneExternalFiles(scope, hostId != null);
}

type OpenFile = { localUri?: string; path: string; name: string };

function remoteFileName(name: string, url: string): string {
  let ext = '';
  let base = '';
  try {
    const seg = decodeURIComponent(new URL(url).pathname.split('/').pop() || '');
    const m = /\.[a-z0-9]{1,8}$/i.exec(seg);
    ext = m ? m[0] : '';
    base = seg;
  } catch {}
  const trimmed = (name || '').trim();
  if (!trimmed || /^https?:\/\//i.test(trimmed)) return base || `image${ext}`;
  return ext && !/\.[a-z0-9]{1,8}$/i.test(trimmed) ? `${trimmed}${ext}` : trimmed;
}

/** External viewers receive only a local copy, never the device credential. */
export async function openFile(item: OpenFile, host: HostConfig | null, share = false): Promise<void> {
  const scope = host ? cacheKey((host as HostConfig & { id?: string }).id || host.device_id || `${host.host}:${host.port}`) : 'local';
  const generation = `${cacheGeneration}:${hostGenerations.get(scope) ?? 0}`;
  if (item.localUri && /^(file|content|blob):/.test(item.localUri)) {
    if (Platform.OS === 'android' && item.localUri.startsWith('content:')) {
      // Sharing accepts app-owned files; retain the picked file's name and type
      // while copying a provider URI into our cache before granting access.
      await withCachedFile(scope, generation, item.name, async (file) => { new File(item.localUri!).copy(file); return file; });
    } else if (share || Platform.OS === 'android') await shareFile(item.localUri);
    else await Linking.openURL(item.localUri);
    return;
  }
  const remoteUrl = [item.localUri, item.path].find((u) => !!u && /^https?:\/\//i.test(u.trim()))?.trim();
  if (remoteUrl) {
    if (Platform.OS === 'web') {
      const response = await fetch(remoteUrl);
      if (!response.ok) throw new Error(t('fileOpenFailed'));
      const local = URL.createObjectURL(await response.blob());
      try { await Linking.openURL(local); }
      finally { setTimeout(() => URL.revokeObjectURL(local), 60_000); }
      return;
    }
    await withCachedFile(scope, generation, remoteFileName(item.name, remoteUrl),
      (file) => File.downloadFileAsync(remoteUrl, file));
    return;
  }
  if (!host) throw new Error(t('wsNotConnected'));
  const at = await reach(host);
  const url = `${httpBase(at.host, at.port)}/files?path=${encodeURIComponent(item.path)}`;
  const headers = { Authorization: `Bearer ${host.token}` };
  if (Platform.OS === 'web') {
    const response = await fetch(url, { headers });
    if (!response.ok) throw new Error(t('fileOpenFailed'));
    const local = URL.createObjectURL(await response.blob());
    try { await Linking.openURL(local); }
    finally { setTimeout(() => URL.revokeObjectURL(local), 60_000); }
    return;
  }
  await withCachedFile(scope, generation, item.name, (file) => File.downloadFileAsync(url, file, { headers }));
}

async function withCachedFile(scope: string, generation: string, name: string, prepare: (file: File) => Promise<{ uri: string }>): Promise<void> {
  const current = () => generation === `${cacheGeneration}:${hostGenerations.get(scope) ?? 0}`;
  if (!current()) throw new Error(t('fileOpenFailed'));
  pruneExternalFiles();
  // Separate directories prevent equal filenames from different computers
  // overwriting each other while a viewer is still using a copy.
  const dir = new Directory(Paths.cache, 'external-files', `${scope}~${Date.now()}~${Math.random().toString(36).slice(2)}`);
  dir.create({ intermediates: true });
  activeCopies.add(dir.uri);
  let shared = false;
  name = name.replace(/[\\/\x00-\x1f]/g, '_');
  try {
    const file = await prepare(new File(dir, name && name !== '.' && name !== '..' ? name : 'document'));
    if (!current()) throw new Error(t('fileOpenFailed'));
    await shareFile(file.uri);
    shared = true;
  } finally {
    activeCopies.delete(dir.uri);
    // Android resolves when its chooser returns; the recipient may still be
    // opening the URI, or uploading lazily. Prune next-day copies on a later
    // open/startup; never delete from a background timer under the recipient.
    if (!shared || Platform.OS !== 'android' || !current()) deleteCopy(dir);
  }
}

async function shareFile(uri: string): Promise<void> {
  if (Platform.OS === 'android') {
    // Expo's FileProvider sends EXTRA_STREAM with a MIME type and temporary
    // read permission; a plain file URL or text share cannot grant that access.
    const Sharing = require('expo-sharing') as typeof import('expo-sharing');
    await Sharing.shareAsync(uri, { mimeType: new File(uri).type || 'application/octet-stream' });
    return;
  }
  await Share.share(Platform.OS === 'ios' ? { url: uri } : { message: uri });
}
