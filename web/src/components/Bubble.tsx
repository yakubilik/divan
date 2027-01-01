import { createContext, useContext, type ReactNode } from 'react';
import { C, R } from '../lib/theme';
import { mono } from '../ui/kit';
import { blocks, isDiagram, type Align, type Block } from '../lib/blocks';
import { CodeBlock, Diagram } from './Diagram';
import { SHARE_SOURCE, ShareChip } from './ShareChip';
import { t } from '../lib/i18n';

const UserBubbleContext = createContext(false);

/** The two halves of a conversation, so that both walls speak the same one.
 *
 *  A chat draws what a person said as a bubble on the right and what came back
 *  as plain words on the left, and a ticket is read the same way. Keeping the
 *  geometry in one place is the only way that stays true: two copies of a
 *  bubble drift apart the first time one of them is adjusted.
 */

/** What a person said, on the right. */
export function Bubble({ children }: { children: ReactNode }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
      <div style={{
        // HANDOVER §4.8: `--glass-2`, a hairline edge, the corner it speaks from.
        maxWidth: '80%', background: C.surface2, border: `1px solid ${C.border}`,
        borderRadius: '18px 18px 6px 18px',
        padding: '10px 14px', fontSize: 15, lineHeight: '22px', whiteSpace: 'pre-wrap',
        wordBreak: 'break-word',
      }}>
        <UserBubbleContext.Provider value={true}>{children}</UserBubbleContext.Provider>
      </div>
    </div>
  );
}

/** What the daemon leaves where a key was pasted (`daemon/divan/
 *  secrets.py`): the family, the keychain item, and how to read it back. The
 *  agent needs all of that; a person reading the chat needs only to see that a
 *  key was there and is safe, so it is drawn as one locked chip. */
export const SECRET = /\[secret ([a-z]+) (rac-secret-[a-z]+-[0-9a-f]{8})( — not saved)?[^\]]*\]/g;

const SECRET_NAME: Record<string, string> = {
  get openai() { return t('bubbleOpenaiKey'); }, get anthropic() { return t('bubbleAnthropicKey'); }, get github() { return t('bubbleGithubToken'); }, get aws() { return t('bubbleAwsKey'); },
  get google() { return t('bubbleGoogleKey'); }, get stripe() { return t('bubbleStripeKey'); }, get resend() { return t('bubbleResendKey'); }, get posthog() { return t('bubblePosthogKey'); },
  get sentry() { return t('bubbleSentryToken'); }, get slack() { return t('bubbleSlackToken'); }, get telegram() { return t('bubbleTelegramBotToken'); }, get jwt() { return t('bubbleToken'); },
  get pem() { return t('bubblePrivateKey'); }, get secret() { return t('bubbleSecret'); }, get password() { return t('bubblePassword'); }, get apppassword() { return t('bubbleAppPassword'); },
};

export function SecretChip({ kind, service, saved }: { kind: string; service: string; saved: boolean }) {
  return (
    <span
      title={saved ? t('bubbleInTheKeychainAs', { service }) : t('bubbleTheKeychainRefusedIt')}
      style={{
        ...mono, fontSize: 12, padding: '1px 7px', borderRadius: R.badge, whiteSpace: 'nowrap',
        background: C.surface, border: `1px solid ${C.border}`, color: saved ? C.text2 : C.danger,
      }}
    >🔒 {SECRET_NAME[kind] ?? kind}</span>
  );
}

/** Plain text with every placeholder in it drawn as its chip. */
export function withSecrets(text: string, keyBase = 's'): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(SECRET)) {
    if (m.index! > last) out.push(text.slice(last, m.index));
    out.push(<SecretChip key={`${keyBase}-${m.index}`} kind={m[1]} service={m[2]} saved={!m[3]} />);
    last = m.index! + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** A link, opened in a tab of its own so the panel stays where it was. */
function Link({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer"
      style={{ color: 'inherit', textDecoration: 'underline', textUnderlineOffset: 2 }}>
      {children}
    </a>
  );
}

/** The little of Markdown that actually shows up in these answers: fenced code,
 *  inline code, bold and links (pipe tables and diagrams are `Prose`'s, below).
 *  Headings are left as written — a renderer that half-understands them reads
 *  worse than the raw text does. */
// A pasted key's placeholder, code, bold, a Markdown link, and a bare URL.
const INLINE_SOURCE = /(\[secret [a-z]+ rac-secret-[a-z]+-[0-9a-f]{8}[^\]]*\])|`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s<>"'`]+)/.source;

