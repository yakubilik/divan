/** Retry identities and completed steps survive a reload. Files themselves stay
 * in the draft's memory; uploaded references can be reused after a failed send. */
import type { Told } from './tell';
import { t } from './i18n';

const KEY = 'rac.deliveries.v1';
const PREFIX = 'rac.delivery.v2/';
const CHECKPOINT = 'rac.delivery.checkpoint.v1/';
// Only running composer callbacks need a retired intent's completed steps.
const running = new Map<string, Delivery>();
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
function registration(id: string): Delivery | undefined {
  const raw = localStorage.getItem(PREFIX + id);
  if (raw === null) return readLegacy()[id];
  try {
    const d = JSON.parse(raw);
    return d && d.id === id && typeof d.key === 'string' && typeof d.signature === 'string' ? d : undefined;
  } catch { return undefined; }
}
function storedDelivery(id: string): Delivery | undefined {
  const d = registration(id);
  if (!d) return undefined;
  try {
    const steps = JSON.parse(localStorage.getItem(CHECKPOINT + id) || '{}');
    return { ...d, ...steps, id: d.id, key: d.key, signature: d.signature };
  } catch { return d; }
}
export function delivery(id: string): Delivery | undefined {
  return storedDelivery(id) ?? running.get(id);
}
function read(): Record<string, Delivery> {
  const ids = new Set(Object.keys(readLegacy()));
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (key?.startsWith(PREFIX)) ids.add(key.slice(PREFIX.length));
  }
  const records: Record<string, Delivery> = {};
  for (const id of ids) {
    const d = storedDelivery(id);
    if (d) records[id] = d;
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

export interface DeliveryIntent {
  picks: Record<string, any>;
  target: { host: string | null; cwd?: string | null; project?: string | null };
}

export function beginDelivery(key: string, text: string, attached: any[], intent?: DeliveryIntent): string {
  collectSuperseded();
  const signature = JSON.stringify(intent === undefined
    ? [text, attached.map(attachmentIdentity)]
    : [text, attached.map(attachmentIdentity), intent]);
  const legacySignature = JSON.stringify([text, attached.map(attachmentIdentity)]);
  const legacy = intent && Object.values(read()).find((d) =>
    d.key === key && d.signature === legacySignature && !d.superseded);
  if (legacy && intent) {
    // Older builds never saved choices. An upgrade alone must not repeat a
    // command whose acknowledgement was lost. Explicit edits already retire
    // this record; unknown routes need that deliberate edit before sending.
    const untouched = !Object.values(intent.picks).some((value) => value !== undefined);
    const sameTarget = !legacy.told || (legacy.told.host === intent.target.host
      && !intent.target.cwd && (legacy.project ?? null) === (intent.target.project ?? null));
    if (!untouched || !sameTarget) throw new Error(t('sendIntentUnknown'));
    persist({ ...legacy, signature });
  }
  // The target or explicit choices may change without editing the words.
  for (const d of Object.values(read())) {
    if (d.key === key && d.signature !== signature) finishDelivery(d.id, true);
  }
  const previous = Object.values(read()).find((d) => d.key === key && d.signature === signature && !d.superseded);
  if (previous && !previous.failed) {
    running.set(previous.id, previous);
    return previous.id;
  }
  const id = newDeliveryId();
  // Retrying a durable refusal creates another request. Lost acknowledgements
  // retain their identity, along with completed setup steps.
  const next = { ...previous, id, key, signature, failed: false, ack: undefined };
  persist(next);
  running.set(id, next);
  if (previous) finishDelivery(previous.id);
  return id;
}
/** Editing retires the retry identity. Each tab's running callback keeps its
 * own steps until it settles; it must not resurrect the abandoned journal. */
export function supersedeDeliveries(key: string) {
  for (const d of Object.values(read()).filter((d) => d.key === key)) finishDelivery(d.id, true);
  compactLegacy();
}
export function saveDelivery(id: string, patch: Partial<Delivery>) {
  const stored = storedDelivery(id);
  const current = stored ?? running.get(id);
  if (!current) return;
  const next = { ...current, ...patch };
  // Persist checkpoints before using them. Quota failures stop the send while
  // its previously durable ID remains available for an unchanged retry.
  if (stored) {
    // Checkpoints never recreate registrations. A callback preempted by another
    // tab's retirement may write an orphan, but that cannot revive its ID.
    const { id: _id, key: _key, signature: _signature, ...steps } = next;
    localStorage.setItem(CHECKPOINT + id, JSON.stringify(steps));
  }
  if (running.has(id)) running.set(id, next);
}
export function releaseDelivery(id: string) {
  running.delete(id);
}
export function finishDelivery(id: string, retiring = false) {
  // Tombstones also outlive v1 compaction: a concurrently read legacy snapshot
  // may still be written by another tab's compactor.
  if (readLegacy()[id] || localStorage.getItem(PREFIX + id) === 'null') {
    localStorage.setItem(PREFIX + id, 'null');
  } else localStorage.removeItem(PREFIX + id);
  localStorage.removeItem(CHECKPOINT + id);
  if (!retiring) releaseDelivery(id);
}
function compactLegacy() {
  const legacy = readLegacy();
  const kept = Object.fromEntries(Object.entries(legacy).filter(([id, d]) =>
    !d.superseded && localStorage.getItem(PREFIX + id) !== 'null'));
  if (Object.keys(kept).length !== Object.keys(legacy).length) {
    localStorage.setItem(KEY, JSON.stringify(kept));
  }
}
function collectSuperseded() {
  // Retired v1 entries already carry their terminal marker. Shrink that map
  // first, even when there is no quota left for an additional tombstone.
  compactLegacy();
  // Older builds left retired payloads behind. Never collect by age or size:
  // an unchanged request with a lost ACK must retain its identity indefinitely.
  for (const d of Object.values(read())) if (d.superseded) finishDelivery(d.id, true);
  compactLegacy();
  const keys = Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i));
  for (const key of keys) {
    if (key?.startsWith(CHECKPOINT) && !registration(key.slice(CHECKPOINT.length))) {
      localStorage.removeItem(key);
    }
  }
}

/** Enter belongs to the input method until the candidate has been committed.
 * Safari can report the final composition key as 229 without isComposing. */
export const sendsOnEnter = (e: { key: string; shiftKey: boolean; isComposing?: boolean; keyCode?: number }) =>
  e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229;
