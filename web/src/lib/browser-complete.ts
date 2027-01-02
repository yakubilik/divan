/** Codex's browser-completion control directive (`::browser-complete{title="…"}`).
 *
 *  Kept byte for byte identical in `app/src/browser-complete.ts` and
 *  `web/src/lib/browser-complete.ts` so both clients render the exact same text. */
import { t } from './i18n';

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
