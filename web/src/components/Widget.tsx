import { Component, useEffect, useMemo, useState } from 'react';
import { C, R, chartPalette, useTheme } from '../lib/theme';
import { Btn, Icon, P, Segment, mono } from '../ui/kit';
import { fileUrl } from '../lib/actions';
import { sendError, t } from '../lib/i18n';
import {
  axisOf, chartData, clockOf, composeUrl, draftText, flashcards, imageSource, mapsUrl, optionsAnswer, safeUrl,
  scaled, shortNumber, siteOf, skyOf, slices, SKY_GLYPH, widgetOf,
} from '../lib/widgets';

/** A card that throws while it is drawn is the step it would otherwise have
 *  been (`fallback`): the panel's one boundary would stop the whole panel. */
export class CardBoundary extends Component<{ fallback: React.ReactNode; children: React.ReactNode }, { broken: boolean }> {
  state = { broken: false };
  static getDerivedStateFromError() { return { broken: true }; }
  render() { return this.state.broken ? this.props.fallback : this.props.children; }
}

/** A widget tool call, drawn as its card: the phone's cards
 *  (`app/src/components/widget.tsx`), one size up and a little plainer.
 *  `lib/widgets.ts` says which calls are cards. `onSend` sends a message as
 *  the person: an options card's tap. */
export function Widget({ tool, input, shown, hostKey, answer, onSend }: {
  tool: string; input: any; shown: boolean; hostKey: string;
  /** An options card's answer: the person's next message, undefined while there is none. */
  answer?: string | null; onSend?: (text: string) => Promise<unknown>;
}) {
  const img = (src: string) => imageSource(src, (p) => fileUrl(hostKey, p));
  switch (widgetOf(tool, input, shown)) {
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

const frame: React.CSSProperties = {
  background: C.surface, border: `1px solid ${C.border}`, borderRadius: R.card, padding: 16,
  display: 'flex', flexDirection: 'column', gap: 12, maxWidth: 640, minWidth: 0,
};
const title: React.CSSProperties = { fontSize: 16, fontWeight: 600, color: C.text };
const muted: React.CSSProperties = { fontSize: 13, lineHeight: '19px', color: C.mute };
const label: React.CSSProperties = { fontSize: 11, fontWeight: 600, letterSpacing: 0.6, textTransform: 'uppercase', color: C.mute };
const row: React.CSSProperties = { display: 'flex', alignItems: 'center', gap: 10 };
const link: React.CSSProperties = { color: 'inherit', textDecoration: 'none' };

function Card({ children, gap, pad }: { children: React.ReactNode; gap?: number; pad?: number }) {
  return <div data-widget style={{ ...frame, gap: gap ?? frame.gap, padding: pad ?? frame.padding }}>{children}</div>;
}

function CopyBtn({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <Btn onClick={() => { void navigator.clipboard?.writeText(text); setDone(true); setTimeout(() => setDone(false), 1400); }}>
      <Icon path={done ? P.check : P.copy} size={14} color={C.text} />{done ? t('copied') : t('copy')}
    </Btn>
  );
}

function Chart({ input }: { input: any }) {
  const { scheme } = useTheme();
  const colors = chartPalette(scheme);
  const color = (i: number) => colors[i % colors.length];
  const pie = input.type === 'pie' || input.type === 'donut';
  // Capped: a thousand points would be a thousand shapes (`chartData`).
  const { series, labels } = chartData(input, t('wgOther'));
  const unit = input.unit ?? '';
  const W = 560, H = 220, L = 44, B = 24;
  const total = series[0].values.reduce((a, v) => a + Math.max(0, v), 0);
  const legend = pie ? labels.map((l, i) => ({ name: `${l}  ${shortNumber(series[0].values[i])}${unit} · ${total ? Math.round(100 * series[0].values[i] / total) : 0}%`, color: color(i) }))
    : series.length > 1 || series[0].name ? series.map((s, i) => ({ name: s.name || `#${i + 1}`, color: color(i) })) : [];
  let plot: React.ReactNode;
  if (pie) {
    const r = H / 2 - 4;
    plot = slices(series[0].values, W / 2, H / 2, r, input.type === 'donut' ? r * 0.58 : 0)
      .map((d, i) => <path key={i} d={d} fill={color(i)} stroke={C.surface} strokeWidth={1.5} />);
  } else {
    const axis = axisOf(series.flatMap((s) => s.values));
    const ph = H - B - 6, pw = W - L - 4;
    const y = (v: number) => 6 + ph - ((v - axis.min) / (axis.max - axis.min)) * ph;
    const band = pw / labels.length;
    const x = (i: number) => L + band * i + band / 2;
    const every = Math.ceil(labels.length / 8);
    const bw = Math.max(2, (band * 0.7) / series.length);
    plot = (
      <>
        {axis.ticks.map((tk) => (
          <g key={tk}>
            <line x1={L} x2={W - 4} y1={y(tk)} y2={y(tk)} stroke={C.border} />
            <text x={L - 6} y={y(tk) + 4} fontSize={11} fill={C.mute} textAnchor="end">{shortNumber(tk)}</text>
          </g>
        ))}
        {labels.map((l, i) => (i % every ? null : <text key={i} x={x(i)} y={H - 6} fontSize={11} fill={C.mute} textAnchor="middle">{l}</text>))}
        {input.type === 'bar'
          ? series.map((s, k) => s.values.map((v, i) => {
            const top = y(Math.max(0, v)), bot = y(Math.min(0, v));
            return <rect key={`${k}-${i}`} x={x(i) - (bw * series.length) / 2 + k * bw} y={top} width={bw - 1} height={Math.max(1, bot - top)} rx={2} fill={color(k)}><title>{`${labels[i]}: ${v}${unit}`}</title></rect>;
          }))
          : series.map((s, k) => (
            <g key={k}>
              <polyline points={s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ')} fill="none" stroke={color(k)} strokeWidth={2} strokeLinejoin="round" />
              {s.values.map((v, i) => <circle key={i} cx={x(i)} cy={y(v)} r={3} fill={color(k)}><title>{`${labels[i]}: ${v}${unit}`}</title></circle>)}
            </g>
          ))}
      </>
    );
  }
  return (
    <Card>
      {!!input.title && <div style={title}>{input.title}</div>}
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'auto' }} role="img" aria-label={input.title || 'chart'}>{plot}</svg>
      {legend.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 16px' }}>
          {legend.map((l, i) => (
            <span key={i} style={{ ...row, gap: 6, fontSize: 12.5, color: C.text2 }}>
              <span style={{ width: 10, height: 10, borderRadius: 3, background: l.color }} />{l.name}
            </span>
          ))}
        </div>
      )}
    </Card>
  );
}

