import { create } from 'zustand';
import { t } from './i18n';
import { attachmentIdentity, storedAttachment, supersedeDraftDelivery } from './delivery';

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
const CHOICES_KEY = 'rac.draft-choices.v1/';
const TAB_CHOICES_KEY = 'rac.draft-choices.v1';
const tabStorage = (() => { try { return window.sessionStorage; } catch { return undefined; } })();

/** Enough for every chat a person has half a thought in, and a ceiling so that
 *  a year of abandoned sentences does not live in the browser for ever. */
const MAX_DRAFTS = 60;

function read(): Record<string, string> {
  try {
    const raw = JSON.parse(tabStorage?.getItem(KEY) ?? localStorage.getItem(KEY) ?? '{}');
    return raw && typeof raw === 'object' ? raw : {};
  } catch {
    return {};
  }
}

function readShared(): Record<string, string> {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) ?? '{}');
    return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  } catch {
    return {};
  }
}

function write(drafts: Record<string, string>, key: string): void {
  try { tabStorage?.setItem(KEY, JSON.stringify(drafts)); } catch { /* private mode: memory only */ }
  try {
    const shared = readShared();
    delete shared[key];
    if (drafts[key]) shared[key] = drafts[key];
    const keys = Object.keys(shared);
    for (const old of keys.slice(0, Math.max(0, keys.length - MAX_DRAFTS))) delete shared[old];
    localStorage.setItem(KEY, JSON.stringify(shared));
  } catch { /* private mode: memory only */ }
}

function readSharedAttached(): Record<string, any[]> {
  try {
    const raw = JSON.parse(localStorage.getItem(ATTACHED_KEY) ?? '{}');
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
    return Object.fromEntries(Object.entries(raw).filter((entry): entry is [string, any[]] => Array.isArray(entry[1])));
  } catch { return {}; }
}

function readAttached(): Record<string, any[]> {
  try {
    const raw = JSON.parse(tabStorage?.getItem(ATTACHED_KEY) ?? localStorage.getItem(ATTACHED_KEY) ?? '{}');
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
    return Object.fromEntries(Object.entries(raw).filter((entry): entry is [string, any[]] => Array.isArray(entry[1])));
  } catch { return {}; }
}

function writeAttached(attached: Record<string, any[]>, key: string): void {
  const stored = Object.fromEntries(Object.entries(attached).map(([k, list]) => [k, list.map(storedAttachment)]));
  try { tabStorage?.setItem(ATTACHED_KEY, JSON.stringify(stored)); } catch { /* private mode: memory only */ }
  try {
    const shared = readSharedAttached();
    delete shared[key];
    if (stored[key]?.length) shared[key] = stored[key];
    localStorage.setItem(ATTACHED_KEY, JSON.stringify(shared));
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

function readChoices(): Record<string, Record<string, any>> {
  const choices: Record<string, Record<string, any>> = {};
  try {
    const saved = tabStorage?.getItem(TAB_CHOICES_KEY);
    if (saved) {
      const value = JSON.parse(saved);
      return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
    }
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key?.startsWith(CHOICES_KEY)) continue;
      try {
        const value = JSON.parse(localStorage.getItem(key) || 'null');
        if (value && typeof value === 'object' && !Array.isArray(value)) choices[key.slice(CHOICES_KEY.length)] = value;
      } catch { /* An unreadable draft must not hide the others. */ }
    }
  } catch { /* Storage is unavailable. */ }
  return choices;
}

// Capture the initial draft too, so another panel cannot change its settings
// or attachments underneath a same-tab reload after a lost acknowledgement.
const initialText = read(), initialAttached = readAttached(), initialChoices = readChoices();
try {
  tabStorage?.setItem(KEY, JSON.stringify(initialText));
  tabStorage?.setItem(ATTACHED_KEY, JSON.stringify(initialAttached));
  tabStorage?.setItem(TAB_CHOICES_KEY, JSON.stringify(initialChoices));
} catch { /* A send still requires a durable recovery snapshot. */ }

interface DraftState {
  text: Record<string, string>;
  choices: Record<string, Record<string, any>>;
  choiceErrors: Record<string, string | undefined>;
  setChoices: (key: string, next: Record<string, any> | ((was: Record<string, any>) => Record<string, any>)) => boolean;
  attached: Record<string, any[]>;
  setText: (key: string, next: string | ((was: string) => string)) => void;
  setAttached: (key: string, next: any[] | ((was: any[]) => any[])) => void;
  /** The message went: nothing of it is a draft any more. */
  clear: (key: string) => void;
  acknowledge: (key: string, text: string, attached: any[]) => void;
}

/** What stays in the box once the computer has acknowledged `sent`, given the
 *  `draft` the box holds by then.
 *
 *  The acknowledgement takes a moment, and the box is not locked while it is
 *  on its way: the next message is often already being typed. Clearing only a
 *  draft exactly equal to what went left the whole of it — the sent words
 *  included — after a single keystroke in that moment, and the next Enter sent
 *  them a second time. So:
 *  - the draft still reads `sent` followed by more: only the more stays, from
 *    its first character that is not a space or a line break;
 *  - the draft is `sent` with characters taken off its end (Backspace during
 *    the flight): nothing of it is a draft any more;
 *  - the draft was rewritten into something else: it is kept as it is.
 *  An attachment-only send (`sent` empty) leaves the words alone. */
