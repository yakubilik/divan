import { Component, useEffect, useMemo, useRef, useState } from 'react';
import { C, chartPalette, useTheme } from '../lib/theme';
import { Icon, P } from '../ui/kit';
import { fileUrl } from '../lib/actions';
import { copyText } from '../lib/clipboard';
import { activeLang, locale, sendError, t } from '../lib/i18n';
import { useLang } from '../lib/use-lang';
import {
  axisOf, chartData, clockOf, numberText, whenText, composeUrl, draftText, flashcards, imageSource, isRemoteImage, mapsUrl, optionsAnswer,
  remoteImageHost, safeUrl, scaled, shortNumber, siteOf, skyOf, slices, SKY_GLYPH, timerIdle, timerLeft, timerPress, timerSettle, timerStatus,
  widgetOf, type StepTimer, type WidgetName,
} from '../lib/widgets';

/** A card that throws while it is drawn is the step it would otherwise have
 *  been (`fallback`): the panel's one boundary would stop the whole panel. */
export class CardBoundary extends Component<{ fallback: React.ReactNode; children: React.ReactNode }, { broken: boolean }> {
  state = { broken: false };
  static getDerivedStateFromError() { return { broken: true }; }
  render() { return this.state.broken ? this.props.fallback : this.props.children; }
}

/** A widget tool call, drawn as its card: the phone's cards
 *  (`app/src/components/widget.tsx`) at the panel's size, built from the
 *  panel's own parts (`.dv-btn`, `.dv-seg`) and the `.dv-wg-*` rules in
 *  `styles/divan-app.css`. `lib/widgets.ts` says which calls are cards.
 *  `onSend` sends a message as the person: an options card's click. */
export function Widget({ tool, input, shown, hostKey, answer, onSend }: {
  tool: string; input: any; shown: boolean; hostKey: string;
  /** An options card's answer: the person's next message, undefined while there is none. */
  answer?: string | null; onSend?: (text: string) => Promise<unknown>;
}) {
  // Drawn again when the person's language changes or its words arrive: the
  // rows a card sits in are memoised.
  useLang();
  const img = (src: string, allowRemote = false) => imageSource(src, (p) => fileUrl(hostKey, p), allowRemote);
  const name = widgetOf(tool, input, shown);
  switch (name) {
    case 'chart_display_v0': return <Chart input={input} />;
    case 'quiz_display_v0': return <Quiz input={input} />;
    case 'recipe_display_v0': return <Recipe input={input} img={img} />;
    case 'message_compose_v1': return <Compose input={input} />;
    case 'weather_display_v0': return <Weather input={input} />;
    case 'link_preview_display_v0': return <Links input={input} />;
    case 'step_card_display_v0': return <Steps input={input} />;
    case 'options_card_display_v0': return <Options input={input} answer={answer} onSend={onSend} />;
    case 'comparison_card_display_v0': return <Comparison input={input} />;
    case 'itinerary_display_v0': return <Itinerary input={input} />;
    case 'places_list_display_v0': return <Places input={input} />;
    case 'image_display_v0': return <Images input={input} img={img} />;
    case 'translation_display_v0': return <Translation input={input} />;
    default: return null;
  }
}

/** The card's frame. `data-widget` names it, for the tests and the pictures. */
function Card({ name, children, tight, flush, label }: {
  name: WidgetName; children: React.ReactNode; tight?: boolean; flush?: boolean; label?: string;
}) {
  return (
    <section data-widget={name} aria-label={label} lang={activeLang()}
      className={`dv-wg${tight ? ' dv-wg--tight' : ''}${flush ? ' dv-wg--flush' : ''}`}>
      {children}
    </section>
  );
}

function Head({ title, sub, meta, big }: { title?: string; sub?: string; meta?: React.ReactNode; big?: boolean }) {
  if (!title && !sub && !meta) return null;
  return (
    <div className="dv-wg-head">
      {title && <div className={`dv-wg-title${big ? ' dv-wg-title--big' : ''}`}>{title}</div>}
      {sub && <div className="dv-wg-sub">{sub}</div>}
      {meta && <div className="dv-wg-meta">{meta}</div>}
    </div>
  );
}

/** Copies, and says what happened: `Copied` once the text is on the
 *  clipboard, and that it could not be where the browser would not take it
 *  (`copyText` falls back to the older route on a plain-http panel). */
function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState<'copied' | 'failed' | null>(null);
  return (
    <button type="button" className="dv-btn" aria-live="polite"
      onClick={async () => {
        setDone((await copyText(text)) ? 'copied' : 'failed');
        setTimeout(() => setDone(null), 1400);
      }}>
      <Icon path={done === 'copied' ? P.check : P.copy} size={15} color="currentColor" />
      {done === 'copied' ? t('copied') : done === 'failed' ? t('shareChiCouldNotCopy') : t('copy')}
    </button>
  );
}

/** A picture kept on another site, as opposed to a file on the computer. */
const remote = isRemoteImage;

/** The full host a picture's address reaches, read by URL. */
const hostOf = remoteImageHost;

/** A card's pictures that are kept on other sites are fetched from there only
 *  once somebody asks: until then each is a tile naming its site, and one
 *  button under the card loads them. Pictures on the computer load at once. */
function usePictures(sources: unknown[]) {
  const hosts = [...new Set(sources.filter(remote).map(hostOf))];
  const key = hosts.join(' ');
  const [asked, setAsked] = useState('');
  return { shown: !hosts.length || asked === key, hosts, show: () => setAsked(key) };
}