function Quiz({ input }: { input: any }) {
  const questions: any[] = input.questions ?? [];
  const cards = useMemo(() => flashcards(input), [input]);
  const [mode, setMode] = useState(questions.length ? t('wgQuiz') : t('wgFlashcards'));
  const [at, setAt] = useState(0);
  const [chosen, setChosen] = useState<(number | null)[]>(() => questions.map(() => null));
  const [card, setCard] = useState(0);
  const [back, setBack] = useState(false);
  const score = chosen.filter((x, i) => x === questions[i]?.answer).length;
  let body: React.ReactNode;
  if (mode === t('wgFlashcards')) {
    body = (
      <>
        <button type="button" onClick={() => setBack(!back)} style={{
          minHeight: 140, borderRadius: R.card, border: `1px solid ${C.borderStrong}`, cursor: 'pointer', padding: 20,
          background: back ? C.surface2 : C.surface, color: C.text, fontSize: back ? 14 : 16, whiteSpace: 'pre-wrap',
        }}>{back ? cards[card].back : cards[card].front}{!back && <div style={{ ...muted, marginTop: 8 }}>{t('wgTapToFlip')}</div>}</button>
        <div style={{ ...row, justifyContent: 'space-between' }}>
          <Btn disabled={card === 0} onClick={() => { setCard(card - 1); setBack(false); }}>{t('wgBack')}</Btn>
          <span style={muted}>{t('wgCardOf', { n: card + 1, total: cards.length })}</span>
          <Btn kind="primary" disabled={card === cards.length - 1} onClick={() => { setCard(card + 1); setBack(false); }}>{t('wgNext')}</Btn>
        </div>
      </>
    );
  } else if (at >= questions.length) {
    body = (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, padding: 12 }}>
        <div style={{ fontSize: 34, fontWeight: 300, color: C.text }}>{`${score}/${questions.length}`}</div>
        <div style={muted}>{t('wgScore', { n: score, total: questions.length })}</div>
        <Btn onClick={() => { setChosen(questions.map(() => null)); setAt(0); }}>{t('wgAgain')}</Btn>
      </div>
    );
  } else {
    const q = questions[at], pick = chosen[at], answered = pick != null;
    body = (
      <>
        <div style={muted}>{t('wgQuestionOf', { n: at + 1, total: questions.length })}</div>
        <div style={{ fontSize: 15, fontWeight: 500, color: C.text }}>{q.question}</div>
        {q.options.map((o: string, i: number) => {
          const right = answered && i === q.answer, wrong = answered && i === pick && !right;
          return (
            <button key={i} type="button" disabled={answered} data-option={i}
              onClick={() => setChosen((cur) => cur.map((x, k) => (k === at ? i : x)))}
              style={{ textAlign: 'left', padding: '10px 12px', borderRadius: R.btn, cursor: answered ? 'default' : 'pointer', fontSize: 14,
                       border: `1px solid ${right ? C.ok : wrong ? C.danger : C.border}`,
                       background: right ? C.okBg : wrong ? C.dangerBg : 'transparent', color: right ? C.ok : wrong ? C.danger : C.text }}>{o}</button>
          );
        })}
        {answered && q.explanation && <div style={muted}>{q.explanation}</div>}
        <div style={{ ...row, justifyContent: 'flex-end' }}>
          <Btn kind="primary" disabled={!answered} onClick={() => setAt(at + 1)}>{at === questions.length - 1 ? t('wgSeeScore') : t('wgNext')}</Btn>
        </div>
      </>
    );
  }
  return (
    <Card>
      {!!input.title && <div style={title}>{input.title}</div>}
      {questions.length > 0 && <Segment value={mode} options={[t('wgQuiz'), t('wgFlashcards')]} onChange={setMode} />}
      {body}
    </Card>
  );
}

