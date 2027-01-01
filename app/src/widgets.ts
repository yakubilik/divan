/** Which tool calls are cards, whether one can be drawn yet, and the small
 *  sums the cards do — the phone's and the panel's.
 *
 *  The daemon's `divan-widgets` server (`daemon/divan/widgets.py`) gives every chat
 *  tools that draw cards: the call's input is the card. This file decides,
 *  from the call alone, whether it is drawn as its card or as the ordinary
 *  tool row: a card drawn from half an input is worse than the row.
 *
 *  This file exists twice, byte for byte: `web/src/lib/widgets.ts` and
 *  `app/src/widgets.ts` (see `chat-list.ts` for why), held identical by
 *  `app/scripts/test-widgets.cjs`. Change one, copy it over the other.
 *  Everything here is pure. */

export const WIDGET_PREFIX = 'mcp__divan-widgets__';

export type WidgetName =
  | 'chart_display_v0' | 'quiz_display_v0' | 'recipe_display_v0' | 'message_compose_v1'
  | 'weather_display_v0' | 'link_preview_display_v0' | 'step_card_display_v0'
  | 'options_card_display_v0' | 'comparison_card_display_v0' | 'itinerary_display_v0'
  | 'places_list_display_v0' | 'image_display_v0' | 'translation_display_v0';

const str = (v: any): v is string => typeof v === 'string' && v.trim() !== '';
const num = (v: any): v is number => typeof v === 'number' && Number.isFinite(v);
const list = (v: any, each: (x: any) => boolean, min = 1): boolean =>
  Array.isArray(v) && v.length >= min && v.every((x) => x != null && each(x));
const opt = (v: any, ok: (x: any) => boolean) => v == null || ok(v);
// The optional fields, typed: a card reads them without asking again, and a
// string where a list belongs must not reach a `.map`.
const os = (v: any) => v == null || typeof v === 'string';
const on = (v: any) => v == null || num(v);
const ol = (v: any, each: (x: any) => boolean) => v == null || list(v, each, 0);
const obj = (v: any) => !!v && typeof v === 'object' && !Array.isArray(v);
const each = (v: any, keys: string[], check: (x: any) => boolean) => keys.every((k) => check(v[k]));

/** What each card needs before it is drawn: every field it reads, of the type
 *  it reads it as, and the lengths that must line up. */
const DRAWABLE: Record<WidgetName, (i: any) => boolean> = {
  chart_display_v0: (i) => ['line', 'bar', 'pie', 'donut'].includes(i.type) && each(i, ['title', 'unit'], os)
    && list(i.labels, str)
    && list(i.series, (s) => obj(s) && os(s.name) && list(s.values, num) && s.values.length === i.labels.length),
  quiz_display_v0: (i) => (i.questions != null || i.cards != null) && os(i.title)
    && opt(i.questions, (q) => list(q, (x) => obj(x) && str(x.question) && os(x.explanation) && list(x.options, str, 2)
      && Number.isInteger(x.answer) && x.answer >= 0 && x.answer < x.options.length))
    && opt(i.cards, (c) => list(c, (x) => obj(x) && str(x.front) && str(x.back))),
  recipe_display_v0: (i) => str(i.title) && each(i, ['description', 'time'], os) && on(i.servings)
    && ol(i.images, (x) => typeof x === 'string')
    && list(i.ingredients, (x) => obj(x) && str(x.name) && on(x.amount) && os(x.unit))
    && list(i.steps, (x) => obj(x) && str(x.text) && on(x.timer_seconds)),
  message_compose_v1: (i) => str(i.body) && each(i, ['kind', 'subject'], os)
    && ol(i.to, str) && ol(i.cc, str)
    && ol(i.variants, (v) => obj(v) && str(v.label) && str(v.body) && os(v.subject)),
  weather_display_v0: (i) => str(i.location) && os(i.units) && obj(i.current) && num(i.current.temp)
    && os(i.current.condition) && each(i.current, ['code', 'high', 'low', 'feels_like'], on)
    && ol(i.hourly, (h) => obj(h) && str(h.time) && num(h.temp) && on(h.code))
    && ol(i.daily, (d) => obj(d) && str(d.day) && each(d, ['high', 'low', 'code'], on)),
  link_preview_display_v0: (i) => list(i.links, (x) => obj(x) && str(x.url) && each(x, ['title', 'description', 'image', 'site'], os)),
  step_card_display_v0: (i) => os(i.title) && list(i.steps, (x) => obj(x) && str(x.title) && os(x.detail)),
  options_card_display_v0: (i) => os(i.question) && list(i.options, (x) => obj(x) && str(x.label) && os(x.description)),
  comparison_card_display_v0: (i) => os(i.title) && on(i.pick) && list(i.criteria, str)
    && list(i.items, (x) => obj(x) && str(x.name)
      && list(x.values, (v) => typeof v === 'string' || num(v), 0) && x.values.length === i.criteria.length, 2),
  itinerary_display_v0: (i) => os(i.title) && list(i.days, (d) => obj(d) && str(d.label)
    && list(d.items, (x) => obj(x) && str(x.title) && each(x, ['time', 'place', 'note'], os))),
  places_list_display_v0: (i) => os(i.title)
    && list(i.places, (x) => obj(x) && str(x.name) && on(x.rating) && each(x, ['address', 'note', 'url'], os)),
  image_display_v0: (i) => list(i.images, (x) => obj(x) && str(x.src) && os(x.caption)),
  translation_display_v0: (i) => str(i.source_text) && str(i.translated_text)
    && each(i, ['source_lang', 'target_lang', 'pronunciation', 'notes'], os),
};

