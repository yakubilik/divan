import { createContext, useContext, type ReactNode } from 'react';
import { C, R } from '../lib/theme';
import { mono } from '../ui/kit';
import { blocks, isDiagram, type Align, type Block } from '../lib/blocks';
import { CodeBlock, Diagram } from './Diagram';
import { SHARE_SOURCE, ShareChip } from './ShareChip';
import { browserComplete } from '../lib/browser-complete';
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

export { browserComplete };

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
