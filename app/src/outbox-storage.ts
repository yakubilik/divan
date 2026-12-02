import { Directory, File, Paths } from 'expo-file-system';
import type { OutboxStorage } from './outbox';

const directory = () => new Directory(Paths.document, 'outbox');
const legacy = () => new File(Paths.document, 'outbox.json');
const revisions = (dir: Directory) => dir.exists
  ? dir.list().filter((f): f is File => f instanceof File && /^\d+\.json$/.test(f.name))
    .sort((a, b) => Number(b.name.slice(0, -5)) - Number(a.name.slice(0, -5))) : [];

/** Rename a complete revision into place. Expo's move cannot replace a file
 *  atomically, so each commit has a new name; the previous commit survives a
 *  failed write or a process exit before rename. Outbox serializes writers. */
export const OUTBOX_STORAGE: OutboxStorage = {
  read: async () => {
    const latest = revisions(directory())[0];
    if (latest) return latest.text();
    const old = legacy();
    return old.exists ? old.text() : null;
  },
  write: async (text) => {
    const dir = directory();
    if (!dir.exists) dir.create({ intermediates: true, idempotent: true });
    const old = revisions(dir);
    const revision = Math.max(Date.now(), Number(old[0]?.name.slice(0, -5) ?? 0) + 1);
    const temp = new File(dir, 'pending.tmp');
    temp.write(text);
    temp.move(new File(dir, `${revision}.json`));
    // Cleanup is after the commit. Failure here cannot make the UI restore a
    // draft whose durable copy is already waiting to be sent.
    for (const file of [...old, legacy()]) {
      try { if (file.exists) file.delete(); } catch { /* retry on the next commit */ }
    }
  },
};
