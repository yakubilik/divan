/** A ticket in a chat, as a capsule row that opens downwards (`lib/task-row.ts`).
 *
 *  Closed: a 44px capsule — the status slot, the title on one line, `#n`, a pill
 *  for an ended ticket and a chevron. The row is one real button: Enter and
 *  Space open it, and `aria-expanded` says whether it is. Opened, the details
 *  drop out under a thin rail one line after another; closed again, they fold
 *  back up and leave the page. The movements are CSS (`.dv-task` in
 *  divan-app.css), so `prefers-reduced-motion` stops all of them, and a browser
 *  asking for less motion is not made to wait for the fold either.
 *
 *  The words are in the DOM in the order a screen reader should say them —
 *  the state, the number, the title — and laid out in the order the eye reads a
 *  row: the badge, the title, the number, the pill. */
import { useId, useState, type HTMLAttributes, type ReactNode } from 'react';
import { C, ON_COLOUR, SHADOW } from '../lib/theme';
import { t, type Key } from '../lib/i18n';
import { PILL, reducedMotion, type RowState } from '../lib/task-row';

type Data = HTMLAttributes<HTMLElement> & Record<`data-${string}`, string | number | undefined>;

/** The colours a state is drawn in: the notice tones of `Timeline.tsx`. */
function colours(state: RowState): { color: string; tint: string } {
  switch (state) {
    case 'done': return { color: C.ok, tint: C.okBg };
    case 'failed': return { color: C.danger, tint: C.dangerBg };
    case 'blocked': return { color: C.warn, tint: C.warnBg };
    case 'cancelled': return { color: C.mute, tint: C.surface2 };
    default: return { color: C.mute, tint: C.surface2 };
  }
}

const GLYPH = {
  check: 'M20 6L9 17l-5-5',
  cross: 'M18 6L6 18M6 6l12 12',
  ask: 'M12 6v7M12 17.5v.5',
  retry: 'M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6',
  chevron: 'M6 9l6 6 6-6',
};

function Glyph({ d, size, color, width = 3.5, className }: { d: string; size: number; color: string; width?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" className={className}
      fill="none" stroke={color} strokeWidth={width} strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  );
}

const SLOT = 24;

function Slot({ state, round }: { state: RowState; round: number | null }) {
  if (state === 'done' || state === 'failed' || state === 'blocked') {
    const { color, tint } = colours(state);
    const filled = state !== 'blocked';
    return (
      <span className="dv-task-badge" data-badge={state} style={{ background: filled ? color : tint }}>
        {state === 'done' && <Glyph d={GLYPH.check} size={13} color={ON_COLOUR} />}
        {state === 'failed' && <Glyph d={GLYPH.cross} size={12} color={ON_COLOUR} />}
        {state === 'blocked' && <Glyph d={GLYPH.ask} size={13} color={color} width={3} />}
      </span>
    );
  }
  const running = state === 'running';
  const r = (SLOT - 2) / 2;
  const c = 2 * Math.PI * r;
  return (
    <span className="dv-task-ringbox">
      <svg width={SLOT} height={SLOT} aria-hidden="true" className={running ? 'dv-task-ring is-running' : 'dv-task-ring'}>
        <circle cx={SLOT / 2} cy={SLOT / 2} r={r} fill="none" stroke={C.borderStrong} strokeWidth={2} />
        {running && (
          <circle cx={SLOT / 2} cy={SLOT / 2} r={r} fill="none" stroke={C.mute} strokeWidth={2}
            strokeLinecap="round" strokeDasharray={`${c * 0.28} ${c * 0.72}`} />
        )}
      </svg>
      {running && round != null && <span className="dv-task-round" aria-hidden="true">{round}</span>}
    </span>
  );
}