function Timer({ seconds }: { seconds: number }) {
  const [left, setLeft] = useState(seconds);
  const [running, setRunning] = useState(false);
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => setLeft((l) => Math.max(0, l - 1)), 1000);
    return () => clearInterval(id);
  }, [running]);
  useEffect(() => { if (left === 0) setRunning(false); }, [left]);
  return (
    <button type="button" onClick={() => { if (left === 0) setLeft(seconds); setRunning(left === 0 || !running); }}
      style={{ ...row, ...mono, gap: 6, alignSelf: 'flex-start', fontSize: 12, padding: '3px 10px', borderRadius: 999, border: 'none', cursor: 'pointer',
               background: running ? C.accent : left === 0 ? C.warnBg : C.surface2, color: running ? C.onAccent : C.text }}>
      <Icon path={running ? P.stop : P.play} size={11} color={running ? C.onAccent : C.text} />{clockOf(left)}
    </button>
  );
}

function Recipe({ input, img }: { input: any; img: (s: string) => string | null }) {
  const base = Number.isInteger(input.servings) && input.servings > 0 ? input.servings : undefined;
  const [servings, setServings] = useState(base ?? 1);
  const images = (input.images ?? []).map((s: any) => (typeof s === 'string' ? img(s) : null)).filter(Boolean) as string[];
  return (
    <Card>
      {images.length > 0 && (
        <div style={{ display: 'flex', gap: 6, overflowX: 'auto' }}>
          {images.map((s) => <img key={s} src={s} alt="" style={{ height: 160, borderRadius: R.media, objectFit: 'cover' }} />)}
        </div>
      )}
      <div>
        <div style={{ ...title, fontSize: 18 }}>{input.title}</div>
        {input.description && <div style={muted}>{input.description}</div>}
        {input.time && <div style={{ ...muted, fontSize: 12 }}>{input.time}</div>}
      </div>
      {base != null && (
        <div style={row}>
          <span style={{ flex: 1, fontSize: 14, color: C.text }}>{t('wgServings')}</span>
          <Btn disabled={servings <= 1} onClick={() => setServings(servings - 1)}>−</Btn>
          <span style={{ minWidth: 20, textAlign: 'center', fontWeight: 600, color: C.text }}>{servings}</span>
          <Btn onClick={() => setServings(servings + 1)}>+</Btn>
        </div>
      )}
      <div style={label}>{t('wgIngredients')}</div>
      <div>
        {input.ingredients.map((x: any, i: number) => (
          <div key={i} style={{ ...row, padding: '6px 0', borderBottom: `1px solid ${C.border}`, fontSize: 14, color: C.text }}>
            <span style={{ minWidth: 72, fontWeight: 600 }}>{[scaled(x.amount, base, servings), x.unit].filter(Boolean).join(' ')}</span>
            <span>{x.name}</span>
          </div>
        ))}
      </div>
      <div style={label}>{t('wgSteps')}</div>
      <ol style={{ margin: 0, paddingLeft: 22, display: 'flex', flexDirection: 'column', gap: 10, color: C.text, fontSize: 14, lineHeight: '20px' }}>
        {input.steps.map((s: any, i: number) => (
          <li key={i}><div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>{s.text}{s.timer_seconds > 0 && <Timer seconds={s.timer_seconds} />}</div></li>
        ))}
      </ol>
    </Card>
  );
}

