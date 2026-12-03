import { Directory, File, Paths } from 'expo-file-system';
import type { OutboxStorage, OutMsg } from './outbox';
import { t } from './i18n';

const directory = () => new Directory(Paths.document, 'outbox');
const warning = () => new File(directory(), 'recovery.pending');
const legacy = () => new File(Paths.document, 'outbox.json');
const revisions = (dir: Directory) => dir.exists
  ? dir.list().filter((f): f is File => f instanceof File && /^\d+\.json$/.test(f.name))
    .sort((a, b) => Number(b.name.slice(0, -5)) - Number(a.name.slice(0, -5))) : [];

function isMessage(m: any): m is OutMsg {
  return m && typeof m === 'object' && typeof m.client_id === 'string' && !!m.client_id
    && typeof m.chat_id === 'string' && !!m.chat_id && typeof m.host === 'string' && !!m.host
    && typeof m.text === 'string' && Number.isFinite(m.at)
    && ['sending', 'failed', 'sent'].includes(m.state)
    && (m.error == null || typeof m.error === 'string')
    && (m.error_code == null || typeof m.error_code === 'string')
    && Array.isArray(m.attachments) && m.attachments.every((a: any) => a && typeof a.path === 'string' && typeof a.name === 'string');
}

/** A truncated array can still contain complete messages. Split only at the
 *  outer array's commas; braces and escaped quotes inside text are data. */
function parse(raw: string): { items: OutMsg[]; valid: boolean } {
  let value: unknown;
  try { value = JSON.parse(raw); } catch {
    const parts: unknown[] = [];
    if (raw.trimStart().startsWith('[')) {
      let depth = 0, quoted = false, escaped = false, start = raw.indexOf('[') + 1;
      for (let i = start; i < raw.length; i++) {
        const c = raw[i];
        if (quoted) {
          if (escaped) escaped = false;
          else if (c === '\\') escaped = true;
          else if (c === '"') quoted = false;
        } else if (c === '"') quoted = true;
        else if (depth === 0 && (c === ',' || c === ']')) {
          try { parts.push(JSON.parse(raw.slice(start, i))); } catch { /* preserved in the damaged file */ }
          start = i + 1;
          if (c === ']') break;
        } else if (c === '[' || c === '{') depth++;
        else if (c === ']' || c === '}') depth--;
      }
      if (depth === 0 && !quoted) {
        try { parts.push(JSON.parse(raw.slice(start))); } catch { /* unfinished last record */ }
      }
    }
    return { items: parts.filter(isMessage), valid: false };
  }
  return Array.isArray(value)
    ? { items: value.filter(isMessage), valid: value.every((m) => isMessage(m) && m.state !== 'sent') && new Set(value.map((m) => m.client_id)).size === value.length }
    : { items: [], valid: false };
}

/** Keep one known-good predecessor. A failed write or rename leaves the last
 *  commit in place; cleanup cannot change whether the new commit succeeded. */
function writeRevision(text: string, previous?: File) {
  const dir = directory();
  if (!dir.exists) dir.create({ intermediates: true, idempotent: true });
  const old = revisions(dir);
  const revision = Math.max(Date.now(), Number(old[0]?.name.slice(0, -5) ?? 0) + 1);
  const temp = new File(dir, 'pending.tmp');
  temp.write(text);
  temp.move(new File(dir, `${revision}.json`));
  for (const file of [...old, legacy()]) {
    if (file.uri === previous?.uri) continue;
    try { if (file.exists) file.delete(); } catch { /* retry on the next commit */ }
  }
}

export const OUTBOX_STORAGE: OutboxStorage = {
  read: async (onRecovery) => {
    const dir = directory();
    const old = legacy();
    const candidates = [...revisions(dir), ...(old.exists ? [old] : [])];
    const damaged: { file: File; raw: string; items: OutMsg[] }[] = [];
    let previous: File | undefined;
    let saved: OutMsg[] = [];
    let raw: string | null = null;
    for (const file of candidates) {
      // An unreadable file might be perfectly good. Leave every byte alone and
      // let the caller retry an I/O failure instead of treating it as damage.
      raw = await file.text();
      const parsed = parse(raw);
      if (parsed.valid) { previous = file; saved = parsed.items; break; }
      damaged.push({ file, raw, items: parsed.items });
    }
    if (damaged.length) {
      if (!dir.exists) dir.create({ intermediates: true, idempotent: true });
      for (const entry of damaged) {
        const archive = new File(dir, `${Date.now()}-${Math.random().toString(36).slice(2)}-${entry.file.name}.corrupt`);
        entry.file.copy(archive);
      }
      warning().write('');
      const recovered = new Map(saved.map((m) => [m.client_id, m]));
      for (const entry of damaged.reverse()) for (const m of entry.items) recovered.set(m.client_id, m);
      // A predecessor may include a message already delivered or discarded.
      // Never replay uncertain work without the person's explicit retry.
      raw = JSON.stringify([...recovered.values()].map((m) => ({ ...m, state: 'failed', error: t('outRecoveredRetry') })));
      writeRevision(raw, previous);
    }
    if (warning().exists) onRecovery?.();
    return raw;
  },
  dismissRecovery: async () => { const file = warning(); if (file.exists) file.delete(); },
  purgeRecovery: async () => {
    // Explicit deletion outranks retaining diagnostics that cannot be safely
    // attributed to one host. The current snapshot keeps every other message.
    const dir = directory();
    const latest = revisions(dir)[0];
    for (const file of [...(dir.exists ? dir.list() : []), legacy()]) {
      if (file instanceof File && file.uri !== latest?.uri && file.exists) file.delete();
    }
  },
  write: async (text) => {
    const old = legacy();
    writeRevision(text, revisions(directory())[0] ?? (old.exists ? old : undefined));
  },
};