function Pill({ state, word }: { state: RowState; word?: Key }) {
  const key = word ?? PILL[state];
  if (!key) return null;
  const { color, tint } = colours(state);
  return (
    <span className="dv-task-pill" data-pill={state} aria-hidden="true" style={{ color, background: tint }}>
      {t(key)}
      {state === 'failed' && !word && <Glyph d={GLYPH.retry} size={12} color={color} width={3} />}
    </span>
  );
}

/** A label on the left and a short mono fact on the right. */
export function DetailLine({ label, meta }: { label: ReactNode; meta?: ReactNode }) {
  return (
    <div className="dv-task-kv">
      <span className="k">{label}</span>
      {meta != null && meta !== '' && <span className="v">{meta}</span>}
    </div>
  );
}

export function TaskRow({ state, round = null, title, meta, word, pill, index = 0, after, details, region, rootProps, buttonProps, titleProps, label }: {
  state: RowState; round?: number | null; title: string;
  /** `#n`, in mono beside the title. */
  meta: string;
  /** The state in words, said first: the badge's text. */
  word: string;
  /** The pill's word, where it is not the state's own (`NOTICE_PILL`). */
  pill?: Key;
  /** Its place among the rows that arrived together: the stagger. */
  index?: number;
  /** A small word after the title (a notice still queued for the agent). */
  after?: ReactNode;
  /** What the dropdown holds, top to bottom; each is one staggered line. */
  details: ReactNode[];
  /** The dropdown's name, and the attributes it is found by. */
  region: { label: string; id?: string; props?: Data };
  rootProps?: Data; buttonProps?: Data; titleProps?: Data;
  /** The row's tooltip. */
  label: string;
}) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(false);
  const own = useId();
  const id = region.id ?? `task-${own}`;
  const toggle = () => {
    if (open) {
      setOpen(false);
      // Folded up by CSS; gone when that is done, or at once where nothing moves.
      if (reducedMotion()) setShown(false);
    } else {
      setOpen(true);
      setShown(true);
    }
  };
  const closing = shown && !open;
  const { className: rootClass, style: rootStyle, ...rootRest } = rootProps ?? {};
  const { className: buttonClass, ...buttonRest } = buttonProps ?? {};
  return (
    <div {...rootRest} className={`dv-task${rootClass ? ` ${rootClass}` : ''}`} data-state={state} data-open={open ? 'true' : 'false'}
      style={{ ...rootStyle, ['--i' as string]: index, background: C.surface, boxShadow: SHADOW.lift }}>
      <button {...buttonRest} type="button" className={`dv-task-head dv-hit${buttonClass ? ` ${buttonClass}` : ''}`}
        aria-expanded={open} aria-controls={id} title={label} onClick={toggle}>
        <span className="dv-task-slot">
          <Slot state={state} round={round} />
          <span className="dv-hidden">{word}</span>
        </span>
        <span className="dv-task-meta">{meta}</span>
        <span {...titleProps} className="dv-task-title"
          style={{ minWidth: 0, flex: 1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{title}</span>
        {after && <span className="dv-task-after">{after}</span>}
        <Pill state={state} word={pill} />
        <span className="dv-task-chev" aria-hidden="true">
          <Glyph d={GLYPH.chevron} size={15} color={C.mute} width={2.2} />
        </span>
      </button>
      {shown && (
        <div {...region.props} id={id} role="region" aria-label={region.label} className={`dv-task-drop${closing ? ' is-closing' : ''}`}
          aria-hidden={closing || undefined}
          onAnimationEnd={(e) => { if (e.target === e.currentTarget && closing) setShown(false); }}>
          <div className="dv-task-body">
            <span className="dv-task-rail" aria-hidden="true" />
            <div className="dv-task-lines">
              {details.filter((d) => d != null && d !== false).map((d, j) => (
                <div key={j} className="dv-task-line" style={{ ['--j' as string]: j }}>{d}</div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** Tickets filed in one turn, stacked 8px apart. */
export function TaskStack({ children }: { children: ReactNode }) {
  return <div className="dv-task-stack">{children}</div>;
}