function Compose({ input }: { input: any }) {
  const drafts = [{ label: t('wgDraft'), subject: input.subject, body: input.body },
                  ...(input.variants ?? []).filter((v: any) => v?.label && v?.body)];
  const [at, setAt] = useState(drafts[0].label);
  const pick = drafts.find((d) => d.label === at) ?? drafts[0];
  const d = { ...input, subject: pick.subject ?? input.subject, body: pick.body };
  const text = input.kind === 'text';
  const field = (k: string, v?: string) => v ? (
    <div style={{ ...row, padding: '6px 0', borderBottom: `1px solid ${C.border}`, fontSize: 13 }}>
      <span style={{ width: 60, color: C.mute }}>{k}</span><span style={{ color: C.text }}>{v}</span>
    </div>
  ) : null;
  return (
    <Card>
      {drafts.length > 1 && <Segment value={at} options={drafts.map((x) => x.label)} onChange={setAt} />}
      <div>
        {field(t('wgTo'), (input.to ?? []).join(', '))}
        {field(t('wgCc'), (input.cc ?? []).join(', '))}
        {!text && field(t('wgSubject'), d.subject)}
      </div>
      <div style={{ whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: '21px', color: C.text }}>{d.body}</div>
      <div style={{ ...row, gap: 8 }}>
        <CopyBtn text={draftText(text ? { body: d.body } : d)} />
        <a href={composeUrl(d)} style={link}><Btn kind="primary"><Icon path={P.external} size={14} color={C.onAccent} />{text ? t('wgOpenMessages') : t('wgOpenMail')}</Btn></a>
      </div>
    </Card>
  );
}

const sky = (code?: number) => { const s = skyOf(code); return s ? SKY_GLYPH[s] : ''; };

function Weather({ input }: { input: any }) {
  const u = input.units === 'F' ? '°F' : '°';
  const deg = (v?: number) => (typeof v === 'number' ? `${Math.round(v)}${u}` : '');
  const now = input.current;
  return (
    <Card>
      <div style={muted}>{input.location}</div>
      <div style={{ ...row, gap: 14 }}>
        <span style={{ fontSize: 44, fontWeight: 300, color: C.text }}>{deg(now.temp)}</span>
        <div>
          <div style={{ fontSize: 15, color: C.text }}>{[sky(now.code), now.condition].filter(Boolean).join('  ')}</div>
          {(now.high != null || now.low != null) && <div style={muted}>{t('wgHighLow', { h: deg(now.high), l: deg(now.low) })}</div>}
          {now.feels_like != null && <div style={muted}>{t('wgFeels', { t: deg(now.feels_like) })}</div>}
        </div>
      </div>
      {!!input.hourly?.length && (
        <div style={{ display: 'flex', gap: 18, overflowX: 'auto', padding: '8px 0', borderTop: `1px solid ${C.border}` }}>
          {input.hourly.map((h: any, i: number) => (
            <div key={i} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4, fontSize: 13, color: C.text }}>
              <span style={{ fontSize: 12, color: C.mute }}>{h.time}</span><span>{sky(h.code) || ' '}</span><b>{deg(h.temp)}</b>
            </div>
          ))}
        </div>
      )}
      {(input.daily ?? []).map((d: any, i: number) => (
        <div key={i} style={{ ...row, borderTop: `1px solid ${C.border}`, paddingTop: 6, fontSize: 14, color: C.text }}>
          <span style={{ flex: 1 }}>{d.day}</span><span style={{ width: 24, textAlign: 'center' }}>{sky(d.code)}</span>
          <span style={{ width: 40, textAlign: 'right', color: C.mute }}>{deg(d.low)}</span>
          <span style={{ width: 40, textAlign: 'right', fontWeight: 600 }}>{deg(d.high)}</span>
        </div>
      ))}
    </Card>
  );
}