/** The card a tool call is, or null when it is not one of the widgets. */
export function widgetName(tool: string | undefined | null): WidgetName | null {
  if (!tool || !tool.startsWith(WIDGET_PREFIX)) return null;
  const name = tool.slice(WIDGET_PREFIX.length);
  return Object.prototype.hasOwnProperty.call(DRAWABLE, name) ? (name as WidgetName) : null;
}

/** The card to draw for a call, or null to draw the tool row: not a widget,
 *  not `shown` yet (the server answers only after it has checked the input,
 *  and a refusal is an error), or an input a card cannot be drawn from. */
export function widgetOf(tool: string | undefined | null, input: any, shown: boolean): WidgetName | null {
  const name = widgetName(tool);
  if (!name || !shown || !obj(input)) return null;
  try { return DRAWABLE[name](input) ? name : null; } catch { return null; }
}

/** A link a card may open: http(s) only. Anything else the model wrote
 *  (`javascript:`, `file:`, a bare word) is shown as text and opens nothing. */
export function safeUrl(url: any): string | null {
  return typeof url === 'string' && /^https?:\/\/[^\s]+$/i.test(url.trim()) ? url.trim() : null;
}

/** How an options card was answered. `next` is what `optionAnswers` gave it:
 *  undefined while it is still open, null when it was closed without a pick
 *  (a later card was asked before the reply), or the reply's text. Returns
 *  whether the card can still be tapped and which option the reply was (-1:
 *  none of them). */
export function optionsAnswer(options: { label: string }[], next: string | null | undefined): { open: boolean; picked: number } {
  if (next === undefined) return { open: true, picked: -1 };
  if (next === null) return { open: false, picked: -1 };
  const said = next.trim();
  return { open: false, picked: options.findIndex((o) => o.label.trim() === said) };
}

/** Each options card's answer, read from the conversation in order: a reply
 *  answers the latest card before it; the cards before that one are closed
 *  with nothing picked (the reply was not to them); a card nothing has been
 *  said after is absent, and open. */
export function optionAnswers(rows: { kind: string; id?: string; tool?: string; text?: string }[]): Map<string, string | null> {
  const out = new Map<string, string | null>();
  let waiting: string[] = [];
  for (const r of rows) {
    if (r.kind === 'tool' && r.id && widgetName(r.tool) === 'options_card_display_v0') waiting.push(r.id);
    else if (r.kind === 'user' && waiting.length) {
      waiting.forEach((id, k) => out.set(id, k === waiting.length - 1 ? String(r.text ?? '') : null));
      waiting = [];
    }
  }
  return out;
}

/** The most points a chart draws, and slices a pie keeps before "Other". */
export const CHART_POINTS = 60;
export const PIE_SLICES = 8;

/** A chart cut to what a card can draw: a long series sampled down to
 *  CHART_POINTS evenly (the last point kept), a pie's smallest slices summed
 *  into one named `other`. */
export function chartData(i: { type: string; labels: string[]; series: { name?: string; values: number[] }[] },
                          other = 'Other'): { labels: string[]; series: { name?: string; values: number[] }[] } {
  const pie = i.type === 'pie' || i.type === 'donut';
  if (pie) {
    const s = i.series[0];
    if (i.labels.length <= PIE_SLICES) return { labels: i.labels, series: [s] };
    const order = i.labels.map((_, k) => k).sort((a, b) => s.values[b] - s.values[a]);
    const keep = order.slice(0, PIE_SLICES - 1).sort((a, b) => a - b);
    const rest = order.slice(PIE_SLICES - 1).reduce((a, k) => a + Math.max(0, s.values[k]), 0);
    return { labels: [...keep.map((k) => i.labels[k]), other],
             series: [{ ...s, values: [...keep.map((k) => s.values[k]), rest] }] };
  }
  const n = i.labels.length;
  if (n <= CHART_POINTS) return { labels: i.labels, series: i.series };
  const at = Array.from({ length: CHART_POINTS }, (_, k) => Math.round((k * (n - 1)) / (CHART_POINTS - 1)));
  return { labels: at.map((k) => i.labels[k]), series: i.series.slice(0, 8).map((s) => ({ ...s, values: at.map((k) => s.values[k]) })) };
}

/** A number as the person's language writes it (`locale`, from the app's or
 *  the panel's i18n): "0.38" in English, with a decimal comma where that is
 *  the custom. At most `digits` decimals, none added. */
export function numberText(v: number, locale?: string, digits = 2): string {
  try { return new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(v); }
  catch { return String(+v.toFixed(digits)); }
}

/** An amount for `servings`, from one written for `base`: 0.375 is "0.38",
 *  12.5 is "13", nothing written stays nothing. */