function inline(text: string, keyBase: string) {
  const out: ReactNode[] = [];
  // Code, bold, a Markdown link, and a bare URL — the last two because an
  // answer that hands over a link and does not let it be pressed has handed
  // over half of it.
  // A key an agent shared comes first: its token looks like a Markdown link's text.
  const re = new RegExp(`${SHARE_SOURCE}|${INLINE_SOURCE}`, 'g');
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    // A sentence that ends on a URL keeps its full stop out of the link.
    let whole = m[0];
    let bare = m[8];
    if (bare) {
      const tail = bare.match(/[.,;:!?)\]]+$/);
      if (tail) { bare = bare.slice(0, -tail[0].length); whole = bare; }
    }
    if (m.index > last) out.push(text.slice(last, m.index));
    const key = `${keyBase}-${m.index}`;
    if (m[1] != null) {
      out.push(<ShareChip key={key} service={m[1]} label={m[2]} />);
    } else if (m[3] != null) {
      out.push(...withSecrets(m[3], key));
    } else if (m[4] != null) {
      out.push(
        <code key={key} style={{
          ...mono, fontSize: 13, background: C.surface, border: `1px solid ${C.border}`,
          borderRadius: R.badge, padding: '1px 5px', color: C.text2,
        }}>{m[4]}</code>,
      );
    } else if (m[5] != null) {
      // Bold comes before a link in the pattern, so what it holds is read again
      // for links and code: a bold link is still a link. It holds no asterisk,
      // so this ends.
      out.push(<strong key={key} style={{ fontWeight: 600 }}>{inline(m[5], key)}</strong>);
    } else if (m[6] != null) {
      out.push(<Link key={key} href={m[7]}>{m[6]}</Link>);
    } else {
      out.push(<Link key={key} href={bare!}>{bare}</Link>);
    }
    last = m.index + whole.length;
    re.lastIndex = last;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** A Markdown pipe table, as a table. Its cells take the same inline marks as
 *  the prose around it; a wide one scrolls sideways inside its own frame. */
