/** Slash-command matching and message formatting for the masked secret box.
 *
 *  Typing `/secret` (or a localized alias from the language pack) in a chat
 *  composer opens a masked dialog whose value goes straight to `secret.put` on
 *  the daemon — never into drafts, outbox or chat history — and leaves only
 *  the keychain placeholder in the message.
 *
 *  Kept identical in `web/src/lib/secret-input.ts` and `app/src/secret-input.ts`.
 */

const BUILTIN = ['/secret', '/password'];

// Lowercase without combining dot above (Turkish dotted capital I folded under
// an English locale becomes `i\u0307`).
const fold = (s: string) => s.toLowerCase().replace(/\u0307/g, '');

/** Normalized list of slash commands, always lowercase and starting with `/`. */
export function secretCommands(aliases?: string): string[] {
  const out: string[] = [];
  const add = (raw: string) => {
    const s = fold(raw.trim());
    if (!s) return;
    const cmd = s.startsWith('/') ? s : `/${s}`;
    if (!out.includes(cmd)) out.push(cmd);
  };
  for (const part of (aliases || '').split(',')) add(part);
  for (const base of BUILTIN) add(base);
  return out;
}

/** Whether `text` is a prefix of one of `commands` (or one followed by a
 *  label), so the composer can offer a one-tap pill to open the masked box. */
export function matchSecretPrefix(text: string, commands: string[]): boolean {
  const s = text.replace(/^[ \t]+/, '');
  if (!s.startsWith('/') || s.includes('\n')) return false;
  const sp = s.search(/\s/);
  if (sp === -1) {
    const word = fold(s);
    return commands.some((c) => c.startsWith(word));
  }
  const word = fold(s.slice(0, sp));
  return commands.includes(word);
}

/** If `text` is one of `commands` (optionally followed by a label), return
 *  `{ label }`; otherwise null. */
export function parseSecretCommand(text: string, commands: string[]): { label: string } | null {
  const s = text.trim();
  if (!s.startsWith('/') || s.includes('\n')) return null;
  const m = s.match(/^(\/\S+)(?:\s+([\s\S]+))?$/);
  if (!m) return null;
  if (!commands.includes(fold(m[1]))) return null;
  return { label: (m[2] ?? '').trim() };
}

/** Extract any label typed after a command while the suggestion pill is shown. */
export function secretCommandLabel(text: string, commands: string[]): string {
  return parseSecretCommand(text, commands)?.label ?? '';
}

/** Compose the chat message that carries only the keychain placeholder. */
export function formatSecretMessage(placeholder: string, label?: string, draft?: string): string {
  const cleanLabel = (label ?? '').replace(/\s+/g, ' ').trim();
  const line = cleanLabel ? `${cleanLabel}: ${placeholder}` : placeholder;
  const prefix = (draft ?? '').trim();
  return prefix ? `${prefix}\n${line}` : line;
}