export function unsent(draft: string, sent: string): string {
  if (draft === sent) return '';
  if (sent && draft.startsWith(sent)) return draft.slice(sent.length).replace(/^\s+/, '');
  if (sent.startsWith(draft)) return '';
  return draft;
}

/** Stable, so a selector returning it does not look like a change every time. */
const NONE: any[] = [];

export const useDrafts = create<DraftState>((set, get) => ({
  text: initialText,
  choices: initialChoices,
  choiceErrors: {},
  setChoices: (key, next) => {
    const was = draftChoices(get(), key);
    const picked = typeof next === 'function' ? next(was) : next;
    if (JSON.stringify(picked) === JSON.stringify(was)) {
      set({ choiceErrors: { ...get().choiceErrors, [key]: undefined } });
      return true;
    }
    // Choosing B and then returning to A is still a new request. An unchanged
    // retry, including after reload, keeps both its choices and its identity.
    try {
      if (Object.keys(picked).length) localStorage.setItem(CHOICES_KEY + key, JSON.stringify(picked));
      else localStorage.removeItem(CHOICES_KEY + key);
      tabStorage?.setItem(TAB_CHOICES_KEY, JSON.stringify({ ...get().choices, [key]: picked }));
      supersedeDraftDelivery(key);
    } catch (e: any) {
      try { tabStorage?.setItem(TAB_CHOICES_KEY, JSON.stringify(get().choices)); } catch { /* Keep the error visible. */ }
      set({ choiceErrors: { ...get().choiceErrors, [key]: e?.message || t('couldNotSave') } });
      return false;
    }
    // Keep a reset's new object in memory too: a late ACK for the previous
    // default selection must not clear an A-to-B-to-A edit.
    set({ choices: { ...get().choices, [key]: picked },
      choiceErrors: { ...get().choiceErrors, [key]: undefined } });
    return true;
  },
  attached: initialAttached,
  setText: (key, next) => {
    const was = get().text[key] ?? '';
    const said = typeof next === 'function' ? next(was) : next;
    if (said === was) return;
    let error: string | undefined;
    try { supersedeDraftDelivery(key); } catch (e: any) { error = e?.message || t('couldNotSave'); }
    const text = { ...get().text };
    // An empty box is not a draft. Dropping it rather than storing '' is what
    // keeps the map the size of what is actually half-written.
    if (said) text[key] = said; else delete text[key];
    const keys = Object.keys(text);
    // Insertion order is age: the oldest go first when there are too many.
    for (const old of keys.slice(0, Math.max(0, keys.length - MAX_DRAFTS))) delete text[old];
    write(text, key);
    set({ text, choiceErrors: { ...get().choiceErrors, [key]: error } });
  },
  setAttached: (key, next) => {
    const was = get().attached[key] ?? NONE;
    const list = typeof next === 'function' ? next(was) : next;
    let error = get().choiceErrors[key];
    if (JSON.stringify(list.map(attachmentIdentity)) !== JSON.stringify(was.map(attachmentIdentity))) {
      try { supersedeDraftDelivery(key); error = undefined; } catch (e: any) { error = e?.message || t('couldNotSave'); }
    }
    const attached = { ...get().attached };
    if (list.length) attached[key] = list; else delete attached[key];
    writeAttached(attached, key);
    set({ attached, choiceErrors: { ...get().choiceErrors, [key]: error } });
  },
  acknowledge: (key, text, attached) => {
    // Only the version acknowledged by the computer has left the box.
    get().setText(key, (draft) => unsent(draft, text));
    get().setAttached(key, (current) => current.filter((a) => !attached.includes(a)));
  },
  clear: (key) => {
    get().setChoices(key, {});
    let error: string | undefined;
    try { supersedeDraftDelivery(key); } catch (e: any) { error = e?.message || t('couldNotSave'); }
    const text = { ...get().text };
    const attached = { ...get().attached };
    delete text[key];
    delete attached[key];
    write(text, key);
    writeAttached(attached, key);
    set({ text, attached, choiceErrors: { ...get().choiceErrors, [key]: error } });
  },
}));

/** Which chat a draft belongs to. The computer is part of it: two machines
 *  hand out chat ids independently. */
export const draftKey = (hostKey: string, chatId: string): string => `${hostKey}/${chatId}`;

/** …and which ticket an answer being typed to it belongs to, wherever it is
 *  typed: the Dashboard's window, the Work board's or the ticket's own. One
 *  ticket has one draft, and a window that is put away, pushed into a tab or
 *  opened on another ticket leaves it where it was. */
export const ticketDraft = (hostKey: string, ticket: number): string => `ticket/${hostKey}/${ticket}`;

export const draftText = (s: DraftState, key: string): string => s.text[key] ?? '';
export const draftAttached = (s: DraftState, key: string): any[] => s.attached[key] ?? NONE;

const NO_CHOICES: Record<string, any> = {};
export const draftChoices = (s: DraftState, key: string): Record<string, any> => s.choices[key] ?? NO_CHOICES;