/** Where a held picture stands, the size it would be drawn at. */
function Held({ src, width, height, radius, named = true }: {
  src: string; width: number; height: number; radius: number; named?: boolean;
}) {
  const site = hostOf(src);
  return (
    <span data-picture-held={site} role="img" aria-label={site} title={site} style={{
      width, height, borderRadius: radius, flex: 'none', boxSizing: 'border-box', padding: 6,
      display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 4,
      background: C.surface2, color: C.mute, fontSize: 11, textAlign: 'center', overflowWrap: 'anywhere',
    }}>
      <Icon path={P.image} size={16} color="currentColor" />
      {named && site}
    </span>
  );
}

function ShowPictures({ hosts, onShow }: { hosts: string[]; onShow: () => void }) {
  return (
    <button type="button" className="dv-btn" data-show-pictures="" onClick={onShow} style={{ alignSelf: 'flex-start' }}>
      <Icon path={P.image} size={15} color="currentColor" />{t('wgShowPictures', { host: hosts.join(', ') })}
    </button>
  );
}

/** Two or more views of one card: the panel's segmented control. */
function Seg<K extends string>({ value, options, onChange }: { value: K; options: { key: K; label: string }[]; onChange: (k: K) => void }) {
  return (
    <div className="dv-seg" role="group">
      {options.map((o) => (
        <button key={o.key} type="button" aria-pressed={o.key === value} onClick={() => onChange(o.key)}>{o.label}</button>
      ))}
    </div>
  );
}

function Progress({ at, of }: { at: number; of: number }) {
  return (
    <div className="dv-wg-progress" role="progressbar" aria-valuemin={0} aria-valuemax={of} aria-valuenow={at}>
      <span style={{ width: `${of ? (100 * at) / of : 0}%` }} />
    </div>
  );
}

// ── chart ───────────────────────────────────────────────────────────────────

function Chart({ input }: { input: any }) {
  const { scheme } = useTheme();
  const colors = chartPalette(scheme);
  const color = (i: number) => colors[i % colors.length];
  const pie = input.type === 'pie' || input.type === 'donut';
  // Capped: a thousand points would be a thousand shapes (`chartData`).
  const { series, labels } = chartData(input, t('wgOther'));
  const unit = input.unit ?? '';
  const W = 600, H = pie ? 220 : 240, L = 40, B = 26;
  const total = series[0].values.reduce((a, v) => a + Math.max(0, v), 0);
  const legend = pie
    ? labels.map((l, i) => ({ name: l, value: `${shortNumber(series[0].values[i], locale())}${unit}`,
                              share: `${total ? Math.round((100 * series[0].values[i]) / total) : 0}%`, color: color(i) }))
    : series.length > 1 || series[0].name
      ? series.map((s, i) => ({ name: s.name || `#${i + 1}`, value: '', share: '', color: color(i) })) : [];
  let plot: React.ReactNode;
  if (pie) {
    const r = H / 2 - 4;
    plot = slices(series[0].values, W / 2, H / 2, r, input.type === 'donut' ? r * 0.6 : 0)
      .map((d, i) => <path key={i} d={d} fill={color(i)} stroke={C.surface} strokeWidth={2}><title>{`${labels[i]}: ${numberText(series[0].values[i], locale())}${unit}`}</title></path>);
  } else {
    const axis = axisOf(series.flatMap((s) => s.values));
    const ph = H - B - 8, pw = W - L - 8;
    const y = (v: number) => 8 + ph - ((v - axis.min) / (axis.max - axis.min)) * ph;
    const band = pw / labels.length;
    const x = (i: number) => L + band * i + band / 2;
    const every = Math.ceil(labels.length / 8);
    const bw = Math.max(2, (band * 0.64) / series.length);
    plot = (
      <>
        {axis.ticks.map((tk) => (
          <g key={tk}>
            <line x1={L} x2={W - 8} y1={y(tk)} y2={y(tk)} stroke={C.hair} strokeDasharray={tk === 0 ? undefined : '2 4'} />
            <text x={L - 8} y={y(tk) + 4} fontSize={11.5} fill={C.mute} textAnchor="end">{shortNumber(tk, locale())}</text>
          </g>
        ))}
        {labels.map((l, i) => (i % every ? null : <text key={i} x={x(i)} y={H - 6} fontSize={11.5} fill={C.mute} textAnchor="middle">{l}</text>))}
        {input.type === 'bar'
          ? series.map((s, k) => s.values.map((v, i) => {
            const top = y(Math.max(0, v)), bot = y(Math.min(0, v));
            return <rect key={`${k}-${i}`} x={x(i) - (bw * series.length) / 2 + k * bw + 1} y={top} width={bw - 2} height={Math.max(1, bot - top)} rx={3} fill={color(k)}><title>{`${labels[i]}: ${numberText(v, locale())}${unit}`}</title></rect>;
          }))
          : series.map((s, k) => (
            <g key={k}>
              <polyline points={s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ')} fill="none" stroke={color(k)} strokeWidth={2.25} strokeLinejoin="round" strokeLinecap="round" />
              {labels.length <= 24 && s.values.map((v, i) => <circle key={i} cx={x(i)} cy={y(v)} r={3.5} fill={color(k)} stroke={C.surface} strokeWidth={1.5}><title>{`${labels[i]}: ${numberText(v, locale())}${unit}`}</title></circle>)}
            </g>
          ))}
      </>
    );
  }
  return (
    <Card name="chart_display_v0">
      <Head title={input.title} />
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'auto', display: 'block', fontVariantNumeric: 'tabular-nums' }}
        role="img" aria-label={input.title || t('wgChart')}>{plot}</svg>
      {legend.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px 18px' }}>
          {legend.map((l, i) => (
            <span key={i} className="dv-wg-num" style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 13, color: C.text2 }}>
              <span style={{ width: 9, height: 9, borderRadius: 3, background: l.color, flex: 'none' }} />
              <span style={{ color: C.text }}>{l.name}</span>
              {l.value && <span>{l.value}</span>}
              {l.share && <span style={{ color: C.mute }}>{l.share}</span>}
            </span>
          ))}
        </div>
      )}
    </Card>
  );
}

