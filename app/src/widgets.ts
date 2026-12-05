/** Which tool calls are cards, whether one can be drawn yet, and the small
 *  sums the cards do — the phone's and the panel's.
 *
 *  The daemon's `widgets` server (`daemon/divan/widgets.py`) gives every chat
 *  tools that draw cards: the call's input is the card. This file decides,
 *  from the call alone, whether it is drawn as its card or as the ordinary
 *  tool row: a card drawn from half an input is worse than the row.
 *
 *  This file exists twice, byte for byte: `web/src/lib/widgets.ts` and
 *  `app/src/widgets.ts` (see `chat-list.ts` for why), held identical by
 *  `app/scripts/test-widgets.cjs`. Change one, copy it over the other.
 *  Everything here is pure. */

export const WIDGET_PREFIX = 'mcp__widgets__';

export type WidgetName =
  | 'chart_display_v0' | 'quiz_display_v0' | 'recipe_display_v0' | 'message_compose_v1'
  | 'weather_display_v0' | 'link_preview_display_v0' | 'step_card_display_v0'
  | 'options_card_display_v0' | 'comparison_card_display_v0' | 'itinerary_display_v0'
  | 'places_list_display_v0' | 'image_display_v0' | 'translation_display_v0';

const str = (v: any): v is string => typeof v === 'string' && v.trim() !== '';
const num = (v: any): v is number => typeof v === 'number' && Number.isFinite(v);
const list = (v: any, each: (x: any) => boolean, min = 1): boolean =>
  Array.isArray(v) && v.length >= min && v.every((x) => !!x && each(x));
const opt = (v: any, ok: (x: any) => boolean) => v == null || ok(v);

/** What each card needs before it is drawn: the schema's required fields,
 *  and the lengths that must line up. */
const DRAWABLE: Record<WidgetName, (i: any) => boolean> = {
  chart_display_v0: (i) => ['line', 'bar', 'pie', 'donut'].includes(i.type) && list(i.labels, str)
    && list(i.series, (s) => list(s.values, num) && s.values.length === i.labels.length),
  quiz_display_v0: (i) => (i.questions != null || i.cards != null)
    && opt(i.questions, (q) => list(q, (x) => str(x.question) && list(x.options, str, 2)
      && Number.isInteger(x.answer) && x.answer >= 0 && x.answer < x.options.length))
    && opt(i.cards, (c) => list(c, (x) => str(x.front) && str(x.back))),
  recipe_display_v0: (i) => str(i.title) && list(i.ingredients, (x) => str(x.name))
    && list(i.steps, (x) => str(x.text)),
  message_compose_v1: (i) => str(i.body),
  weather_display_v0: (i) => str(i.location) && !!i.current && num(i.current.temp),
  link_preview_display_v0: (i) => list(i.links, (x) => str(x.url)),
  step_card_display_v0: (i) => list(i.steps, (x) => str(x.title)),
  options_card_display_v0: (i) => list(i.options, (x) => str(x.label)),
  comparison_card_display_v0: (i) => list(i.criteria, str)
    && list(i.items, (x) => str(x.name) && Array.isArray(x.values) && x.values.length === i.criteria.length, 2),
  itinerary_display_v0: (i) => list(i.days, (d) => str(d.label) && list(d.items, (x) => str(x.title))),
  places_list_display_v0: (i) => list(i.places, (x) => str(x.name)),
  image_display_v0: (i) => list(i.images, (x) => str(x.src)),
  translation_display_v0: (i) => str(i.source_text) && str(i.translated_text),
};

/** The card a tool call is, or null when it is not one of the widgets. */
export function widgetName(tool: string | undefined | null): WidgetName | null {
  if (!tool || !tool.startsWith(WIDGET_PREFIX)) return null;
  const name = tool.slice(WIDGET_PREFIX.length);
  return Object.prototype.hasOwnProperty.call(DRAWABLE, name) ? (name as WidgetName) : null;
}

/** The card to draw for a call, or null to draw the tool row: not a widget,
 *  an input a card cannot be drawn from, or a call the server refused. */
export function widgetOf(tool: string | undefined | null, input: any, failed?: boolean): WidgetName | null {
  const name = widgetName(tool);
  if (!name || failed || !input || typeof input !== 'object') return null;
  try { return DRAWABLE[name](input) ? name : null; } catch { return null; }
}

/** An amount for `servings`, from one written for `base`: 0.375 is "0.38",
 *  12.5 is "13", nothing written stays nothing. */
export function scaled(amount: number | undefined, base: number | undefined, servings: number): string {
  if (!num(amount)) return '';
  const v = base && base > 0 ? amount * servings / base : amount;
  const r = v >= 10 ? Math.round(v) : Math.round(v * 100) / 100;
  return String(r);
}

/** 90 → "1:30", 3700 → "1:01:40". */
export function clockOf(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const two = (n: number) => String(n).padStart(2, '0');
  return h ? `${h}:${two(m)}:${two(r)}` : `${m}:${two(r)}`;
}

/** What "Open in Mail" or "Open in Messages" opens: the draft, addressed. */
export function composeUrl(i: { kind?: string; to?: string[]; cc?: string[]; subject?: string; body: string }): string {
  const to = (i.to ?? []).join(',');
  const q = (pairs: [string, string | undefined][]) => pairs.filter(([, v]) => v)
    .map(([k, v]) => `${k}=${encodeURIComponent(v!)}`).join('&');
  // iOS reads the body of an sms: link after `&`, not `?`.
  if (i.kind === 'text') return `sms:${to}&${q([['body', i.body]])}`;
  const query = q([['cc', (i.cc ?? []).join(',')], ['subject', i.subject], ['body', i.body]]);
  return `mailto:${to}${query ? `?${query}` : ''}`;
}

