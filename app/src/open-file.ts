import { Linking, Platform, Share } from 'react-native';
import { Directory, File, Paths } from 'expo-file-system';
import type { HostConfig } from './protocol';
import { reach } from './reach';
import { httpBase } from './ws';
import { t } from './i18n';

type OpenFile = { localUri?: string; path: string; name: string };

/** External viewers receive only a local copy, never the device credential. */
export async function openFile(item: OpenFile, host: HostConfig | null, share = false): Promise<void> {
  if (item.localUri && /^(file|content|blob):/.test(item.localUri)) {
    if (Platform.OS === 'android' && item.localUri.startsWith('content:')) {
      // Sharing accepts app-owned files; retain the picked file's name and type
      // while copying a provider URI into our cache before granting access.
      await withCachedFile(item.name, async (file) => { new File(item.localUri!).copy(file); return file; });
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
  await withCachedFile(item.name, (file) => File.downloadFileAsync(url, file, { headers }));
}

async function withCachedFile(name: string, prepare: (file: File) => Promise<{ uri: string }>): Promise<void> {
  // Separate directories prevent equal filenames from different computers
  // overwriting each other while a viewer is still using a copy.
  const dir = new Directory(Paths.cache, 'external-files', `${Date.now()}-${Math.random().toString(36).slice(2)}`);
  dir.create({ intermediates: true });
  name = name.replace(/[\\/\x00-\x1f]/g, '_');
  try {
    const file = await prepare(new File(dir, name && name !== '.' && name !== '..' ? name : 'document'));
    await shareFile(file.uri);
  } catch (e) {
    // A failed download may leave a partial file on Android.
    if (dir.exists) dir.delete();
    throw e;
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