// ── quiz ────────────────────────────────────────────────────────────────────

function Quiz({ input }: { input: any }) {
  const questions: any[] = input.questions ?? [];
  const cards = useMemo(() => flashcards(input), [input]);
  const [mode, setMode] = useState<'quiz' | 'cards'>(questions.length ? 'quiz' : 'cards');
  // Held here, not in the views: looking at the flashcards and back keeps the
  // quiz where it was, and the other way round.
  const [at, setAt] = useState(0);
  const [chosen, setChosen] = useState<(number | null)[]>(() => questions.map(() => null));
  const [card, setCard] = useState(0);
  const [back, setBack] = useState(false);
  return (
    <Card name="quiz_display_v0">
      <Head title={input.title} />
      {questions.length > 0 && (
        <Seg value={mode} onChange={setMode} options={[{ key: 'quiz', label: t('wgQuiz') }, { key: 'cards', label: t('wgFlashcards') }]} />
      )}
      {mode === 'quiz'
        ? <QuizRun questions={questions} at={at} setAt={setAt} chosen={chosen} setChosen={setChosen} />
        : <Cards cards={cards} at={card} setAt={setCard} back={back} setBack={setBack} />}
    </Card>
  );
}

function QuizRun({ questions, at, setAt, chosen, setChosen }: {
  questions: any[]; at: number; setAt: (n: number) => void;
  chosen: (number | null)[]; setChosen: React.Dispatch<React.SetStateAction<(number | null)[]>>;
}) {
  const score = chosen.filter((x, i) => x === questions[i]?.answer).length;
  if (at >= questions.length) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8, padding: '12px 0 4px' }}>
        <div className="dv-wg-num" style={{ fontSize: 40, lineHeight: '44px', fontWeight: 300, letterSpacing: '-.02em' }}>
          {score}<span style={{ color: C.mute }}>/{questions.length}</span>
        </div>
        <div className="dv-wg-sub" role="status">{t('wgScore', { n: score, total: questions.length })}</div>
        <button type="button" className="dv-btn" style={{ marginTop: 6 }}
          onClick={() => { setChosen(questions.map(() => null)); setAt(0); }}>{t('wgAgain')}</button>
      </div>
    );
  }
  const q = questions[at], pick = chosen[at], answered = pick != null;
  return (
    <div className="dv-wg-section" style={{ gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <span className="dv-wg-meta">{t('wgQuestionOf', { n: at + 1, total: questions.length })}</span>
        <div style={{ flex: 1 }}><Progress at={at + (answered ? 1 : 0)} of={questions.length} /></div>
      </div>
      <div style={{ fontSize: 15.5, lineHeight: '23px', fontWeight: 500, margin: '2px 0 4px' }}>{q.question}</div>
      {q.options.map((o: string, i: number) => {
        const right = answered && i === q.answer, wrong = answered && i === pick && !right;
        return (
          <button key={i} type="button" className="dv-wg-choice" disabled={answered} data-option={i}
            data-right={right || undefined} data-wrong={wrong || undefined}
            data-quiet={answered && !right && !wrong ? true : undefined}
            onClick={() => setChosen((cur) => cur.map((x, k) => (k === at ? i : x)))}>
            <span className="dv-wg-choice-text">{o}</span>
            {right && <Icon path={P.check} size={16} color={C.ok} />}
            {wrong && <Icon path={P.x} size={16} color={C.danger} />}
          </button>
        );
      })}
      {answered && q.explanation && <div className="dv-wg-sub" role="status">{q.explanation}</div>}
      <div className="dv-wg-actions" style={{ justifyContent: 'flex-end', marginTop: 2 }}>
        <button type="button" className="dv-btn dv-btn--primary" disabled={!answered} onClick={() => setAt(at + 1)}>
          {at === questions.length - 1 ? t('wgSeeScore') : t('wgNext')}
        </button>
      </div>
    </div>
  );
}

function Cards({ cards, at, setAt, back, setBack }: {
  cards: { front: string; back: string }[]; at: number; setAt: (n: number) => void; back: boolean; setBack: (b: boolean) => void;
}) {
  const go = (to: number) => { setAt(to); setBack(false); };
  const c = cards[at];
  return (
    <div className="dv-wg-section" style={{ gap: 12 }}>
      <button type="button" aria-pressed={back} onClick={() => setBack(!back)} style={{
        appearance: 'none', font: 'inherit', color: 'inherit', minHeight: 160, padding: '24px 28px', borderRadius: 16, border: 0,
        background: back ? C.surface2 : 'transparent', boxShadow: `inset 0 0 0 1px ${C.borderStrong}`, cursor: 'pointer',
        display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 10, textAlign: 'center',
      }}>
        <span style={{ fontSize: back ? 14.5 : 17, lineHeight: back ? '22px' : '25px', fontWeight: back ? 400 : 500, whiteSpace: 'pre-wrap' }}>
          {back ? c.back : c.front}
        </span>
        {!back && <span className="dv-wg-meta">{t('wgTapToFlip')}</span>}
      </button>
      <div className="dv-wg-actions dv-wg-actions--split">
        <button type="button" className="dv-btn" disabled={at === 0} onClick={() => go(at - 1)}>{t('wgBack')}</button>
        <span className="dv-wg-meta">{t('wgCardOf', { n: at + 1, total: cards.length })}</span>
        <button type="button" className="dv-btn dv-btn--primary" disabled={at === cards.length - 1} onClick={() => go(at + 1)}>{t('wgNext')}</button>
      </div>
    </div>
  );
}

// ── recipe ──────────────────────────────────────────────────────────────────

/** How full a timer's ring is: the part still to run. */
function Ring({ part, size = 14 }: { part: number; size?: number }) {
  const r = size / 2 - 1.5, len = 2 * Math.PI * r;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={C.hair} strokeWidth={2} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round"
        strokeDasharray={`${Math.max(0, part) * len} ${len}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
    </svg>
  );
}

/** Every step's timer of one recipe, kept by the recipe so the list and
 *  cooking mode show the same ones. The clock is read on every tick and again
 *  when the tab is shown: a hidden tab is barely ticked, and its timers must
 *  still end when they end. A timer whose end has passed is settled as done
 *  and announced once (`said`). */
function useStepTimers(steps: { timer_seconds?: number }[]) {
  const [timers, setTimers] = useState<Record<number, StepTimer>>({});
  const [now, setNow] = useState(() => Date.now());
  const [said, setSaid] = useState('');
  const running = Object.values(timers).some((s) => s.endsAt != null);
  useEffect(() => {
    if (!running) return;
    const tick = () => setNow(Date.now());
    const id = setInterval(tick, 250);
    document.addEventListener('visibilitychange', tick);
    return () => { clearInterval(id); document.removeEventListener('visibilitychange', tick); };
  }, [running]);
  useEffect(() => {
    const ended = Object.entries(timers).filter(([, s]) => s.endsAt != null && timerLeft(s, now) === 0);
    if (!ended.length) return;
    setTimers((cur) => Object.fromEntries(Object.entries(cur).map(([k, s]) => [k, timerSettle(s, now)])));
    // Which step's timer, and said afresh: a live region announces a change,
    // so the same words twice would be heard once.
    const text = t('wgTimerFinishedStep', { n: ended.map(([k]) => Number(k) + 1).join(', ') });
    setSaid('');
    setTimeout(() => setSaid(text), 50);
  }, [timers, now]);
  const of = (i: number) => timers[i] ?? timerIdle(steps[i].timer_seconds ?? 0);
  const press = (i: number) => {
    const at = Date.now();
    setNow(at); setSaid('');
    setTimers((cur) => ({ ...cur, [i]: timerPress(cur[i] ?? timerIdle(steps[i].timer_seconds ?? 0), steps[i].timer_seconds ?? 0, at) }));
  };
  const reset = (i: number) => { setSaid(''); setTimers((cur) => ({ ...cur, [i]: timerIdle(steps[i].timer_seconds ?? 0) })); };
  return { of, now, said, press, reset };
}

/** A step's timer, a control of the card's own type. Idle it says how long;
 *  running it counts down with a ring of what is left; paused it can go on or
 *  be reset; done it says so in the one accent and starts again on a click.
 *  Its name says what a click will do. Its state is the recipe's
 *  (`useStepTimers`). */
export function Timer({ total, state, now, onPress, onReset, big }: {
  total: number; state: StepTimer; now: number; onPress: () => void; onReset: () => void; big?: boolean;
}) {
  const status = timerStatus(state, total, now);
  const left = timerLeft(state, now);
  const time = clockOf(left);
  const name = status === 'idle' ? t('wgTimerStart', { t: clockOf(total) })
    : status === 'running' ? t('wgTimerPause', { t: time })
      : status === 'paused' ? t('wgTimerResume', { t: time }) : t('wgTimerAgain');
  const glyph = big ? 16 : 14;
  return (
    <span className="dv-wg-timer-box">
      {/* Reset to the left: the pill keeps its place at the end of the line. */}
      {(status === 'paused' || status === 'done') && (
        <button type="button" className="dv-wg-reset" aria-label={t('wgTimerReset')} title={t('wgTimerReset')} onClick={onReset}>
          <span className="dv-wg-face"><Icon path={P.undo} size={14} color="currentColor" /></span>
        </button>
      )}
      <button type="button" className={`dv-wg-timer${big ? ' dv-wg-timer--big' : ''}`} data-state={status}
        aria-label={name} title={name} onClick={onPress}>
        <span className="dv-wg-face">
          {status === 'running' ? <Ring part={left / total} size={glyph} />
            : <Icon path={status === 'done' ? P.check : P.play} size={glyph - 2} color="currentColor" />}
          <span aria-hidden="true">{status === 'done' ? t('wgTimerDone') : time}</span>
        </span>
      </button>
    </span>
  );
}

function Recipe({ input, img }: { input: any; img: (s: string, allowRemote?: boolean) => string | null }) {
  const base = Number.isInteger(input.servings) && input.servings > 0 ? input.servings : undefined;
  const [servings, setServings] = useState(base ?? 1);
  const [cooking, setCooking] = useState<number | null>(null);
  const sources: string[] = (input.images ?? []).filter((s: any) => typeof s === 'string');
  const pictures = usePictures(sources);
  const images = sources.map((s) => ({ raw: s, src: img(s, pictures.shown), far: remote(s) }))
    .filter((x) => x.far || !!x.src);
  const steps: { text: string; timer_seconds?: number }[] = input.steps;
  const timers = useStepTimers(steps);
  const timer = (i: number, big?: boolean) => (steps[i].timer_seconds ?? 0) > 0 && (
    <Timer total={steps[i].timer_seconds!} state={timers.of(i)} now={timers.now} big={big}
      onPress={() => timers.press(i)} onReset={() => timers.reset(i)} />
  );
  // Focus follows the view: into cooking mode, onto the step's heading; back
  // out, onto the button that went in. Not on the first draw.
  const heading = useRef<HTMLDivElement>(null);
  const start = useRef<HTMLButtonElement>(null);
  const moved = useRef(false);
  const inCooking = cooking != null;
  useEffect(() => {
    if (!moved.current) { moved.current = true; return; }
    (inCooking ? heading.current : start.current)?.focus();
  }, [inCooking]);
  const announce = <span className="dv-wg-sr" role="status" aria-live="polite">{timers.said}</span>;
  if (cooking != null) {
    const s = steps[cooking];
    const last = cooking === steps.length - 1;
    return (
      <Card name="recipe_display_v0" label={input.title}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <div className="dv-wg-head" style={{ flex: 1 }}>
            <div className="dv-wg-meta">{input.title}</div>
            <div className="dv-wg-title" ref={heading} tabIndex={-1} style={{ outline: 'none' }}>
              {t('wgStepOf', { n: cooking + 1, total: steps.length })}
            </div>
          </div>
          <button type="button" className="dv-wg-reset" aria-label={t('wgExitCooking')} title={t('wgExitCooking')}
            onClick={() => setCooking(null)}><span className="dv-wg-face"><Icon path={P.x} size={15} color="currentColor" /></span></button>
        </div>
        <Progress at={cooking + 1} of={steps.length} />
        <div aria-live="polite" style={{ fontSize: 19, lineHeight: '28px', letterSpacing: '-.005em', minHeight: 84 }}>{s.text}</div>
        {(s.timer_seconds ?? 0) > 0 && <div>{timer(cooking, true)}</div>}
        <div className="dv-wg-actions dv-wg-actions--split">
          <button type="button" className="dv-btn" disabled={cooking === 0} onClick={() => setCooking(cooking - 1)}>{t('wgBack')}</button>
          <button type="button" className="dv-btn dv-btn--primary"
            onClick={() => setCooking(last ? null : cooking + 1)}>{last ? t('wgDone') : t('wgNext')}</button>
        </div>
        {announce}
      </Card>
    );
  }
  return (
    <Card name="recipe_display_v0" label={input.title}>
      {images.length > 0 && (
        <div style={{ display: 'flex', gap: 8, overflowX: 'auto', margin: '-2px -4px 0' }}>
          {images.map(({ raw, src, far }) => (far && !pictures.shown
            ? <Held key={raw} src={raw} width={224} height={168} radius={12} />
            : src ? <img key={src} src={src} alt="" style={{ height: 168, borderRadius: 12, objectFit: 'cover', flex: 'none' }} /> : null))}
        </div>
      )}
      {images.length > 0 && !pictures.shown && <ShowPictures hosts={pictures.hosts} onShow={pictures.show} />}
      <Head big title={input.title} sub={input.description}
        meta={input.time ? <><Icon path={P.clock} size={13} color="currentColor" />{input.time}</> : undefined} />
      {base != null && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '10px 0', boxShadow: `inset 0 1px 0 ${C.hair}, inset 0 -1px 0 ${C.hair}` }}>
          <span style={{ flex: 1, fontWeight: 500 }}>{t('wgServings')}</span>
          <span className="dv-wg-stepper">
            <button type="button" aria-label={t('wgFewer')} disabled={servings <= 1} onClick={() => setServings(servings - 1)}><span className="dv-wg-face">−</span></button>
            <output aria-live="polite">{servings}</output>
            <button type="button" aria-label={t('wgMore')} onClick={() => setServings(servings + 1)}><span className="dv-wg-face">+</span></button>
          </span>
        </div>
      )}
      <div className="dv-wg-section" style={{ gap: 2 }}>
        <div className="dv-wg-label">{t('wgIngredients')}</div>
        <table className="dv-wg-table">
          <tbody>
            {input.ingredients.map((x: any, i: number) => (
              <tr key={i}>
                <td className="dv-wg-amount">{[scaled(x.amount, base, servings, locale()), x.unit].filter(Boolean).join(' ')}</td>
                <td>{x.name}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="dv-wg-section" style={{ gap: 12 }}>
        <div className="dv-wg-label">{t('wgSteps')}</div>
        <ol className="dv-wg-steps">
          {steps.map((s, i) => (
            <li key={i} className="dv-wg-step">
              <span className="dv-wg-step-n" aria-hidden="true">{i + 1}</span>
              <span className="dv-wg-step-body">{s.text}</span>
              <span className="dv-wg-step-side">{timer(i)}</span>
            </li>
          ))}
        </ol>
      </div>
      <button type="button" ref={start} className="dv-btn dv-btn--primary dv-wg-wide" onClick={() => setCooking(0)}>{t('wgStartCooking')}</button>
      {announce}
    </Card>
  );
}

// ── a draft ─────────────────────────────────────────────────────────────────

function Compose({ input }: { input: any }) {
  const drafts = [{ label: t('wgDraft'), subject: input.subject, body: input.body },
                  ...(input.variants ?? []).filter((v: any) => v?.label && v?.body)];
  const [at, setAt] = useState(0);
  const pick = drafts[at] ?? drafts[0];
  const d = { ...input, subject: pick.subject ?? input.subject, body: pick.body };
  const text = input.kind === 'text';
  const fields = ([[t('wgTo'), (input.to ?? []).join(', ')], [t('wgCc'), (input.cc ?? []).join(', ')],
                   [t('wgSubject'), text ? '' : d.subject]] as [string, string][]).filter(([, v]) => v);
  return (
    <Card name="message_compose_v1">
      {drafts.length > 1 && (
        <Seg value={String(at)} onChange={(k) => setAt(Number(k))} options={drafts.map((x, i) => ({ key: String(i), label: x.label }))} />
      )}
      {fields.length > 0 && (
        <table className="dv-wg-table" style={{ fontSize: 13.5 }}>
          <tbody>{fields.map(([k, v]) => <tr key={k}><td className="dv-wg-key">{k}</td><td style={{ fontWeight: k === t('wgSubject') ? 500 : 400 }}>{v}</td></tr>)}</tbody>
        </table>
      )}
      <div style={{ whiteSpace: 'pre-wrap', fontSize: 14.5, lineHeight: '23px' }}>{d.body}</div>
      <div className="dv-wg-actions">
        <CopyButton text={draftText(text ? { body: d.body } : d)} />
        <a href={composeUrl(d)} className="dv-btn dv-btn--primary" style={{ textDecoration: 'none' }}>
          <Icon path={P.external} size={15} color="currentColor" />{text ? t('wgOpenMessages') : t('wgOpenMail')}
        </a>
      </div>
    </Card>
  );
}

// ── weather ─────────────────────────────────────────────────────────────────

const sky = (code?: number) => { const s = skyOf(code); return s ? SKY_GLYPH[s] : ''; };

function Weather({ input }: { input: any }) {
  const u = input.units === 'F' ? '°F' : '°';
  const deg = (v?: number) => (typeof v === 'number' ? `${Math.round(v)}${u}` : '');
  const now = input.current;
  return (
    <Card name="weather_display_v0">
      <div style={{ display: 'flex', alignItems: 'flex-end', gap: 16 }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="dv-wg-sub">{input.location}</div>
          <div className="dv-wg-num" style={{ fontSize: 52, lineHeight: '56px', fontWeight: 300, letterSpacing: '-.03em' }}>{deg(now.temp)}</div>
        </div>
        <div style={{ textAlign: 'right', paddingBottom: 4 }}>
          <div style={{ fontSize: 15, fontWeight: 500 }}>{[sky(now.code), now.condition].filter(Boolean).join(' ')}</div>
          {(now.high != null || now.low != null) && <div className="dv-wg-meta" style={{ display: 'flex', justifyContent: 'flex-end' }}>{t('wgHighLow', { h: deg(now.high), l: deg(now.low) })}</div>}
          {now.feels_like != null && <div className="dv-wg-meta" style={{ display: 'flex', justifyContent: 'flex-end' }}>{t('wgFeels', { t: deg(now.feels_like) })}</div>}
        </div>
      </div>
      {!!input.hourly?.length && (
        <div style={{ display: 'flex', overflowX: 'auto', padding: '12px 0 4px', boxShadow: `inset 0 1px 0 ${C.hair}` }}>
          {input.hourly.map((h: any, i: number) => (
            <div key={i} className="dv-wg-num" style={{ flex: '1 0 52px', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6 }}>
              <span className="dv-wg-meta">{whenText(h.time, locale(), 'time')}</span>
              <span style={{ fontSize: 17, lineHeight: '20px' }}>{sky(h.code) || ' '}</span>
              <span style={{ fontWeight: 600 }}>{deg(h.temp)}</span>
            </div>
          ))}
        </div>
      )}
      {!!input.daily?.length && (
        <div style={{ boxShadow: `inset 0 1px 0 ${C.hair}` }}>
          {input.daily.map((d: any, i: number) => (
            <div key={i} className="dv-wg-num" style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 32px 52px 52px', alignItems: 'center',
              padding: '9px 0', boxShadow: i ? `inset 0 1px 0 ${C.hair}` : undefined }}>
              <span>{whenText(d.day, locale(), 'day')}</span>
              <span style={{ textAlign: 'center', fontSize: 16 }}>{sky(d.code)}</span>
              <span style={{ textAlign: 'right', color: C.mute }}>{deg(d.low)}</span>
              <span style={{ textAlign: 'right', fontWeight: 600 }}>{deg(d.high)}</span>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

// ── links ───────────────────────────────────────────────────────────────────

function Links({ input }: { input: any }) {
  const pictures = usePictures(input.links.map((l: any) => safeUrl(l.image)));
  return (
    <Card name="link_preview_display_v0" flush>
      {input.links.map((l: any, i: number) => {
        // Only http(s) becomes a link: a `javascript:` one would run in the panel's own origin.
        const url = safeUrl(l.url), image = safeUrl(l.image);
        const imageSrc = image ? imageSource(image, () => null, pictures.shown) : null;
        const body = (
          <>
            {image && (imageSrc
              ? <img src={imageSrc} alt="" style={{ width: 52, height: 52, borderRadius: 10, objectFit: 'cover', flex: 'none' }} />
              : <Held src={image} width={52} height={52} radius={10} named={false} />)}
            <span style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
              <span style={{ fontWeight: 600 }}>{l.title || l.url}</span>
              {l.description && <span className="dv-wg-sub" style={{ display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{l.description}</span>}
              <span className="dv-wg-meta">{l.site || siteOf(l.url)}</span>
            </span>
            {url && <span className="dv-wg-mark"><Icon path={P.external} size={15} color="currentColor" /></span>}
          </>
        );
        return url
          ? <a key={i} className="dv-wg-row" href={url} target="_blank" rel="noopener noreferrer" style={i ? undefined : { boxShadow: 'none' }}>{body}</a>
          : <div key={i} className="dv-wg-row" style={i ? undefined : { boxShadow: 'none' }}>{body}</div>;
      })}
      {!pictures.shown && (
        <div style={{ padding: '10px 14px' }}><ShowPictures hosts={pictures.hosts} onShow={pictures.show} /></div>
      )}
    </Card>
  );
}

// ── steps ───────────────────────────────────────────────────────────────────

/** How many steps a step card shows before "View all". */
const FOLDED_STEPS = 3;

function Steps({ input }: { input: any }) {
  const [all, setAll] = useState(false);
  const steps: any[] = input.steps;
  return (
    <Card name="step_card_display_v0">
      <Head title={input.title} />
      <ol className="dv-wg-steps">
        {(all ? steps : steps.slice(0, FOLDED_STEPS)).map((s, i) => (
          <li key={i} className="dv-wg-step">
            <span className="dv-wg-step-n dv-wg-step-n--badge" aria-hidden="true">{i + 1}</span>
            <span className="dv-wg-step-body">
              <span style={{ fontWeight: 500 }}>{s.title}</span>
              {s.detail && <span className="dv-wg-sub">{s.detail}</span>}
            </span>
          </li>
        ))}
      </ol>
      {steps.length > FOLDED_STEPS && (
        <button type="button" className="dv-btn dv-wg-wide" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? t('wgShowLess') : t('wgViewAll', { n: steps.length })}
        </button>
      )}
    </Card>
  );
}

// ── options ─────────────────────────────────────────────────────────────────

/** Choices to click. What was chosen is read from the conversation (`answer`),
 *  so a card opened again later is not open again; a click is held only until
 *  the send is accepted, and a send that fails says why and opens the card. */
function Options({ input, answer, onSend }: { input: any; answer?: string | null; onSend?: (text: string) => Promise<unknown> }) {
  const [sending, setSending] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const said = optionsAnswer(input.options, answer);
  const picked = said.open ? sending : said.picked < 0 ? null : said.picked;
  const closed = !said.open || sending != null || !onSend;
  const pick = async (i: number) => {
    if (closed || !onSend) return;
    setSending(i); setError(null);
    try { await onSend(input.options[i].label); }
    catch (e) { setSending(null); setError(sendError(e)); }
  };
  return (
    <Card name="options_card_display_v0" tight>
      {input.question && <div className="dv-wg-title" style={{ fontSize: 15.5, marginBottom: 4 }}>{input.question}</div>}
      {input.options.map((o: any, i: number) => (
        <button key={i} type="button" className="dv-wg-choice" disabled={closed} data-option={i}
          data-picked={picked === i || undefined}
          // the ones not taken go quiet in colour: the panel fades nothing
          data-quiet={closed && picked !== i ? true : undefined}
          onClick={() => void pick(i)}>
          <span className="dv-wg-choice-text">
            <b>{o.label}</b>
            {o.description && <span className="dv-wg-sub">{o.description}</span>}
          </span>
          <span className="dv-wg-mark" style={picked === i ? { color: C.text } : undefined}>
            <Icon path={picked === i ? P.check : P.chevronRight} size={16} color="currentColor" />
          </span>
        </button>
      ))}
      {error && <div role="alert" style={{ fontSize: 12.5, color: C.danger }}>{error}</div>}
    </Card>
  );
}

// ── comparison ──────────────────────────────────────────────────────────────

function Comparison({ input }: { input: any }) {
  const on = (i: number): React.CSSProperties => (input.pick === i ? { background: C.surface2 } : {});
  const cell: React.CSSProperties = { padding: '10px 14px' };
  return (
    <Card name="comparison_card_display_v0">
      <Head title={input.title} />
      <div style={{ overflowX: 'auto', margin: '0 -6px' }}>
        <table className="dv-wg-table" style={{ fontSize: 13.5 }}>
          <thead>
            <tr>
              <th style={cell} />
              {input.items.map((it: any, i: number) => (
                <th key={i} style={{ ...cell, ...on(i), fontWeight: 600, borderRadius: '10px 10px 0 0' }}>
                  {input.pick === i && <div className="dv-wg-label" style={{ color: C.text2, marginBottom: 2 }}>{t('wgPick')}</div>}
                  {it.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {input.criteria.map((cr: string, r: number) => (
              <tr key={r}>
                <td className="dv-wg-key" style={{ ...cell, whiteSpace: 'nowrap' }}>{cr}</td>
                {input.items.map((it: any, i: number) => <td key={i} style={{ ...cell, ...on(i) }}>{String(it.values[r] ?? '')}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

// ── itinerary ───────────────────────────────────────────────────────────────

function Itinerary({ input }: { input: any }) {
  return (
    <Card name="itinerary_display_v0">
      <Head title={input.title} />
      {input.days.map((d: any, i: number) => (
        <div key={i} className="dv-wg-section" style={{ gap: 10 }}>
          <div className="dv-wg-label">{whenText(d.label, locale(), 'date')}</div>
          <ol className="dv-wg-steps" style={{ gap: 0 }}>
            {d.items.map((x: any, j: number) => (
              <li key={j} style={{ display: 'grid', gridTemplateColumns: '52px 12px minmax(0,1fr)', columnGap: 10 }}>
                <span className="dv-wg-meta" style={{ display: 'block', lineHeight: '21px', textAlign: 'right' }}>{whenText(x.time, locale(), 'time')}</span>
                <span aria-hidden="true" style={{ position: 'relative', display: 'flex', justifyContent: 'center' }}>
                  <span style={{ position: 'absolute', top: j ? 0 : 10, bottom: j === d.items.length - 1 ? 'auto' : 0, height: j === d.items.length - 1 ? 10 : undefined, width: 1, background: C.hair }} />
                  <span style={{ position: 'relative', marginTop: 7, width: 7, height: 7, borderRadius: '50%', background: C.text2 }} />
                </span>
                <span className="dv-wg-step-body" style={{ paddingBottom: j === d.items.length - 1 ? 0 : 14 }}>
                  <span style={{ fontWeight: 500 }}>{x.title}</span>
                  {x.place && <span className="dv-wg-sub">{x.place}</span>}
                  {x.note && <span className="dv-wg-meta">{x.note}</span>}
                </span>
              </li>
            ))}
          </ol>
        </div>
      ))}
    </Card>
  );
}

// ── places ──────────────────────────────────────────────────────────────────

function Places({ input }: { input: any }) {
  return (
    <Card name="places_list_display_v0" flush>
      {input.title && <div className="dv-wg-title" style={{ padding: '16px 20px 12px' }}>{input.title}</div>}
      {input.places.map((p: any, i: number) => (
        <a key={i} className="dv-wg-row" href={mapsUrl(p)} target="_blank" rel="noopener noreferrer"
          style={!i && !input.title ? { boxShadow: 'none' } : undefined}>
          <span style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={{ display: 'flex', alignItems: 'baseline', gap: 10 }}>
              <span style={{ fontWeight: 600 }}>{p.name}</span>
              {typeof p.rating === 'number' && (
                <span className="dv-wg-meta" aria-label={`${numberText(p.rating, locale())} / 5`}>{'★'} {numberText(p.rating, locale())}</span>
              )}
            </span>
            {p.address && <span className="dv-wg-sub">{p.address}</span>}
            {p.note && <span className="dv-wg-meta">{p.note}</span>}
          </span>
          <span className="dv-wg-mark"><Icon path={P.chevronRight} size={16} color="currentColor" /></span>
        </a>
      ))}
    </Card>
  );
}

// ── images ──────────────────────────────────────────────────────────────────

function Images({ input, img }: { input: any; img: (s: string, allowRemote?: boolean) => string | null }) {
  const pictures = usePictures(input.images.map((x: any) => x.src));
  return (
    <div data-widget="image_display_v0" lang={activeLang()} style={{ display: 'flex', flexWrap: 'wrap', gap: 10, maxWidth: 640 }}>
      {input.images.map((x: any, i: number) => {
        const far = remote(x.src);
        const src = img(x.src, pictures.shown);
        return (far || src) && (
          <figure key={i} style={{ margin: 0, display: 'flex', flexDirection: 'column', gap: 6, maxWidth: 320 }}>
            {far && !pictures.shown ? <Held src={x.src} width={240} height={160} radius={16} /> : src && (
              <a href={src} target="_blank" rel="noopener noreferrer" style={{ display: 'block', borderRadius: 16, overflow: 'hidden', boxShadow: `inset 0 0 0 1px ${C.border}`, background: C.surface }}>
                <img src={src} alt={x.caption ?? ''} style={{ maxWidth: 320, maxHeight: 320, display: 'block' }} />
              </a>
            )}
            {x.caption && <figcaption className="dv-wg-meta">{x.caption}</figcaption>}
          </figure>
        );
      })}
      {!pictures.shown && (
        <div style={{ flexBasis: '100%', display: 'flex' }}><ShowPictures hosts={pictures.hosts} onShow={pictures.show} /></div>
      )}
    </div>
  );
}

// ── translation ─────────────────────────────────────────────────────────────

function Translation({ input }: { input: any }) {
  return (
    <Card name="translation_display_v0">
      <div className="dv-wg-section" style={{ gap: 4 }}>
        {input.source_lang && <div className="dv-wg-label">{input.source_lang}</div>}
        <div style={{ color: C.text2, fontSize: 14.5, lineHeight: '22px' }}>{input.source_text}</div>
      </div>
      <hr className="dv-wg-rule" />
      <div className="dv-wg-section" style={{ gap: 4 }}>
        {input.target_lang && <div className="dv-wg-label">{input.target_lang}</div>}
        <div style={{ fontSize: 19, lineHeight: '27px', fontWeight: 500, letterSpacing: '-.005em' }}>{input.translated_text}</div>
        {input.pronunciation && <div className="dv-wg-sub" style={{ fontStyle: 'italic' }}>{input.pronunciation}</div>}
      </div>
      {input.notes && <div className="dv-wg-sub" style={{ padding: '10px 12px', borderRadius: 10, background: C.surface2 }}>{input.notes}</div>}
      <div className="dv-wg-actions"><CopyButton text={input.translated_text} /></div>
    </Card>
  );
}