/** The draft as one piece of text, for Copy. */
export function draftText(i: { subject?: string; body: string }): string {
  return i.subject ? `${i.subject}\n\n${i.body}` : i.body;
}

/** Where a place opens: its own link, or a maps search for its name and address. */
export function mapsUrl(p: { name: string; address?: string; url?: string }): string {
  if (p.url && /^https?:\/\//i.test(p.url)) return p.url;
  return `https://maps.apple.com/?q=${encodeURIComponent([p.name, p.address].filter(Boolean).join(', '))}`;
}

/** An image's source: an https url as it is, a path on the computer through
 *  `file` (the authenticated file route), anything else not at all. */
export function imageSource(src: string, file: (path: string) => string | null): string | null {
  if (/^https?:\/\//i.test(src)) return src;
  if (src.startsWith('/') || src.startsWith('~/')) return file(src);
  return null;
}

/** A link's host, for the line under its title: "en.wikipedia.org". */
export function siteOf(url: string): string {
  const m = /^[a-z]+:\/\/([^/?#]+)/i.exec(url);
  return m ? m[1].replace(/^www\./, '') : url;
}

/** One kind of sky for a WMO weather code (open-meteo's `weather_code`). */
export type Sky = 'clear' | 'partly' | 'cloudy' | 'fog' | 'drizzle' | 'rain' | 'snow' | 'storm';
export function skyOf(code: number | undefined): Sky | null {
  if (!num(code)) return null;
  if (code <= 1) return 'clear';
  if (code === 2) return 'partly';
  if (code === 3) return 'cloudy';
  if (code === 45 || code === 48) return 'fog';
  if (code >= 51 && code <= 57) return 'drizzle';
  if ((code >= 61 && code <= 67) || (code >= 80 && code <= 82)) return 'rain';
  if ((code >= 71 && code <= 77) || code === 85 || code === 86) return 'snow';
  if (code >= 95) return 'storm';
  return null;
}
/** Drawn as text, so it needs no icon set: the text presentation selector
 *  keeps iOS from turning it into a coloured emoji. */
export const SKY_GLYPH: Record<Sky, string> = {
  clear: '☀︎', partly: '⛅︎', cloudy: '☁︎', fog: '▒',
  drizzle: '☂︎', rain: '☔︎', snow: '❄︎', storm: '⚡︎',
};

/** Flashcards for a quiz: its own cards, then each question with its answer
 *  on the back. */
export function flashcards(i: { questions?: { question: string; options: string[]; answer: number; explanation?: string }[];
                                cards?: { front: string; back: string }[] }): { front: string; back: string }[] {
  return [
    ...(i.cards ?? []),
    ...(i.questions ?? []).map((q) => ({
      front: q.question, back: q.options[q.answer] + (q.explanation ? `\n\n${q.explanation}` : ''),
    })),
  ];
}

/** A chart's value axis: round ends that hold every value, and the lines
 *  between them. Zero is on it whenever the values allow. */
export function axisOf(values: number[], lines = 4): { min: number; max: number; ticks: number[] } {
  let lo = Math.min(0, ...values), hi = Math.max(0, ...values);
  if (lo === hi) hi = lo + 1;
  const raw = (hi - lo) / lines;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw) ?? 10 * mag;
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil(hi / step) * step;
  const ticks: number[] = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Math.round(v / step) * step);
  return { min: lo, max: hi, ticks };
}

/** 12000 → "12k", 0.5 → "0.5": a tick label that fits under a bar. */
export function shortNumber(v: number): string {
  const a = Math.abs(v);
  if (a >= 1e9) return `${+(v / 1e9).toFixed(1)}B`;
  if (a >= 1e6) return `${+(v / 1e6).toFixed(1)}M`;
  if (a >= 1e4) return `${+(v / 1e3).toFixed(1)}k`;
  return String(+v.toFixed(2));
}

/** A pie's slices as SVG paths around (cx, cy); `hole` > 0 is a donut. */
export function slices(values: number[], cx: number, cy: number, r: number, hole = 0): string[] {
  const total = values.reduce((a, v) => a + Math.max(0, v), 0) || 1;
  let a0 = -Math.PI / 2;
  const at = (a: number, rr: number) => `${(cx + rr * Math.cos(a)).toFixed(2)} ${(cy + rr * Math.sin(a)).toFixed(2)}`;
  return values.map((v) => {
    // A single full slice is two halves: an arc cannot end where it starts.
    const sweep = Math.min(Math.max(0, v) / total, 0.99999) * 2 * Math.PI;
    const a1 = a0 + sweep;
    const big = sweep > Math.PI ? 1 : 0;
    const d = hole > 0
      ? `M${at(a0, r)}A${r} ${r} 0 ${big} 1 ${at(a1, r)}L${at(a1, hole)}A${hole} ${hole} 0 ${big} 0 ${at(a0, hole)}Z`
      : `M${cx} ${cy}L${at(a0, r)}A${r} ${r} 0 ${big} 1 ${at(a1, r)}Z`;
    a0 = a1;
    return d;
  });
}
