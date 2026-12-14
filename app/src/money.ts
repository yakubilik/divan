/** A permission that spends money reads as one plain sentence, not a command
 *  (Yakup, 14 Dec 2026): a warning that money will be spent, what the agent
 *  wants to buy in its own words, and the amount marked. The command and the
 *  folder are left off. The panel's twin is `web/src/lib/money.ts`. */

const MONEY = 'spends money';

export const isMoney = (reason?: string | null): boolean => !!reason?.startsWith(MONEY);

/** What the agent said the command is for (its `description`), else what the
 *  guard saw: "a paid API call to api.elevenlabs.io". */
export function moneyWhy(input: any, reason?: string | null): string {
  const said = typeof input?.description === 'string' ? input.description.trim() : '';
  return said || (reason ?? '').slice(MONEY.length).replace(/^:\s*/, '');
}

const NUM = String.raw`\d+(?:[.,]\d+)*`;
// "$3", "~3 dolar", "2.50 USD", "€5", "100 TL".
const AMOUNT = new RegExp(
  String.raw`~?[$€£]\s?${NUM}|~?${NUM}\s?(?:[$€£]|(?:usd|eur|tl|dolar|dollars?|euros?|avro)(?!\p{L}))`, 'giu');

export interface Part { text: string; hot: boolean }

/** `text` cut into plain runs and marked ones: amounts of money, and anything
 *  a string table wrapped in `**`. */
export function marked(text: string): Part[] {
  const out: Part[] = [];
  text.split('**').forEach((run, i) => {
    if (i % 2) { if (run) out.push({ text: run, hot: true }); return; }
    let at = 0;
    for (const m of run.matchAll(AMOUNT)) {
      if (m.index! > at) out.push({ text: run.slice(at, m.index), hot: false });
      out.push({ text: m[0], hot: true });
      at = m.index! + m[0].length;
    }
    if (at < run.length) out.push({ text: run.slice(at), hot: false });
  });
  return out;
}
