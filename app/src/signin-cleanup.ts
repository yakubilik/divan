import * as SecureStore from 'expo-secure-store';
import type { HostConfig } from './protocol';
import { callHost } from './reach';
import { t } from './i18n';

/** How long a moved sign-in's import is waited for: the computer proves it
 *  with a turn of the tool, which it gives 90 seconds, before it answers. */
export const IMPORT_TIMEOUT_MS = 150_000;

/** Only bookkeeping is persisted; exported credentials never leave memory. */
export type SignInCleanup = {
  sourceHostId: string;
  sourceComputer?: SourceComputer;
  sourceHostName: string;
  sourceAccountId: string;
  targetAccountId: string;
  cleanupToken?: string;
};

type SourceComputer = { fp: string } | { host: string; port: number };

export function cleanupComputer(source: HostConfig): SourceComputer {
  return source.link ? { fp: source.link.fp } : { host: source.host, port: source.port };
}

export function cleanupSource(pending: SignInCleanup, hosts: (HostConfig & { id: string })[]): HostConfig | undefined {
  const identity = pending.sourceComputer;
  // Old records can only be upgraded while their original pairing is present.
  if (!identity) return hosts.find((h) => h.id === pending.sourceHostId);
  return hosts.find((h) => 'fp' in identity
    ? h.link?.fp === identity.fp
    : !h.link && h.host === identity.host && h.port === identity.port);
}

// Fixed-width UTF-16 encoding is reversible and collision-free, including for
// manual host:port IDs. The separate namespace preserves old valid keys.
const key = (id: string) => `rac.signin-cleanup-v2.${id.split('').map((c) => c.charCodeAt(0).toString(16).padStart(4, '0')).join('')}`;
const legacyKey = (id: string) => /^[\w.-]+$/.test(id) ? `rac.signin-cleanup.${id}` : null;

async function saveCleanup(targetHostId: string, pending: SignInCleanup): Promise<void> {
  await SecureStore.setItemAsync(key(targetHostId), JSON.stringify(pending));
  const old = legacyKey(targetHostId);
  if (old) await SecureStore.deleteItemAsync(old);
}

export async function readCleanup(targetHostId: string, hosts: (HostConfig & { id: string })[] = []): Promise<SignInCleanup | null> {
  let raw = await SecureStore.getItemAsync(key(targetHostId));
  const old = legacyKey(targetHostId);
  if (!raw && old) {
    raw = await SecureStore.getItemAsync(old);
    if (raw) await saveCleanup(targetHostId, JSON.parse(raw));
  }
  if (!raw) return null;
  const pending: SignInCleanup = JSON.parse(raw);
  if (!pending || ['sourceHostId', 'sourceHostName', 'sourceAccountId', 'targetAccountId']
      .some((field) => typeof (pending as any)[field] !== 'string')) throw new Error(t('moveCleanupUnreadable'));
  const identity = pending.sourceComputer;
  if (identity && !(('fp' in identity && typeof identity.fp === 'string') ||
      ('host' in identity && typeof identity.host === 'string' && Number.isInteger(identity.port)))) {
    throw new Error(t('moveCleanupUnreadable'));
  }
  const source = !pending.sourceComputer && cleanupSource(pending, hosts);
  if (source) {
    pending.sourceComputer = cleanupComputer(source);
    await saveCleanup(targetHostId, pending);
  }
  return pending;
}

export async function finishCleanup(targetHostId: string, pending: SignInCleanup, source: HostConfig): Promise<void> {
  // Save before asking the source: a lost reply must be retryable after restart.
  await saveCleanup(targetHostId, { ...pending, sourceComputer: cleanupComputer(source) });
  if (typeof pending.cleanupToken !== 'string' || !/^[0-9a-f]{64}$/.test(pending.cleanupToken)) {
    throw new Error(t('moveCleanupLegacy'));
  }
  try {
    // Never use account.forget: old daemons silently ignore unknown guard fields.
    const result = await callHost<{ cleaned?: boolean }>(source, 'account.transfer_cleanup', {
      account_id: pending.sourceAccountId, cleanup_token: pending.cleanupToken,
    });
    if (result?.cleaned !== true) throw new Error(t('moveCleanupUpgrade'));
  } catch (e: any) {
    if (/unknown (type|method)/i.test(e?.message ?? '')) throw new Error(t('moveCleanupUpgrade'));
    throw e;
  }
  await clearCleanup(targetHostId);
}

/** Acknowledging a manual review only clears local bookkeeping, never a login. */
export async function clearCleanup(targetHostId: string): Promise<void> {
  const old = legacyKey(targetHostId);
  if (old) await SecureStore.deleteItemAsync(old);
  await SecureStore.deleteItemAsync(key(targetHostId));
}
