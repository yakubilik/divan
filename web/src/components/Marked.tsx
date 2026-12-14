import { C } from '../lib/theme';
import { marked } from '../lib/money';

/** Text with its amounts of money (and any `**` run) picked out in amber. */
export function Marked({ text }: { text: string }) {
  return <>{marked(text).map((p, i) => p.hot ? (
    <mark key={i} style={{
      background: C.warnBg, color: C.warn, fontWeight: 600, borderRadius: 4, padding: '0 3px',
    }}>{p.text}</mark>
  ) : <span key={i}>{p.text}</span>)}</>;
}
