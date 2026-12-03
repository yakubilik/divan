/** Retry identities and completed steps survive a reload. Files themselves stay
 * in the draft's memory; uploaded references can be reused after a failed send. */
import type { Told } from './tell';
import { t } from './i18n';

const KEY = 'rac.deliveries.v1';
const PREFIX = 'rac.delivery.v2/';
export interface Delivery {
  id: string;
  key: string;
  signature: string;
  told?: Told;
  project?: string | null;
  uploaded?: any[];
  failed?: boolean;
  superseded?: boolean;
  ack?: { accepted: boolean; queued: boolean; client_id?: string };
}
/** A reload cannot restore a browser File. Keep its identity so an unresolved
 * send still finds its uploaded references, or asks for the missing file. */
export interface MissingFile {
  name: string;
  size: number;
  type: string;
  lastModified: number;
  missingFile: true;
}
export type SendFile = File | MissingFile;

export function storedAttachment(a: any): any {
  const f = a.file ?? (typeof a.lastModified === 'number' ? a : null);
  if (!f) return a;
  const metadata: MissingFile = {
    name: f.name, size: f.size, type: f.type, lastModified: f.lastModified, missingFile: true,
  };
  // Held attachments also carry a tray id and a media kind. Neither is a URL
  // to a file on the computer until the upload has completed.
  return a.path ? { ...a, ...metadata, file: undefined } : metadata;
}

export function requireFile(file: SendFile): File {
  if ('missingFile' in file) throw new Error(t('sendFileMissing', { name: file.name }));
  return file;
}

export function attachmentIdentity(a: any): any {
  const f = a.file ?? (typeof a.lastModified === 'number' ? a : null);
  return f ? { name: f.name, size: f.size, type: f.type, modified: f.lastModified } : a;
}
function readLegacy(): Record<string, Delivery> {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || '{}');
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
    return Object.fromEntries(Object.entries(raw).filter(([, d]: any) =>
      d && typeof d.id === 'string' && typeof d.key === 'string' && typeof d.signature === 'string')) as Record<string, Delivery>;
  } catch { return {}; }
}
export function delivery(id: string): Delivery | undefined {
  const raw = localStorage.getItem(PREFIX + id);
  if (raw === null) return readLegacy()[id];
  try {
    const d = JSON.parse(raw);
    return d && d.id === id && typeof d.key === 'string' && typeof d.signature === 'string' ? d : undefined;
  } catch { return undefined; }
}
function read(): Record<string, Delivery> {
  const records = readLegacy();
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (!key?.startsWith(PREFIX)) continue;
    const id = key.slice(PREFIX.length);
    const d = delivery(id);
    if (d) records[id] = d; else delete records[id];
  }
  return records;
}
function persist(d: Delivery) {
  // Only this delivery changes. Another tab's pending sends and ACKs must
  // never be overwritten by a stale module snapshot. A failed write aborts
  // before a new identity can reach the computer without surviving reload.
  localStorage.setItem(PREFIX + d.id, JSON.stringify(d));
}
/** getRandomValues also works on a panel served over HTTP on a private network;
 * randomUUID is restricted to secure contexts. This id is opaque to the daemon. */
export const newDeliveryId = (): string => Array.from(crypto.getRandomValues(new Uint8Array(16)),
  (byte) => byte.toString(16).padStart(2, '0')).join('');

export function beginDelivery(key: string, text: string, attached: any[]): string {
  const signature = JSON.stringify([text, attached.map(attachmentIdentity)]);
  const previous = Object.values(read()).find((d) => d.key === key && d.signature === signature && !d.superseded);
  if (previous && !previous.failed) return previous.id;
  const id = newDeliveryId();
  // Retrying a durable refusal creates another request. Lost acknowledgements
  // retain their identity, along with completed setup steps.
  persist({ ...previous, id, key, signature, failed: false, ack: undefined });
  if (previous) finishDelivery(previous.id);
  return id;
}
/** Editing a draft starts a separate intent even if its text later matches.
 * Keep old records available to in-flight callbacks, but never retry them from
 * the changed composer. An unchanged draft still retries across reloads. */
export function supersedeDeliveries(key: string) {
  const current = Object.values(read()).filter((d) => d.key === key && !d.superseded);
  for (const d of current) saveDelivery(d.id, { superseded: true });
}
export function saveDelivery(id: string, patch: Partial<Delivery>) {
  const current = delivery(id);
  if (current) persist({ ...current, ...patch });
}
export function finishDelivery(id: string) {
  // Keep the v1 map read-only: migrating a cached whole map could resurrect
  // another tab's completed send. A tombstone masks only this legacy record.
  if (readLegacy()[id]) localStorage.setItem(PREFIX + id, 'null');
  else localStorage.removeItem(PREFIX + id);
}

/** Enter belongs to the input method until the candidate has been committed.
 * Safari can report the final composition key as 229 without isComposing. */
export const sendsOnEnter = (e: { key: string; shiftKey: boolean; isComposing?: boolean; keyCode?: number }) =>
  e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229;
