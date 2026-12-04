import { Linking, Platform, Share } from 'react-native';
import { Directory, File, Paths } from 'expo-file-system';
import type { HostConfig } from './protocol';
import { reach } from './reach';
import { httpBase } from './ws';
import { t } from './i18n';

const activeCopies = new Set<string>();
let cacheGeneration = 0;

function pruneExternalFiles() {
  const root = new Directory(Paths.cache, 'external-files');
  if (root.exists) for (const entry of root.list()) {
    if (!activeCopies.has(entry.uri)) entry.delete();
  }
}

/** Startup and unpairing purge completed copies; active handoffs own their cleanup. */
export function clearExternalFiles() {
  cacheGeneration++;
  if (Platform.OS !== 'web') pruneExternalFiles();
}

type OpenFile = { localUri?: string; path: string; name: string };

/** External viewers receive only a local copy, never the device credential. */
export async function openFile(item: OpenFile, host: HostConfig | null, share = false): Promise<void> {
  const generation = cacheGeneration;
  if (item.localUri && /^(file|content|blob):/.test(item.localUri)) {
    if (Platform.OS === 'android' && item.localUri.startsWith('content:')) {
      // Sharing accepts app-owned files; retain the picked file's name and type
      // while copying a provider URI into our cache before granting access.
      await withCachedFile(generation, item.name, async (file) => { new File(item.localUri!).copy(file); return file; });
    } else if (share || Platform.OS === 'android') await shareFile(item.localUri);
    else await Linking.openURL(item.localUri);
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
  await withCachedFile(generation, item.name, (file) => File.downloadFileAsync(url, file, { headers }));
}

async function withCachedFile(generation: number, name: string, prepare: (file: File) => Promise<{ uri: string }>): Promise<void> {
  if (generation !== cacheGeneration) throw new Error(t('fileOpenFailed'));
  pruneExternalFiles();
  // Separate directories prevent equal filenames from different computers
  // overwriting each other while a viewer is still using a copy.
  const dir = new Directory(Paths.cache, 'external-files', `${Date.now()}-${Math.random().toString(36).slice(2)}`);
  dir.create({ intermediates: true });
  activeCopies.add(dir.uri);
  let shared = false;
  name = name.replace(/[\\/\x00-\x1f]/g, '_');
  try {
    const file = await prepare(new File(dir, name && name !== '.' && name !== '..' ? name : 'document'));
    if (generation !== cacheGeneration) throw new Error(t('fileOpenFailed'));
    await shareFile(file.uri);
    shared = true;
  } finally {
    activeCopies.delete(dir.uri);
    // Android resolves when its chooser returns; the recipient may still be
    // opening the URI. Keep that copy until the next open, startup or unpair.
    if ((!shared || Platform.OS !== 'android' || generation !== cacheGeneration) && dir.exists) dir.delete();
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
