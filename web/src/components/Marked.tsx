import { C } from '../lib/theme';
import { marked } from '../lib/money';

/** Text with its amounts of money (and, with `stars`, any `**` run) picked
 *  out in amber; `quiet` once the question is answered. */
export function Marked({ text, stars, quiet }: { text: string; stars?: boolean; quiet?: boolean }) {
  return <>{marked(text, stars).map((p, i) => p.hot ? (
    <mark key={i} style={quiet ? { background: 'none', color: 'inherit', fontWeight: 600 } : {
      background: C.warnBg, color: C.warn, fontWeight: 600, borderRadius: 4, padding: '0 3px',
      whiteSpace: 'nowrap',
    }}>{p.text}</mark>
  ) : <span key={i}>{p.text}</span>)}</>;
}
