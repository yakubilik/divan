import { create } from 'zustand';
import { attachmentIdentity, storedAttachment, supersedeDeliveries } from './delivery';

/** What has been typed into a chat and not sent, kept with the chat it was
 *  typed into.
 *
 *  The composer used to hold this itself, and the composer is one component
 *  that stays mounted while the chat under it changes — so half a message
 *  written in one chat was sitting in the box of the next one opened, where
 *  Enter would have sent it to the wrong agent. Where the composer *was*
 *  remounted the words were simply gone. Neither is what a draft is: it belongs
 *  to the conversation, and it should be there when you come back to it.
 *
 *  Words and attachment references survive a reload. Browser File bytes stay
 *  in memory; their metadata survives so a retry can reuse a completed upload
 *  without changing the message's identity. Missing uploads need reselection.
 */
const KEY = 'rac.drafts.v1';
const ATTACHED_KEY = 'rac.draft-attachments.v1';

/** Enough for every chat a person has half a thought in, and a ceiling so that
 *  a year of abandoned sentences does not live in the browser for ever. */
const MAX_DRAFTS = 60;

function read(): Record<string, string> {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || '{}');
    return raw && typeof raw === 'object' ? raw : {};
  } catch {
    return {};
  }
}

function write(drafts: Record<string, string>): void {
  try { localStorage.setItem(KEY, JSON.stringify(drafts)); } catch { /* private mode: memory only */ }
}

function readAttached(): Record<string, any[]> {
  try {
    const raw = JSON.parse(localStorage.getItem(ATTACHED_KEY) || '{}');
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
    return Object.fromEntries(Object.entries(raw).filter((entry): entry is [string, any[]] => Array.isArray(entry[1])));
  } catch { return {}; }
}

function writeAttached(attached: Record<string, any[]>): void {
  try {
    const stored = Object.fromEntries(Object.entries(attached).map(([key, list]) => [key, list.map(storedAttachment)]));
    localStorage.setItem(ATTACHED_KEY, JSON.stringify(stored));
  } catch { /* private mode: memory only */ }
}

export function missingAttachment(list: any[], file: any): number {
  const identity = JSON.stringify(attachmentIdentity(file));
  return list.findIndex((a) => a.missingFile && JSON.stringify(attachmentIdentity(a)) === identity);
}

/** Reselection fills the original slot, preserving upload order and retry id. */
export function appendAttachments(current: any[], additions: any[]): any[] {
  const next = [...current];
  for (const file of additions) {
    const index = missingAttachment(next, file);
    if (index < 0) next.push(file); else next[index] = file;
  }
  return next;
}

interface DraftState {
  text: Record<string, string>;
  attached: Record<string, any[]>;
  setText: (key: string, next: string | ((was: string) => string)) => void;
  setAttached: (key: string, next: any[] | ((was: any[]) => any[])) => void;
  /** The message went: nothing of it is a draft any more. */
  clear: (key: string) => void;
  acknowledge: (key: string, text: string, attached: any[]) => void;
}

/** Stable, so a selector returning it does not look like a change every time. */
const NONE: any[] = [];

export const useDrafts = create<DraftState>((set, get) => ({
  text: read(),
  attached: readAttached(),
  setText: (key, next) => {
    const was = get().text[key] ?? '';
    const said = typeof next === 'function' ? next(was) : next;
    if (said === was) return;
    supersedeDeliveries(key);
    const text = { ...get().text };
    // An empty box is not a draft. Dropping it rather than storing '' is what
    // keeps the map the size of what is actually half-written.
    if (said) text[key] = said; else delete text[key];
    const keys = Object.keys(text);
    // Insertion order is age: the oldest go first when there are too many.
    for (const old of keys.slice(0, Math.max(0, keys.length - MAX_DRAFTS))) delete text[old];
    write(text);
    set({ text });
  },
  setAttached: (key, next) => {
    const was = get().attached[key] ?? NONE;
    const list = typeof next === 'function' ? next(was) : next;
    if (JSON.stringify(list.map(attachmentIdentity)) !== JSON.stringify(was.map(attachmentIdentity))) {
      supersedeDeliveries(key);
    }
    const attached = { ...get().attached };
    if (list.length) attached[key] = list; else delete attached[key];
    writeAttached(attached);
    set({ attached });
  },
  acknowledge: (key, text, attached) => {
    // Only the version acknowledged by the computer has left the box.
    if (draftText(get(), key) === text) get().setText(key, '');
    get().setAttached(key, (current) => current.filter((a) => !attached.includes(a)));
  },
  clear: (key) => {
    supersedeDeliveries(key);
    const text = { ...get().text };
    const attached = { ...get().attached };
    delete text[key];
    delete attached[key];
    write(text);
    writeAttached(attached);
    set({ text, attached });
  },
}));

/** Which chat a draft belongs to. The computer is part of it: two machines
 *  hand out chat ids independently. */
export const draftKey = (hostKey: string, chatId: string): string => `${hostKey}/${chatId}`;

export const draftText = (s: DraftState, key: string): string => s.text[key] ?? '';
export const draftAttached = (s: DraftState, key: string): any[] => s.attached[key] ?? NONE;