export function scaled(amount: number | undefined, base: number | undefined, servings: number, locale?: string): string {
  if (!num(amount)) return '';
  const v = base && base > 0 ? amount * servings / base : amount;
  return numberText(v, locale, v >= 10 ? 0 : 2);
}

/** A time or a day the model wrote: an ISO one (`2026-12-05T14:00`,
 *  `2026-12-05`) is written out in the person's language — an hour, a short
 *  weekday, or a date — and anything else is shown as it was written, in the
 *  words the model chose for this person. Read as the computer's local time:
 *  a forecast's hours are the place's own. */
export function whenText(s: string | undefined, locale: string | undefined, as: 'time' | 'day' | 'date'): string {
  if (!s) return '';
  // The whole string, or it is not a date: "2026-12-05 · Arrive in Rome" is
  // somebody's label and stays one.
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?)?$/.exec(s.trim());
  if (!m) return s;
  const [y, mo, day, h, mi] = [+m[1], +m[2], +m[3], m[4] ? +m[4] : 12, m[5] ? +m[5] : 0];
  const d = new Date(y, mo - 1, day, h, mi);
  // A date the calendar has not (February 30, hour 25) is not rolled over into one it has.
  if (d.getFullYear() !== y || d.getMonth() !== mo - 1 || d.getDate() !== day || h > 23 || mi > 59) return s;
  try {
    if (as === 'time' && m[4]) return d.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' });
    if (as === 'date') return d.toLocaleDateString(locale, { weekday: 'long', day: 'numeric', month: 'long' });
    return d.toLocaleDateString(locale, { weekday: 'short' });
  } catch { return s; }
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

/** Whether a picture's source is a remote http(s) address rather than a file on
 *  the computer. */
export function isRemoteImage(src: unknown): src is string {
  return safeUrl(src) !== null;
}

/** The full host a remote picture's address reaches (`example.org:8443`). */
export function remoteImageHost(src: string): string {
  const clean = safeUrl(src) ?? src;
  try { return new URL(clean).host || siteOf(clean); } catch { return siteOf(clean); }
}

/** An image's source: a path on the computer through `file` (the authenticated
 *  file route), a remote http(s) url only once `allowRemote` is true, and
 *  anything else not at all. */
export function imageSource(src: string, file: (path: string) => string | null, allowRemote = false): string | null {
  if (typeof src !== 'string') return null;
  if (src.startsWith('/') || src.startsWith('~/')) return file(src);
  if (allowRemote) return safeUrl(src);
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

/** 12000 → "12K", 0.5 → "0.5": a tick label that fits under a bar, short
 *  the way the person's language shortens (what "K" is differs: Turkish
 *  writes "B" for a thousand). */
export function shortNumber(v: number, locale?: string): string {
  if (Math.abs(v) < 1e4) return numberText(v, locale, 2);
  try {
    return new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: 1 }).format(v);
  } catch {
    const a = Math.abs(v);
    return a >= 1e9 ? `${+(v / 1e9).toFixed(1)}B` : a >= 1e6 ? `${+(v / 1e6).toFixed(1)}M` : `${+(v / 1e3).toFixed(1)}k`;
  }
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

/** A step's timer, as both cards keep it for every step of a recipe: how
 *  long is left while it stands still, and when it ends while it runs, both
 *  in milliseconds. Time is read from the clock, never counted in ticks: a tab
 *  in the background or a phone in a pocket gets no ticks, and the timer must
 *  still end when it ends. Only what is shown is rounded, so pausing and
 *  resuming loses nothing and gains nothing. */
export interface StepTimer { leftMs: number; endsAt: number | null }
export type TimerStatus = 'idle' | 'running' | 'paused' | 'done';

export const timerIdle = (total: number): StepTimer => ({ leftMs: total * 1000, endsAt: null });

/** Milliseconds left at `now` (ms). */
function remaining(s: StepTimer, now: number): number {
  return s.endsAt == null ? s.leftMs : Math.max(0, s.endsAt - now);
}

/** Seconds left at `now` (ms), as shown: a part of a second still counts. */
export function timerLeft(s: StepTimer, now: number): number {
  return Math.ceil(remaining(s, now) / 1000);
}

export function timerStatus(s: StepTimer, total: number, now: number): TimerStatus {
  if (remaining(s, now) === 0) return 'done';
  if (s.endsAt != null) return 'running';
  return s.leftMs < total * 1000 ? 'paused' : 'idle';
}

/** What a press does: start or resume, pause, or start again once done. */
export function timerPress(s: StepTimer, total: number, now: number): StepTimer {
  const status = timerStatus(s, total, now);
  if (status === 'running') return { leftMs: remaining(s, now), endsAt: null };
  const leftMs = status === 'done' ? total * 1000 : s.leftMs;
  return { leftMs, endsAt: now + leftMs };
}

/** A running timer whose end has passed, settled as done; anything else as it is. */
export function timerSettle(s: StepTimer, now: number): StepTimer {
  return s.endsAt != null && remaining(s, now) === 0 ? { leftMs: 0, endsAt: null } : s;
}