function Table({ block, keyBase }: { block: Extract<Block, { kind: 'table' }>; keyBase: string }) {
  const cell = (align: Align, head: boolean) => ({
    padding: '7px 12px', textAlign: (align ?? 'left') as 'left' | 'center' | 'right',
    borderTop: head ? 'none' : `1px solid ${C.border}`, verticalAlign: 'top' as const,
    fontWeight: head ? 600 : 400, color: head ? C.text : C.text2,
  });
  return (
    <div data-table style={{
      margin: '8px 0', border: `1px solid ${C.border}`, borderRadius: R.card,
      overflowX: 'auto', background: C.surface, maxWidth: '100%',
    }}>
      <table style={{ borderCollapse: 'collapse', fontSize: 14, lineHeight: '20px', minWidth: '100%' }}>
        <thead style={{ background: C.surface2 }}>
          <tr>{block.head.map((h, i) => <th key={i} style={cell(block.align[i], true)}>{inline(h, `${keyBase}-h${i}`)}</th>)}</tr>
        </thead>
        <tbody>
          {block.rows.map((row, r) => (
            <tr key={r}>{row.map((c, i) => <td key={i} style={cell(block.align[i], false)}>{inline(c, `${keyBase}-${r}-${i}`)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const BROWSER_COMPLETE = '::browser-complete';

function browserTitle(attrs: string): string {
  const dq = attrs.match(/(?:^|[\s,{])title\s*=\s*"((?:\\.|[^"\\])*)"/);
  const sq = !dq ? attrs.match(/(?:^|[\s,{])title\s*=\s*'((?:\\.|[^'\\])*)'/) : null;
  const uq = !dq && !sq ? attrs.match(/(?:^|[\s,{])title\s*=\s*([^\s"',{}]+)/) : null;
  const raw = dq ? dq[1] : sq ? sq[1] : uq ? uq[1] : '';
  if (!raw) return '';
  return raw.replace(/\\(.)/g, (_m, c: string) => (c === 'n' || c === 'r' || c === 't' ? ' ' : c)).replace(/\s+/g, ' ').trim();
}

function hasTrailingDirectivePrefix(text: string): boolean {
  const max = Math.min(text.length, BROWSER_COMPLETE.length - 1);
  for (let len = max; len >= 1; len--) {
    if (BROWSER_COMPLETE.startsWith(text.slice(text.length - len))) return true;
  }
  return false;
}

/** Codex's browser-completion control directive (`::browser-complete{title="…"}`)
 *  arrives in `text.delta` chunks and persists in `message.assistant`. Turn it
 *  into its human title outside code spans and fences, hold incomplete trailing
 *  prefixes back while streaming, and never let a standalone directive leave an
 *  empty completed answer. */
export function browserComplete(text: string, streaming = false, fallback = true): string {
  if (!text) return text;
  if (!text.includes('::br') && (!streaming || !hasTrailingDirectivePrefix(text))) return text;
  const n = text.length;
  let out = '';
  let saw = false;
  let i = 0;

  const dropEmptySpan = (end: number): number => {
    const lastNl = out.lastIndexOf('\n');
    const onlyBefore = /^[ \t]*$/.test(out.slice(lastNl + 1));
    let p = end;
    while (p < n && (text[p] === ' ' || text[p] === '\t')) p++;
    const onlyAfter = p === n || text[p] === '\n' || (text[p] === '\r' && text[p + 1] === '\n');
    if (onlyBefore && onlyAfter) {
      out = out.slice(0, lastNl + 1);
      if (p === n) {
        out = out.replace(/(?:\r?\n[ \t]*)+$/, '');
        return n;
      }
      let next = text[p] === '\r' ? p + 2 : p + 1;
      if (out.length === 0 || /\r?\n[ \t]*\r?\n$/.test(out)) {
        while (next < n) {
          let q = next;
          while (q < n && (text[q] === ' ' || text[q] === '\t')) q++;
          if (q === n) { out = out.replace(/(?:\r?\n[ \t]*)+$/, ''); return n; }
          if (text[q] === '\n') { next = q + 1; continue; }
          if (text[q] === '\r' && text[q + 1] === '\n') { next = q + 2; continue; }
          break;
        }
      } else {
        let q = next;
        while (q < n && (text[q] === ' ' || text[q] === '\t')) q++;
        if (q === n) { out = out.replace(/(?:\r?\n[ \t]*)+$/, ''); return n; }
      }
      return next;
    }
    if (onlyBefore) return p;
    if (onlyAfter) { out = out.replace(/[ \t]+$/, ''); return p; }
    return /[ \t]$/.test(out) && p > end ? p : end;
  };

  while (i < n) {
    if (i === 0 || text[i - 1] === '\n') {
      const nl = text.indexOf('\n', i);
      const lineEnd = nl === -1 ? n : nl;
      const line = text.slice(i, lineEnd).replace(/\r$/, '');
      const fence = line.match(/^[ \t]*(`{3,}|~{3,})(.*)$/);
      if (fence && (fence[1][0] === '~' || !fence[2].includes('`'))) {
        const marker = fence[1];
        const closeRe = new RegExp(`^[ \\t]*${marker[0]}{${marker.length},}[ \\t]*$`);
        let j = nl === -1 ? n : nl + 1;
        while (j < n) {
          const nextNl = text.indexOf('\n', j);
          const endJ = nextNl === -1 ? n : nextNl;
          const candidate = text.slice(j, endJ).replace(/\r$/, '');
          j = nextNl === -1 ? n : nextNl + 1;
          if (closeRe.test(candidate)) break;
        }
        out += text.slice(i, j);
        i = j;
        continue;
      }
    }
    if (text[i] === '`') {
      let ticks = 1;
      while (i + ticks < n && text[i + ticks] === '`') ticks++;
      let closeEnd = -1;
      let k = i + ticks;
      while (k < n) {
        if (text[k] === '\n') {
          let p = k + 1;
          while (p < n && (text[p] === ' ' || text[p] === '\t')) p++;
          if (p < n && (text[p] === '\n' || (text[p] === '\r' && text[p + 1] === '\n'))) break;
        }
        if (text[k] === '`') {
          let run = 1;
          while (k + run < n && text[k + run] === '`') run++;
          if (run === ticks) { closeEnd = k + run; break; }
          k += run;
          continue;
        }
        k++;
      }
      if (closeEnd !== -1) { out += text.slice(i, closeEnd); i = closeEnd; continue; }
      if (streaming && text.indexOf('\n', i + ticks) === -1) { out += text.slice(i, n); break; }
      out += text.slice(i, i + ticks);
      i += ticks;
      continue;
    }
    if (text[i] === ':') {
      if (streaming && n - i < BROWSER_COMPLETE.length && BROWSER_COMPLETE.startsWith(text.slice(i))) {
        i = dropEmptySpan(n);
        break;
      }
      const full = text.startsWith(BROWSER_COMPLETE, i)
        && (i + BROWSER_COMPLETE.length === n || !/[A-Za-z0-9_-]/.test(text[i + BROWSER_COMPLETE.length]));
      let headEnd = full ? i + BROWSER_COMPLETE.length : -1;
      if (!full && text.startsWith('::br', i) && (i === 0 || !/[A-Za-z0-9_]/.test(text[i - 1]))) {
        let m = 4;
        while (i + m < n && m < BROWSER_COMPLETE.length && text[i + m] === BROWSER_COMPLETE[m]) m++;
        if (i + m === n || !/[A-Za-z0-9_-]/.test(text[i + m])) headEnd = i + m;
      }
      if (headEnd !== -1) {
        if (full && headEnd === n && streaming) {
          i = dropEmptySpan(n);
          break;
        }
        saw = true;
        let end = headEnd;
        let title = '';
        let pending = false;
        if (headEnd < n && text[headEnd] === '{') {
          let lineEnd = headEnd + 1;
          while (lineEnd < n && text[lineEnd] !== '\n' && text[lineEnd] !== '\r') lineEnd++;
          let quote: '"' | "'" | null = null;
          let close = -1;
          for (let k = headEnd + 1; k < lineEnd; k++) {
            const ch = text[k];
            if (quote) {
              if (ch === '\\' && k + 1 < lineEnd) { k++; continue; }
              if (ch === quote) quote = null;
            } else if (ch === '"' || ch === "'") {
              quote = ch;
            } else if (ch === '}') {
              close = k;
              break;
            } else if (ch === '{') {
              break;
            }
          }
          if (close !== -1) {
            title = browserTitle(text.slice(headEnd + 1, close));
            end = close + 1;
          } else if (streaming && lineEnd === n) {
            pending = true;
            end = n;
          } else {
            const nested = text.indexOf('{', headEnd + 1);
            const bound = nested !== -1 && nested < lineEnd ? nested : lineEnd;
            const rawClose = text.indexOf('}', headEnd + 1);
            if (rawClose !== -1 && rawClose < bound) {
              title = browserTitle(text.slice(headEnd + 1, rawClose));
              end = rawClose + 1;
            } else {
              const rest = text.slice(headEnd + 1, bound);
              const attrs = rest.match(/^\s*[A-Za-z_-]+\s*=\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s"',{}]+)(?:\s+[A-Za-z_-]+\s*=\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s"',{}]+))*/);
              if (attrs) {
                title = browserTitle(attrs[0]);
                const after = rest.slice(attrs[0].length);
                end = /^\s*[A-Za-z_-]+\s*=\s*(?:["'][^"']*)?$/.test(after) || /^\s+$/.test(after)
                  ? bound : headEnd + 1 + attrs[0].length;
              } else if (/^\s*(?:[A-Za-z_-]+(?:\s*=\s*(?:["'][^"']*)?)?)?$/.test(rest)) {
                end = bound;
              } else {
                end = headEnd + 1;
              }
            }
          }
        }
        if (title && !pending) {
          const prev = out.length > 0 ? out[out.length - 1] : '';
          if (prev && !/[\s([{"']/.test(prev)) out += ' ';
          out += title;
          const next = end < n ? text[end] : '';
          if (next && /[A-Za-z0-9([`"]/.test(next)) out += ' ';
          i = end;
        } else {
          i = dropEmptySpan(end);
        }
        continue;
      }
    }
    out += text[i];
    i++;
  }
  if (saw && !streaming && fallback && out.trim() === '') return t('trCompleted');
  return out;
}

/** The words of a message: fenced code as code (a closed ```mermaid fence as a
 *  diagram), a pipe table as a table, the rest as it was written. */
export function Prose({ text, streaming = false, fallback = true }: { text: string; streaming?: boolean; fallback?: boolean }) {
  const inUserBubble = useContext(UserBubbleContext);
  const shown = inUserBubble ? text : browserComplete(text, streaming, fallback);
  return (
    <>
      {blocks(shown).map((b, i) => {
        if (b.kind === 'table') return <Table key={i} block={b} keyBase={`t${i}`} />;
        if (b.kind === 'code') return isDiagram(b) ? <Diagram key={i} code={b.code} /> : <CodeBlock key={i} code={b.code} />;
        return <div key={i} style={{ whiteSpace: 'pre-wrap' }}>{inline(b.text, `p${i}`)}</div>;
      })}
    </>
  );
}