function Links({ input }: { input: any }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxWidth: 640 }}>
      {input.links.map((l: any, i: number) => {
        // Only http(s) becomes a link: a `javascript:` one would run in the panel's own origin.
        const url = safeUrl(l.url), image = safeUrl(l.image);
        const body = (
          <>
            {image && <img src={image} alt="" style={{ width: 56, height: 56, borderRadius: 8, objectFit: 'cover' }} />}
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>{l.title || l.url}</div>
              {l.description && <div style={muted}>{l.description}</div>}
              <div style={{ fontSize: 12, color: C.faint }}>{l.site || siteOf(l.url)}</div>
            </div>
            {url && <Icon path={P.external} size={14} />}
          </>
        );
        const box = { ...frame, ...link, flexDirection: 'row' as const, padding: 12 };
        return url
          ? <a key={i} href={url} target="_blank" rel="noopener noreferrer" style={box}>{body}</a>
          : <div key={i} style={box}>{body}</div>;
      })}
    </div>
  );
}

function Steps({ input }: { input: any }) {
  const [all, setAll] = useState(false);
  const steps: any[] = input.steps;
  return (
    <Card>
      {input.title && <div style={title}>{input.title}</div>}
      <ol style={{ margin: 0, paddingLeft: 22, display: 'flex', flexDirection: 'column', gap: 8, color: C.text, fontSize: 14 }}>
        {(all ? steps : steps.slice(0, 3)).map((s, i) => (
          <li key={i}><div style={{ fontWeight: 500 }}>{s.title}</div>{s.detail && <div style={muted}>{s.detail}</div>}</li>
        ))}
      </ol>
      {steps.length > 3 && <Btn onClick={() => setAll(!all)}>{all ? t('wgShowLess') : t('wgViewAll', { n: steps.length })}</Btn>}
    </Card>
  );
}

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
    <Card gap={8}>
      {input.question && <div style={{ ...title, fontSize: 15 }}>{input.question}</div>}
      {input.options.map((o: any, i: number) => (
        <button key={i} type="button" disabled={closed} data-option={i} data-picked={picked === i || undefined}
          onClick={() => void pick(i)}
          style={{ ...row, textAlign: 'left', padding: '10px 12px', borderRadius: R.btn, cursor: closed ? 'default' : 'pointer',
                   border: `1px solid ${picked === i ? C.text : C.border}`, background: 'transparent',
                   // the ones not taken go quiet in colour: the panel fades nothing
                   color: closed && picked !== i ? C.mute : C.text }}>
          <span style={{ flex: 1 }}><div style={{ fontSize: 14, fontWeight: 500 }}>{o.label}</div>{o.description && <div style={muted}>{o.description}</div>}</span>
          <Icon path={picked === i ? P.check : P.chevronRight} size={14} />
        </button>
      ))}
      {error && <div role="alert" style={{ fontSize: 12, color: C.danger }}>{error}</div>}
    </Card>
  );
}

function Comparison({ input }: { input: any }) {
  const cell: React.CSSProperties = { padding: '8px 12px', borderBottom: `1px solid ${C.border}`, textAlign: 'left', fontSize: 13, color: C.text };
  const on = (i: number): React.CSSProperties => (input.pick === i ? { background: C.accentTint } : {});
  return (
    <Card>
      {input.title && <div style={title}>{input.title}</div>}
      <div style={{ overflowX: 'auto' }}>
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead><tr><th style={cell} />{input.items.map((it: any, i: number) => (
            <th key={i} style={{ ...cell, ...on(i) }}>
              {input.pick === i && <div style={{ fontSize: 10, color: C.danger }}>{t('wgPick').toUpperCase()}</div>}{it.name}
            </th>
          ))}</tr></thead>
          <tbody>{input.criteria.map((cr: string, r: number) => (
            <tr key={r}><td style={{ ...cell, color: C.mute }}>{cr}</td>
              {input.items.map((it: any, i: number) => <td key={i} style={{ ...cell, ...on(i) }}>{String(it.values[r] ?? '')}</td>)}</tr>
          ))}</tbody>
        </table>
      </div>
    </Card>
  );
}

function Itinerary({ input }: { input: any }) {
  return (
    <Card>
      {input.title && <div style={title}>{input.title}</div>}
      {input.days.map((d: any, i: number) => (
        <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={label}>{d.label}</div>
          {d.items.map((x: any, j: number) => (
            <div key={j} style={{ display: 'flex', gap: 10 }}>
              <span style={{ ...mono, width: 48, fontSize: 12, color: C.faint }}>{x.time ?? ''}</span>
              <div style={{ borderLeft: `2px solid ${C.border}`, paddingLeft: 10 }}>
                <div style={{ fontSize: 14, fontWeight: 500, color: C.text }}>{x.title}</div>
                {x.place && <div style={muted}>{x.place}</div>}
                {x.note && <div style={{ ...muted, fontSize: 12 }}>{x.note}</div>}
              </div>
            </div>
          ))}
        </div>
      ))}
    </Card>
  );
}

function Places({ input }: { input: any }) {
  return (
    <Card gap={0}>
      {input.title && <div style={{ ...title, paddingBottom: 8 }}>{input.title}</div>}
      {input.places.map((p: any, i: number) => (
        <a key={i} href={mapsUrl(p)} target="_blank" rel="noopener noreferrer"
          style={{ ...link, ...row, padding: '10px 0', borderTop: `1px solid ${C.border}` }}>
          <div style={{ flex: 1 }}>
            <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>{p.name}
              {typeof p.rating === 'number' && <span style={{ fontWeight: 400, color: C.mute }}>{`  ★ ${p.rating}`}</span>}</div>
            {p.address && <div style={muted}>{p.address}</div>}
            {p.note && <div style={{ ...muted, fontSize: 12 }}>{p.note}</div>}
          </div>
          <Icon path={P.chevronRight} size={14} />
        </a>
      ))}
    </Card>
  );
}

function Images({ input, img }: { input: any; img: (s: string) => string | null }) {
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, maxWidth: 640 }}>
      {input.images.map((x: any, i: number) => {
        const src = img(x.src);
        return src && (
          <figure key={i} style={{ margin: 0, display: 'flex', flexDirection: 'column', gap: 4 }}>
            <a href={src} target="_blank" rel="noopener noreferrer"><img src={src} alt={x.caption ?? ''} style={{ maxWidth: 320, maxHeight: 320, borderRadius: R.media, display: 'block' }} /></a>
            {x.caption && <figcaption style={muted}>{x.caption}</figcaption>}
          </figure>
        );
      })}
    </div>
  );
}

function Translation({ input }: { input: any }) {
  return (
    <Card>
      {input.source_lang && <div style={label}>{input.source_lang}</div>}
      <div style={{ fontSize: 14, color: C.text2 }}>{input.source_text}</div>
      <div style={{ height: 1, background: C.border }} />
      {input.target_lang && <div style={label}>{input.target_lang}</div>}
      <div style={{ fontSize: 18, fontWeight: 500, color: C.text }}>{input.translated_text}</div>
      {input.pronunciation && <div style={{ ...muted, fontStyle: 'italic' }}>{input.pronunciation}</div>}
      {input.notes && <div style={muted}>{input.notes}</div>}
      <div><CopyBtn text={input.translated_text} /></div>
    </Card>
  );
}
