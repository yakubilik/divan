/** The parts the new desktop screens are made of.
 *
 *  The screens themselves follow in later tickets — a dashboard over several
 *  projects, a project, a branch, a ticket, the machine pages — and none of them
 *  should have to decide again what a card is, how tall a pill stands or which
 *  grey a timestamp takes. Everything here was measured off
 *  `design/divan/frames/12-web12-*.html` … `15-web15-*.html`: the frame and the
 *  option each part came from is named above it, and the numbers are the
 *  frame's own. A part the desktop frames never draw says so.
 *
 *  Colour never comes from here. Every value is a token reference out of
 *  `src/lib/theme.ts` (`T.ink3` is `var(--dv-ink3)`), so a screen built out of
 *  these parts is correct in both themes without knowing which one it is in,
 *  and cannot introduce a colour of its own. `scripts/test-divan.mjs` renders
 *  every part in both themes and reads the colours back off the markup.
 *
 *  `ui/kit.tsx` is the older set the existing screens are built from. The two
 *  are not meant to be mixed in one file; what this module does take from it is
 *  the icon vocabulary (`Icon`, `P`) and the mono style, because a second set of
 *  glyphs would be a worse duplication than this import.
 */
import React from 'react';
import {
  EXECUTORS, monogram, ON_COLOUR, outline, RADIUS,
  SHADOW, SIZE, STATE_MARK, stateColour, T, toneColours,
  type ExecutorFace, type State, type Tone,
} from '../lib/theme';
import { Icon, P, mono } from './kit';
import { t as tl } from '../lib/i18n';
import { brandLogo, brandShortName, useBrand } from '../lib/brand';

/** What a part hands to the browser's own drag: a ticket is picked up, a column
 *  catches it. Handlers only — no part draws differently for having one. What a
 *  card in the air looks like is `lifted` on a card and `dragging`/`dropping` on
 *  a column, which are states the frames draw and these are not. */
export type DragProps = Pick<React.HTMLAttributes<HTMLElement>,
  'onDragStart' | 'onDragEnd' | 'onDragOver' | 'onDragLeave' | 'onDrop'> & { draggable?: boolean };

/** A part that goes somewhere is a button; one that does not is a plain box.
 *  The frames draw no pressed or hovered state, so neither is invented here:
 *  what a press does is the screen's business, and what it looks like is the
 *  browser's default cursor and nothing else. */
function Tap({ onClick, title, current, drag, className, style, children }: {
  onClick?: () => void; title?: string; className?: string;
  /** The one of a set that is where you are. The frames say it with a fill;
   *  this says it to a reader who cannot see one, and to a check. */
  current?: boolean;
  drag?: DragProps;
  style: React.CSSProperties; children?: React.ReactNode;
}) {
  const here = current ? ('page' as const) : undefined;
  if (!onClick) return <div className={className} style={style} title={title} aria-current={here} {...drag}>{children}</div>;
  return (
    <button type="button" className={className}
      onClick={(e) => { e.stopPropagation(); onClick(); }}
      title={title} aria-current={here} {...drag}
      style={{ font: 'inherit', border: 'none', textAlign: 'left', cursor: 'pointer', ...style }}>
      {children}
    </button>
  );
}

// ── 1 · card ────────────────────────────────────────────────────────────────

/** The block everything on a Divan screen sits in.
 *
 *  Web14 W6: `background:var(--s1); border-radius:16px; padding:16px 18px;
 *  gap:12px`, and — 56 times across the four desktop frames — a hairline drawn
 *  as `box-shadow:0 0 0 1px var(--line)` rather than as a border, so that the
 *  corner stays exact and the ring costs no layout.
 *
 *  The ring is the card's whole state vocabulary: `line` when it is ordinary,
 *  `amber` when it is asking (Web12 W1's panel, `inset 0 0 0 1px` in the amber),
 *  `red` when it has stopped, `run` when it is the one being carried. Web14 W9
 *  draws the card that is being typed into at `0 0 0 1.5px var(--amber)` with a
 *  long fall under it, which is `ring="amber"` and `raised`.
 *
 *  `bar` is the two-pixel green rule across the top of a card whose work is
 *  running, at the fraction of it that is done.
 *
 *  The frames draw two paddings and this is both of them: a card that is a
 *  section of a page is `16px 18px` (Web14 W6), and a card that is a ticket in
 *  a board column is `12px 14px 13px` at `gap:8px`, which is `tight` (Web12 W2,
 *  where four columns of them agree).
 *
 *  `inset={false}` is the card whose children carry the padding, because they
 *  are rows rather than a block — the agent roster of Web12 W1 (`padding:2px
 *  12px`, each row over a `line`) and the machines table of Web15 W12.
 *
 *  `hollow` is the one ticket on Web12 W2's board that is not a surface at all:
 *  the card nothing runs on, drawn `background:transparent` inside a `1.5px
 *  dashed var(--line2)` outline, because a card waiting for a person is a slot
 *  rather than a thing at work. */
export function Card({
  ring = 'line', lifted, raised, bar, inset = true, tight, hollow,
  radius = tight ? RADIUS.tile : RADIUS.card,
  onClick, title, drag, style, children,
}: {
  ring?: 'line' | 'amber' | 'red' | 'run' | 'none';
  /** Being carried: the surface a step further from the page. */
  lifted?: boolean;
  /** Standing over the page rather than on it — a popover, the card being
   *  written. Thickens the ring to 1.5px, the way Web14 W9 draws it. */
  raised?: boolean;
  bar?: number | null;
  inset?: boolean;
  /** A ticket card rather than a section of a page: the board's own padding
   *  and, with it, the board's own 14 pt corner. */
  tight?: boolean;
  radius?: number;
  /** An outline rather than a surface: the ticket nothing runs on. */
  hollow?: boolean;
  onClick?: () => void;
  title?: string;
  drag?: DragProps;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}) {
  const edge = hollow ? null
    : ring === 'none' ? null
    : ring === 'amber' ? T.amberRing
    : ring === 'red' ? T.red
    : ring === 'run' ? T.run
    : lifted ? T.line2 : T.line;
  const width = raised ? 1.5 : 1;
  const shadow = [
    edge ? `0 0 0 ${width}px ${edge}` : null,
    raised ? `0 12px 30px ${T.sh}` : lifted ? SHADOW.pop : null,
  ].filter(Boolean).join(', ');
  return (
    <Tap onClick={onClick} title={title} drag={drag} style={{
      background: hollow ? 'transparent' : lifted ? T.sLift : T.s1,
      borderRadius: radius,
      border: hollow ? `1.5px dashed ${T.line2}` : undefined,
      boxShadow: shadow || undefined,
      padding: !inset ? 0 : tight ? '12px 14px 13px' : '16px 18px',
      display: 'flex', flexDirection: 'column', gap: !inset ? 0 : tight ? 8 : 12,
      minWidth: 0, overflow: 'hidden', boxSizing: 'border-box',
      ...style,
    }}>
      {bar != null && (
        <div style={{
          height: 2, width: `${Math.max(0, Math.min(1, bar)) * 100}%`, background: T.run,
          margin: !inset ? 0 : tight ? '-12px -14px 0' : '-16px -18px 0', flexShrink: 0,
        }} />
      )}
      {children}
    </Tap>
  );
}

// ── 2 · row ─────────────────────────────────────────────────────────────────

/** A line of a list, one level deep and no further.
 *
 *  Web15 W12, the machines table: `padding:13px 18px; gap:14px; border-top:1px
 *  solid var(--line)`, a 32 pt well of `s2` holding a 17 pt glyph, a 14 pt
 *  semibold title over a 12 pt grey line, and mono meta at the end — `12s ago`,
 *  `3 tasks` — in `ink2`, or in a state's colour when something is wrong. A row
 *  that wants a person is washed in that state (`background:var(--amberBg)`,
 *  which is the unreachable machine of that frame).
 *
 *  `right` is what that table puts at the far end: the row's own buttons. A row
 *  that goes somewhere instead has the chevron. */
export function Row({
  icon, lead, title, note, meta, tone, wash, right, first, chevron, mark, onClick, style,
}: {
  /** A path out of `P`, the panel's own icon vocabulary. */
  icon?: string;
  /** What stands where that glyph well does, for a row whose subject has a mark
   *  of its own: Web12 W1's agent roster puts a project's monogram there. */
  lead?: React.ReactNode;
  title: React.ReactNode;
  /** The grey line under it. */
  note?: React.ReactNode;
  /** The mono word at the end: `all reachable`, `2h 14m`. */
  meta?: string | null;
  /** Which state that word is in. Grey unless something is wrong. */
  tone?: Tone;
  /** Wash the whole row in that state, the way an unreachable machine is. */
  wash?: boolean;
  right?: React.ReactNode;
  /** The first row of a list has no line above it. */
  first?: boolean;
  chevron?: boolean;
  /** A title set in mono: a machine's name, a ticket's id. */
  mark?: boolean;
  onClick?: () => void;
  style?: React.CSSProperties;
}) {
  const t = tone ? toneColours(tone) : null;
  return (
    <Tap onClick={onClick} className={wash && t ? 'dv-tinted' : undefined} style={{
      display: 'flex', alignItems: 'center', gap: 14, padding: '13px 18px',
      borderTop: first ? undefined : `1px solid ${T.line}`,
      background: wash && t ? t.bg : 'transparent',
      width: '100%', boxSizing: 'border-box', minWidth: 0, color: T.ink,
      ...style,
    }}>
      {lead ?? (!!icon && <Well icon={icon} />)}
      <span style={{ flex: 1, minWidth: 0 }}>
        <span style={{
          ...(mark ? mono : null), display: 'block', fontSize: 14, fontWeight: 600,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>{title}</span>
        {!!note && (
          <span style={{
            display: 'block', fontSize: 12, color: T.ink3, marginTop: 2,
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>{note}</span>
        )}
      </span>
      {!!meta && (
        <span style={{
          ...mono, flex: 'none', fontSize: 12.5, fontWeight: tone ? 500 : 400,
          color: t ? t.fg : T.ink2, whiteSpace: 'nowrap',
        }}>{meta}</span>
      )}
      {right}
      {chevron && <Icon path={P.chevronRight} size={16} color={T.ink3} />}
    </Tap>
  );
}

/** The square a row opens on: `32px` of `s2` at `border-radius:9px` holding a
 *  `17px` glyph (Web15 W12's machines) or, where what it stands for has no
 *  glyph, two letters in mono (W16's accounts, drawn `34px` at `600 12px`).
 *  The frames draw it 33 times; a row draws its own, and a table hands it in
 *  as the first cell. */
export function Well({ icon, mark, size = SIZE.rowWell, style }: {
  icon?: string;
  /** Two letters, for a thing the vocabulary has no glyph for. */
  mark?: string;
  size?: number;
  style?: React.CSSProperties;
}) {
  return (
    <span style={{
      ...(mark ? mono : null), flex: 'none', width: size, height: size,
      borderRadius: RADIUS.well, background: T.s2, color: T.ink2,
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      fontSize: 12, fontWeight: 600, ...style,
    }}>
      {icon ? <Icon path={icon} size={SIZE.rowIcon} color={T.ink2} /> : mark}
    </span>
  );
}

// ── 3 · pill ────────────────────────────────────────────────────────────────

/** The one tappable shape that is not a row: the project chips across the top
 *  bar, and the answers under a question.
 *
 *  Web12 W1 and Web14 W6/W9 draw it 46 times, character for character:
 *  `height:32px; padding:0 12px; border-radius:16px; gap:7px; font:500 13px`,
 *  a 7 pt dot in front, `s1` behind it — and the selected one filled with
 *  `ink`, its label in the page colour. Web12 W1's chat panel draws the same
 *  shape as an answer: amber when it is the one being proposed, an `inset 0 0 0
 *  1px var(--line2)` outline when it is one of the others. */
export function Pill({ label, face = 'surface', dot, onClick, title, style }: {
  label: React.ReactNode;
  /** `surface` an unselected chip · `ink` the selected one · `amber` the answer
   *  being proposed · `outline` an answer beside it. */
  face?: 'surface' | 'ink' | 'amber' | 'outline';
  /** The dot in front, as a state or as a colour outright. */
  dot?: State | string | null;
  onClick?: () => void;
  title?: string;
  style?: React.CSSProperties;
}) {
  const background = face === 'ink' ? T.ink : face === 'amber' ? T.amber
    : face === 'outline' ? 'transparent' : T.s1;
  const colour = face === 'ink' ? T.bg : face === 'amber' ? T.onAmber : T.ink;
  return (
    <Tap onClick={onClick} title={title} style={{
      flex: 'none', height: SIZE.pill, padding: '0 12px', borderRadius: RADIUS.pill,
      display: 'inline-flex', alignItems: 'center', gap: 7,
      fontSize: 13, fontWeight: 500, whiteSpace: 'nowrap',
      background, color: colour,
      boxShadow: face === 'outline' ? outline(T.line2) : undefined,
      ...style,
    }}>
      {!!dot && <StatusDot state={dot} />}
      {label}
    </Tap>
  );
}

/** The buttons a card and an empty state end on. Web14 W9: `height:34px;
 *  border-radius:11px`, the filled one `background:var(--ink); color:var(--bg)`
 *  at 600 14, the outlined one `1px solid var(--line2)` at 500 14. Web15 W12's
 *  row actions are the same button one step smaller (`height:32px;
 *  border-radius:9px`), which is `small`.
 *
 *  A button there is nothing to press is drawn the way `Counter` draws a count
 *  of zero: it drops its fill and goes grey on `s2`, rather than fading behind
 *  its own colour. The frames never draw one — every button on an artboard is
 *  live — but the pages a computer answers are full of them (nothing to update,
 *  no pty to stop, no account to sign out of), and a white label at 0.45 over
 *  the ink reads at 1.7:1 in one theme, which is the reason it is a tone here
 *  and not an opacity. */
export function Button({ label, face = 'ink', icon, small, wide, disabled, onClick, title, style }: {
  label: React.ReactNode;
  face?: 'ink' | 'amber' | 'outline';
  icon?: string;
  small?: boolean;
  wide?: boolean;
  /** Nothing to press: the fill goes, the label goes grey, the handler is not
   *  offered at all, so it is inert to a keyboard as well as to a mouse. */
  disabled?: boolean;
  onClick?: () => void;
  title?: string;
  style?: React.CSSProperties;
}) {
  const background = disabled ? T.s2
    : face === 'ink' ? T.ink : face === 'amber' ? T.amber : 'transparent';
  const colour = disabled ? T.ink3
    : face === 'ink' ? T.bg : face === 'amber' ? T.onAmber : T.ink;
  return (
    <Tap onClick={disabled ? undefined : onClick} title={title} style={{
      flex: wide ? 1 : 'none',
      height: small ? SIZE.pill : SIZE.button,
      padding: small ? '0 12px' : '0 14px',
      borderRadius: small ? RADIUS.well : RADIUS.button,
      display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 8,
      fontSize: small ? 13 : 14, fontWeight: face === 'outline' ? 500 : 600, whiteSpace: 'nowrap',
      background, color: colour,
      boxShadow: face === 'outline' && !disabled ? outline(T.line2) : undefined,
      ...style,
    }}>
      {!!icon && <Icon path={icon} size={16} color={colour} />}
      {label}
    </Tap>
  );
}

// ── 4 · tab ─────────────────────────────────────────────────────────────────

export interface TabItem {
  key: string;
  label: string;
  /** The number the frames put after the word: `Chats 6`. */
  count?: number | string | null;
}

/** Overview · Board · Chats, over a project. Web14 W6 and Web12 W2: a track of
 *  `s1` at `border-radius:12px; padding:3px`, each tab `padding:8px 18px` at
 *  `500 13.5px`, and the selected one a card sitting in that well — `s2` at
 *  `border-radius:9px`, the others in `ink2`. */
export function Tabs({ tabs, value, onChange, style }: {
  tabs: TabItem[];
  value: string;
  onChange?: (key: string) => void;
  style?: React.CSSProperties;
}) {
  return (
    <div role="tablist" style={{
      flex: 'none', display: 'flex', background: T.s1, borderRadius: RADIUS.tab, padding: 3,
      fontSize: 13.5, fontWeight: 500, ...style,
    }}>
      {tabs.map((tab) => {
        const on = tab.key === value;
        return (
          <button
            key={tab.key} type="button" role="tab" aria-selected={on}
            onClick={onChange && (() => onChange(tab.key))}
            style={{
              padding: '8px 18px', border: 'none', borderRadius: on ? RADIUS.well : 0,
              background: on ? T.s2 : 'transparent', color: on ? T.ink : T.ink2,
              font: 'inherit', cursor: onChange ? 'pointer' : 'default', whiteSpace: 'nowrap',
            }}
          >
            {tab.label}
            {tab.count != null && <span style={{ ...mono, marginLeft: 7, color: T.ink3 }}>{tab.count}</span>}
          </button>
        );
      })}
    </div>
  );
}

// ── 5 · column tab ──────────────────────────────────────────────────────────

/** One column of the board. On a phone the four columns are four tabs and the
 *  tabs are the drop targets; on the desktop there is room for the columns
 *  themselves, so the tab and the column are the same thing and this is it.
 *
 *  Web12 W2 and Web14 W9: `border-radius:16px; padding:12px; gap:10px`, the
 *  head `padding:2px 4px 6px` with the name at `600 14px`, a mono count 8 pt
 *  after it and a mono aside — `someday`, `agents working` — at the far end.
 *  The column that has work in it carries a faint green wash (the frames write
 *  it a third of the weight of `--runBg`, which is the one green wash the table
 *  has), and while a card is in the air every column that would take it shows a
 *  `1.5px dashed var(--line2)` outline and the one under the cursor turns green. */
export function ColumnTab({
  label, count, sub, live, dragging, dropping, onClick, drag, style, children,
}: {
  label: string;
  count?: number | string | null;
  /** The mono aside at the far end. */
  sub?: string | null;
  /** Work is happening in this column. */
  live?: boolean;
  /** A card is in the air: every column says whether it would take it. */
  dragging?: boolean;
  /** This is the one under the cursor. */
  dropping?: boolean;
  onClick?: () => void;
  /** The column is the drop target, so the handlers go on the whole of it and
   *  not on the head that names it. */
  drag?: DragProps;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}) {
  const edge = dropping ? T.run : dragging ? T.line2 : null;
  return (
    <div {...drag} style={{
      display: 'flex', flexDirection: 'column', gap: 10, minHeight: 0, minWidth: 0,
      borderRadius: RADIUS.card, padding: 12, boxSizing: 'border-box',
      background: dropping || live ? T.runBg : 'transparent',
      border: edge ? `1.5px ${dropping ? 'solid' : 'dashed'} ${edge}` : '1.5px solid transparent',
      ...style,
    }}>
      <button
        type="button" role="tab" aria-selected={!!dropping} onClick={onClick}
        style={{
          display: 'flex', alignItems: 'baseline', gap: 8, padding: '2px 4px 6px',
          background: 'transparent', border: 'none', font: 'inherit',
          cursor: onClick ? 'pointer' : 'default', color: dropping ? T.run : T.ink,
        }}
      >
        <span style={{ fontSize: 14, fontWeight: 600, whiteSpace: 'nowrap' }}>{label}</span>
        {count != null && (
          <span style={{ ...mono, fontSize: 12, color: dropping ? T.run : T.ink3 }}>{count}</span>
        )}
        {!!sub && (
          <span style={{
            ...mono, fontSize: 11, color: T.ink3, marginLeft: 'auto',
            whiteSpace: 'nowrap', flex: 'none',
          }}>{sub}</span>
        )}
      </button>
      {children}
    </div>
  );
}

// ── 6 · status dot ──────────────────────────────────────────────────────────

/** The smallest thing on a screen that carries a state: `width:7px;height:7px;
 *  border-radius:4px`, drawn 60-odd times across the frames — in a project
 *  chip, in front of a branch, three in a row for three machines. A machine
 *  that cannot be reached is the same circle drawn as a `1.5px` ring instead of
 *  a fill (Web15 W12), so the difference survives being looked at sideways. */
export function StatusDot({ state, size = SIZE.dot, hollow, style }: {
  /** One of the six states the frames colour, or a colour outright. */
  state: State | string;
  size?: number;
  hollow?: boolean;
  style?: React.CSSProperties;
}) {
  const colour = state in STATE_MARK ? stateColour(state as State) : state;
  return (
    <span style={{
      flex: 'none', width: size, height: size, borderRadius: size / 2, boxSizing: 'border-box',
      background: hollow ? 'transparent' : colour,
      border: hollow ? `1.5px solid ${colour}` : undefined,
      display: 'inline-block',
      ...style,
    }} />
  );
}

/** The same state as a character. Web12 W2's summary line is `? 1 asking · ■ 1
 *  stuck · ● 2 running · ○ 1 yours` at `500 12px` mono, each in its own colour —
 *  which is what keeps a board readable to an eye that does not separate red
 *  from green. */
export function StateMark({ state, label, size = 12, style }: {
  state: State;
  /** What follows the character: `1 stuck`. */
  label?: React.ReactNode;
  size?: number;
  style?: React.CSSProperties;
}) {
  return (
    <span style={{
      ...mono, fontSize: size, fontWeight: 500, color: stateColour(state), whiteSpace: 'nowrap', ...style,
    }}>
      {STATE_MARK[state]}{label == null ? null : <> {label}</>}
    </span>
  );
}

// ── 7 · executor badge ──────────────────────────────────────────────────────

/** Who is on a ticket, in a square you can read at 28 pt.
 *
 *  Web12 W2 puts it on every card and Web14 W10 draws the roster: a Coder is
 *  `</>` on indigo, a branch agent its initial on its own colour, the research
 *  assistant and the two members of the household are circles. A ticket nobody
 *  has picked up yet is the same square as a dashed outline, in the one pair
 *  whose light side is derived rather than drawn (`execLine`/`execInk`). The
 *  mark is always mono, 700, tightened by `letter-spacing:-.06em` so that
 *  `</>` fits — all three numbers are the frames' own. */
export function ExecutorBadge({ executor, size = SIZE.executor, style }: {
  executor: string;
  size?: number;
  style?: React.CSSProperties;
}) {
  const face: ExecutorFace = EXECUTORS[executor] ?? EXECUTORS.unassigned;
  const fill = face.fill ?? (executor === 'you' ? T.ink : T.s2);
  const ink = face.dashed ? T.execInk
    : face.fill ? ON_COLOUR
    : executor === 'you' ? T.bg : T.ink;
  return (
    <span style={{
      ...mono, flex: 'none', width: size, height: size, boxSizing: 'border-box',
      borderRadius: face.round ? size / 2 : RADIUS.mark,
      background: face.dashed ? 'transparent' : fill,
      border: face.dashed ? `1.5px dashed ${T.execLine}`
        : !face.fill && executor !== 'you' ? `1.5px solid ${T.line2}` : undefined,
      color: ink, display: 'flex', alignItems: 'center', justifyContent: 'center',
      fontSize: size * 0.39, fontWeight: 700, letterSpacing: '-.06em',
      ...style,
    }}>{face.mark}</span>
  );
}

/** A project's letter: `.dv-mono` — the letter in ink on the second surface,
 *  inside the 1px edge every surface wears. No colour: projects are told apart
 *  by name. */
export function Monogram({ name, index, size = SIZE.monogram, style }: {
  name: string;
  /** The project's place in the list being drawn. Kept for the callers; the
   *  monogram no longer changes with it. */
  index?: number | null;
  size?: number;
  style?: React.CSSProperties;
}) {
  return (
    <span style={{
      flex: 'none', width: size, height: size, borderRadius: Math.min(RADIUS.sm, Math.round(size * 0.3)),
      background: monogram(name, index), color: T.ink, border: `1px solid ${T.line}`,
      boxSizing: 'border-box',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      fontSize: Math.round(size * 0.45), fontWeight: 600,
      ...style,
    }}>{(name.trim()[0] ?? '?').toUpperCase()}</span>
  );
}

// ── 8 · counter ─────────────────────────────────────────────────────────────

/** One of the four numbers across the top of the Dashboard.
 *
 *  Web12 W1: `border-radius:14px; padding:14px 16px`, the number in mono at
 *  `500 32px/1` and its name 10 pt under it at `500 13px`. A counter that is at
 *  zero drops its tint and its colour and goes grey on `s1` — Web13 W3 is the
 *  same four tiles on a calm morning, and the difference between the two is
 *  this component's whole behaviour.
 *
 *  `ring` outlines the tile in its tone instead of washing it, which is how
 *  "2 agents nobody has heard from" is told apart from "2 things need you": the
 *  same colour, and not the same kind of fact. */
export function Counter({ value, label, tone, ring, onClick, style }: {
  value: number | string;
  label: React.ReactNode;
  /** What it is a count of. Ignored while the count is 0. */
  tone?: Tone;
  ring?: boolean;
  onClick?: () => void;
  style?: React.CSSProperties;
}) {
  const zero = value === 0 || value === '0';
  const t = tone && !zero ? toneColours(tone) : null;
  return (
    <Tap onClick={onClick} style={{
      flex: 1, minWidth: 0, boxSizing: 'border-box',
      borderRadius: RADIUS.tile, padding: '14px 16px',
      background: t && !ring ? t.bg : ring ? 'transparent' : T.s1,
      boxShadow: t && ring ? `0 0 0 1.5px ${t.fg}` : undefined,
      ...style,
    }}>
      <div style={{
        ...mono, fontSize: 32, lineHeight: 1, fontWeight: 500,
        color: t ? t.fg : zero ? T.ink3 : T.ink,
      }}>{value}</div>
      <div style={{
        fontSize: 13, fontWeight: 500, marginTop: 10, color: t ? t.fg : T.ink2,
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
      }}>{label}</div>
    </Tap>
  );
}

// ── 9 · section header ──────────────────────────────────────────────────────

/** What stands above a run of cards. The frames use three, and they mean
 *  different things:
 *
 *  `page` — one per screen: Web12 W1's `Overview` at `600 28px` with
 *  `letter-spacing:-.02em`, and a mono aside at the far end saying how much of
 *  the page below it is true (`4 projects · 7 agents`). Web15's pages draw the
 *  same head at `600 26px` with the aside beside the title in plain text, which
 *  is `note`.
 *
 *  `title` (Web12 W1 above Projects and Agents, 32 times across the frames) is
 *  a `600 15px` with a mono count or aside next to it, baseline-aligned.
 *
 *  `mark` is the smallest: a run of states in mono at `500 12px`, each in its
 *  own colour, which is what the board's summary line is made of. */
export function SectionHeader({
  title, count, note, right, kind = 'title', tone, lead, children, style,
}: {
  title: React.ReactNode;
  /** What stands before the title on a product's page: its monogram, 44 pt in
   *  Web12 W2 and 46 in Web14 W6, so that one product is one hue wherever it
   *  is named. Only a `page` head has one. */
  lead?: React.ReactNode;
  /** The mono number that follows the title. */
  count?: number | string | null;
  /** A plain aside beside it: `3 paired`. */
  note?: React.ReactNode;
  /** A mono aside pushed to the far end: `4 projects · 7 agents`. */
  right?: React.ReactNode;
  kind?: 'page' | 'title' | 'mark';
  /** Which state's colour a `mark`, or a `page`'s aside, takes. */
  tone?: Tone;
  /** Anything that belongs on the line itself: the tabs, a button. */
  children?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  const asideColour = tone ? toneColours(tone).fg : T.ink3;
  if (kind === 'mark') {
    return (
      <div style={{ ...mono, display: 'flex', gap: 14, fontSize: 12, fontWeight: 500, ...style }}>
        <span style={{ color: asideColour, whiteSpace: 'nowrap' }}>
          {title}{count == null ? null : ` ${count}`}
        </span>
        {children}
      </div>
    );
  }
  const big = kind === 'page';
  return (
    <div style={{
      display: 'flex', alignItems: big ? 'center' : 'baseline', gap: big ? 14 : 8, minWidth: 0, ...style,
    }}>
      {big ? lead : null}
      <span style={{
        fontSize: big ? 28 : 15, fontWeight: 600,
        letterSpacing: big ? '-.02em' : undefined, whiteSpace: 'nowrap',
      }}>{title}</span>
      {count != null && <span style={{ ...mono, fontSize: 12, color: T.ink3 }}>{count}</span>}
      {!!note && <span style={{ fontSize: big ? 13 : 12, color: T.ink3 }}>{note}</span>}
      {children}
      {!!right && (
        <span style={{
          ...mono, fontSize: 12, color: asideColour, marginLeft: 'auto',
          whiteSpace: 'nowrap', flex: 'none',
        }}>{right}</span>
      )}
    </div>
  );
}

// ── 10 · empty state ────────────────────────────────────────────────────────

/** A screen with nothing on it yet, which in this design is not an apology.
 *
 *  The desktop frames draw no empty screen — every one of them is a full day's
 *  work in progress — so the shape is the phone's, Mobile7 S6: the structure
 *  stays visible, and the middle is a sentence, a paragraph of `ink2` under it,
 *  one or two buttons, and a mono footnote saying what will *not* happen by
 *  itself. Left-aligned, not a mark in a circle. The type is the desktop's own
 *  (`600 28px`, the page head of Web12 W1), because the phone's 24 pt sentence
 *  set in a 900 pt column would be a caption. */
export function EmptyState({ title, body, actions, foot, style }: {
  title: React.ReactNode;
  body?: React.ReactNode;
  actions?: React.ReactNode;
  /** The mono line under the buttons. */
  foot?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  return (
    <div style={{
      flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', justifyContent: 'center',
      alignItems: 'flex-start', gap: 14, padding: '40px 32px', maxWidth: 560, ...style,
    }}>
      <div style={{ fontSize: 28, lineHeight: 1.2, fontWeight: 600, letterSpacing: '-.02em' }}>{title}</div>
      {!!body && <div style={{ fontSize: 15, lineHeight: 1.5, color: T.ink2 }}>{body}</div>}
      {!!actions && <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>{actions}</div>}
      {!!foot && <div style={{ ...mono, fontSize: 12, lineHeight: 1.5, color: T.ink3 }}>{foot}</div>}
    </div>
  );
}

// ── 11 · side panel ─────────────────────────────────────────────────────────

export interface PanelItem {
  key: string;
  label: string;
  /** A path out of `P`. */
  icon?: string;
  /** The amber number at the end of a row: one sign-in is expiring. */
  count?: number | string | null;
  /** The dot at the end instead: a machine cannot be reached. */
  dot?: State | null;
  /** Drawn as a ring rather than a fill, which is what unreachable is. */
  hollow?: boolean;
}

/** The column the machine pages are navigated by, and the shape every page with
 *  sections of its own takes.
 *
 *  Web15 W12, and the same in all eight of that group:
 *  `grid-template-columns:260px minmax(0,1fr); gap:40px`, the head a `600 24px`
 *  title with `letter-spacing:-.02em` over one grey `13px` line, and under it
 *  rows `height:40px; border-radius:10px; padding:0 12px; gap:10px` at
 *  `500 14px` — the selected one filled with `s2` in `ink`, the rest in `ink2`,
 *  each with a 17 pt glyph and, where there is something to say, a mono count
 *  or a dot at the far end. */
export function SidePanel({ title, note, items, value, onChange, style }: {
  title?: React.ReactNode;
  /** The one grey line under the title: `One machine is unreachable.` */
  note?: React.ReactNode;
  items: PanelItem[];
  value: string;
  onChange?: (key: string) => void;
  style?: React.CSSProperties;
}) {
  return (
    <nav style={{
      flex: 'none', width: SIZE.sidePanel, display: 'flex', flexDirection: 'column', gap: 2, ...style,
    }}>
      {!!title && (
        <div style={{
          fontSize: 24, fontWeight: 600, letterSpacing: '-.02em', margin: '0 0 4px 12px',
        }}>{title}</div>
      )}
      {!!note && <div style={{ fontSize: 13, color: T.ink3, margin: '0 0 14px 12px' }}>{note}</div>}
      {items.map((item) => {
        const on = item.key === value;
        return (
          <button
            key={item.key} type="button" aria-current={on ? 'page' : undefined}
            onClick={onChange && (() => onChange(item.key))}
            style={{
              display: 'flex', alignItems: 'center', gap: 10, width: '100%', boxSizing: 'border-box',
              height: SIZE.sideRow, padding: '0 12px', borderRadius: RADIUS.nav, border: 'none',
              background: on ? T.s2 : 'transparent', color: on ? T.ink : T.ink2,
              font: 'inherit', fontSize: 14, fontWeight: 500,
              cursor: onChange ? 'pointer' : 'default', textAlign: 'left',
            }}
          >
            {!!item.icon && <Icon path={item.icon} size={SIZE.rowIcon} color={on ? T.ink : T.ink2} />}
            <span style={{ flex: 1, whiteSpace: 'nowrap', fontSize: 14, fontWeight: 500 }}>{item.label}</span>
            {item.count != null && (
              <span style={{ ...mono, fontSize: 11, fontWeight: 500, color: T.amber }}>{item.count}</span>
            )}
            {!!item.dot && <StatusDot state={item.dot} hollow={item.hollow} />}
          </button>
        );
      })}
    </nav>
  );
}

// ── 12 · the top bar ────────────────────────────────────────────────────────

/** The bar every desktop screen hangs under, and the three parts that stand in
 *  it.
 *
 *  Web14 W6 and all eight frames of Web15 draw the same bar: `height:58px;
 *  border-bottom:1px solid var(--line); padding:0 20px; gap:14px`, opening on
 *  the wordmark in mono at `600 13px` with `margin-right:6px`. Web12 W1 and
 *  Web13 W3 — the first desktop pair — draw it one step earlier, at 56 pt and
 *  with the third place set as a word at the far end rather than as an item
 *  beside the other two; the thirteen later frames are the same bar with that
 *  third place promoted, and they are the ones `SIZE.topBar`, `SIZE.navItem`
 *  and `RADIUS.nav` were measured off. So this is the thirteen's bar, holding
 *  everything W1 and W3 hold.
 *
 *  The wordmark is drawn here rather than passed in, because there is no frame
 *  in which the bar does not open on it. */
export function TopBar({ children, style }: {
  children?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  return (
    <header style={{
      flex: 'none', boxSizing: 'border-box', height: SIZE.topBar, minWidth: 0,
      display: 'flex', alignItems: 'center', gap: 14, padding: '0 20px',
      borderBottom: `1px solid ${T.line}`, background: T.bg, color: T.ink,
      ...style,
    }}>
      <Wordmark />
      {children}
    </header>
  );
}

/** The mark: the turquoise Divan seal, the same file the top line, the tab
 *  and the home-screen icon show (`public/divan-seal.png`, cut out of the
 *  supplied artwork with its paper made transparent). It is artwork, not
 *  geometry, so it keeps its own ink in both themes; the turquoise reads on the
 *  light and the dark canvas alike. */
export function DivanMark({ size = SIZE.mark, style }: {
  size?: number;
  style?: React.CSSProperties;
}) {
  useBrand();
  // A brand pack's logo stands in for the seal (lib/brand.ts).
  return (
    <img src={brandLogo() ?? '/divan-seal.png'} width={size} height={size} alt="" aria-hidden="true"
      style={{ flex: 'none', display: 'block', ...style }} />
  );
}

/** …and the mark with the name beside it, which is what the bar opens on.
 *
 *  It used to be the word `divan` in 13 pt mono, which is the size of a caption:
 *  the product's own name was the smallest text on its own screen. So it is set
 *  the way a name is — 19 pt, the page-title weight, the page-title tracking —
 *  and the mark is sized to the cap height beside it rather than to the bar, so
 *  the two read as one object. Under 900 pt the word goes and the mark stays;
 *  the bar needs that room for the three places and the machine chip. */
export function Wordmark({ style }: { style?: React.CSSProperties }) {
  return (
    <span style={{
      flex: 'none', display: 'flex', alignItems: 'center', gap: 8, marginRight: 8,
      color: T.ink, ...style,
    }}>
      <DivanMark size={SIZE.logo} />
      <span className="dv-wordmark" style={{
        fontSize: 19, fontWeight: 600, letterSpacing: '-.02em', lineHeight: 1,
      }}>{brandShortName()}</span>
    </span>
  );
}

/** One of the three places, in the bar: `height:34px; border-radius:10px;
 *  padding:0 12px; gap:7px` at `500 14px` with a 17 pt glyph, the one you are
 *  in filled with `s2` in the primary ink and the other two in `ink3`. Web14 W6
 *  is Dashboard, Web15 W12 is Machine, and between them all three faces are
 *  drawn. */
export function NavItem({ label, icon, on, dot, onClick, title, style }: {
  label: React.ReactNode;
  /** A path out of `P`. */
  icon?: string;
  on?: boolean;
  /** Something in that place wants a person. The desktop frames draw no mark on
   *  a nav item — every one of them is a screen with the trouble in plain sight
   *  — so this is the phone's, Mobile1 V1, whose tab bar carries the same dot
   *  for the same reason: a panel is not always looking at the place the thing
   *  happened in. */
  dot?: State | null;
  onClick?: () => void;
  title?: string;
  style?: React.CSSProperties;
}) {
  const colour = on ? T.ink : T.ink3;
  return (
    <Tap onClick={onClick} title={title} current={on} style={{
      flex: 'none', boxSizing: 'border-box', height: SIZE.navItem, padding: '0 12px',
      borderRadius: RADIUS.nav, display: 'inline-flex', alignItems: 'center', gap: 7,
      fontSize: 14, fontWeight: 500, whiteSpace: 'nowrap',
      background: on ? T.s2 : 'transparent', color: colour,
      ...style,
    }}>
      {!!icon && <Icon path={icon} size={SIZE.rowIcon} color={colour} />}
      {label}
      {!!dot && <StatusDot state={dot} />}
    </Tap>
  );
}

/** The rule between the places and the project chips: `width:1px; height:22px`
 *  in `line2`, in every frame that draws both. */
export function BarDivider({ style }: { style?: React.CSSProperties }) {
  return <div style={{ flex: 'none', width: 1, height: 22, background: T.line2, ...style }} />;
}

/** What the far end of the bar says, as opposed to where it goes: Web15's
 *  `mini unreachable · 2h 14m · quota 64%`, drawn `height:30px;
 *  border-radius:9px; padding:0 12px; gap:8px` at `500 11.5px` mono — on `s1`
 *  in `ink2` when it is a fact, and washed in a tone when it is a state. */
export function BarChip({ label, tone, icon, onClick, title, style }: {
  label: React.ReactNode;
  tone?: Tone;
  /** A path out of `P`, drawn in front at the mono line's own size. */
  icon?: string;
  onClick?: () => void;
  title?: string;
  style?: React.CSSProperties;
}) {
  const t = tone ? toneColours(tone) : null;
  const colour = t ? t.fg : T.ink2;
  return (
    <Tap onClick={onClick} title={title} style={{
      ...mono, flex: 'none', boxSizing: 'border-box', height: SIZE.barChip, padding: '0 12px',
      borderRadius: RADIUS.well, display: 'inline-flex', alignItems: 'center', gap: 8,
      fontSize: 11.5, fontWeight: 500, whiteSpace: 'nowrap',
      background: t ? t.bg : T.s1, color: colour,
      ...style,
    }}>
      {!!icon && <Icon path={icon} size={14} color={colour} />}
      {label}
    </Tap>
  );
}

/** The clock at that end, which is the one thing in the bar that is neither a
 *  place nor a chip: Web12 W1's `Mon 28 Sep · 23:14` at `400 12px` mono in
 *  `ink3`, with nothing behind it. */
export function BarStamp({ children, style }: {
  children?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  return (
    <span style={{
      ...mono, flex: 'none', fontSize: 12, fontWeight: 400, color: T.ink3, whiteSpace: 'nowrap', ...style,
    }}>{children}</span>
  );
}

// ── 13 · note ───────────────────────────────────────────────────────────────

/** A block that says something about the whole page rather than about one card:
 *  that nothing needs anybody this morning, or that every agent is stopped until
 *  a window rolls over.
 *
 *  The desktop frames draw none — every one of them is a full day's work in
 *  progress — so the shape is the phone's, Mobile1 V3: washed in its own tone,
 *  a dot or a glyph, one sentence at `600 15px` in that tone, a line of `ink2`
 *  under it where there is one, and mono footnotes at the bottom. The type is
 *  the desktop's, and the corner and padding are a card's. */
export function Note({ tone = 'run', dot, icon, title, body, foot, style }: {
  tone?: Tone;
  /** The 7 pt circle in front of the title (Mobile1 V3), against a glyph. */
  dot?: boolean;
  icon?: string;
  title: React.ReactNode;
  body?: React.ReactNode;
  /** The mono lines under it: `9 finished today`, `resets 04:00`. */
  foot?: React.ReactNode[];
  style?: React.CSSProperties;
}) {
  const t = toneColours(tone);
  return (
    <div style={{
      background: t.bg, borderRadius: RADIUS.card, padding: '14px 16px',
      display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0, ...style,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
        {dot && <StatusDot state={t.fg} />}
        {!!icon && <Icon path={icon} size={SIZE.rowIcon} color={t.fg} />}
        <span style={{ fontSize: 15, fontWeight: 600, color: t.fg, minWidth: 0 }}>{title}</span>
      </div>
      {!!body && <div style={{ fontSize: 13.5, lineHeight: 1.45, color: T.ink2 }}>{body}</div>}
      {!!foot?.length && (
        <div style={{ ...mono, display: 'flex', gap: 14, fontSize: 11.5, color: T.ink3 }}>
          {foot.map((line, i) => <span key={i}>{line}</span>)}
        </div>
      )}
    </div>
  );
}

// ── 14 · the window a question opens in ─────────────────────────────────────

/** The chat session of Web12 W1: `width:350px; height:500px; border-radius:16px`
 *  on the first surface, ringed `inset 0 0 0 1px` in the amber of an agent that
 *  is asking, and `0 24px 60px` under it. A head that does not scroll, the
 *  conversation pushed to the bottom of what is left (`justify-content:flex-end`
 *  — a question with two lines in it sits above its answers, not above a void),
 *  and the composer held at the bottom.
 *
 *  It is a shape and not a conversation: what is in it is the screen's business,
 *  which is what keeps this part out of the chat entirely. */
export function Panel({ tone = 'amber', head, foot, width = SIZE.panel, height = SIZE.panelTall,
                        style, children }: {
  /** Which state's ring it wears. */
  tone?: Tone;
  head?: React.ReactNode;
  foot?: React.ReactNode;
  width?: number;
  height?: number;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}) {
  return (
    <section data-panel="" style={{
      width, height, boxSizing: 'border-box', flex: 'none',
      background: T.s1, borderRadius: RADIUS.card,
      boxShadow: `${outline(toneColours(tone).line)}, ${SHADOW.float}`,
      display: 'flex', flexDirection: 'column', overflow: 'hidden', ...style,
    }}>
      {head}
      {/* Pushed down by a margin rather than `justify-content: flex-end`: what
          that overflows goes off the top, where no scrollbar reaches it. */}
      <div data-panel-body="" style={{
        flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column',
        padding: 14, overflowY: 'auto',
      }}>
        <div style={{
          flex: 'none', marginTop: 'auto', display: 'flex', flexDirection: 'column', gap: 10,
        }}>{children}</div>
      </div>
      {foot}
    </section>
  );
}

/** Its head (Web12 W1): the square of whoever is talking, their name at
 *  `600 14px` with what they are doing beside it in their state's mono, the
 *  card and the clock under that at `400 10.5px` mono — and, at the far end, the
 *  two things you can do to a window without answering it. */
export function PanelHead({ lead, title, badge, tone = 'amber', note, grab, extra,
                            onMinimise, onClose }: {
  lead?: React.ReactNode;
  title: React.ReactNode;
  /** `asks you`, `your call`, `stopped`. */
  badge?: React.ReactNode;
  tone?: Tone;
  note?: React.ReactNode;
  /** The window can be picked up by its head, which is what the cursor says. */
  grab?: boolean;
  /** Anything else the window does to itself, drawn before the two characters
   *  every window has. */
  extra?: React.ReactNode;
  onMinimise?: () => void;
  onClose?: () => void;
}) {
  return (
    <header style={{
      flex: 'none', display: 'flex', alignItems: 'center', gap: 10,
      padding: '12px 14px', borderBottom: `1px solid ${T.line}`,
      cursor: grab ? 'grab' : undefined,
    }}>
      {lead}
      <div style={{ minWidth: 0, lineHeight: 1.25 }}>
        {/* The name gives way, not the badge and not the buttons: a long one
            used to run on under the two characters at the far end. */}
        <div style={{
          display: 'flex', alignItems: 'baseline', fontSize: 14, fontWeight: 600, whiteSpace: 'nowrap',
        }}>
          <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{title}</span>
          {!!badge && (
            <span style={{
              ...mono, flex: 'none', marginLeft: 6, fontSize: 11, fontWeight: 500,
              color: toneColours(tone).fg,
            }}>{badge}</span>
          )}
        </div>
        {!!note && (
          <div style={{
            ...mono, fontSize: 10.5, color: T.ink3,
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>{note}</div>
        )}
      </div>
      <span style={{ marginLeft: 'auto', display: 'flex', gap: 14, flex: 'none' }}>
        {extra}
        {!!onMinimise && <HeadButton label="–" title={tl('divanPutThisAway')} onClick={onMinimise} />}
        {!!onClose && <HeadButton label="×" title={tl('divanClose')} onClick={onClose} />}
      </span>
    </header>
  );
}

/** The two characters at the end of a panel's head, at the frame's own
 *  `500 15px` mono in the meta grey. */
export function HeadGlyph({ label, title, onClick }: {
  label: string; title: string; onClick: () => void;
}) {
  return <HeadButton label={label} title={title} onClick={onClick} />;
}

function HeadButton({ label, title, onClick }: { label: string; title: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} title={title} aria-label={title} style={{
      ...mono, background: 'transparent', border: 'none', padding: 0, cursor: 'pointer',
      fontSize: 15, fontWeight: 500, lineHeight: 1, color: T.ink3,
    }}>{label}</button>
  );
}

/** An inset block of what a worker is quoting: the figures behind its question,
 *  `border-radius:10px` on the page's own colour with mono at `400 11.5px/1.65`
 *  in `ink2` (Web12 W1's two panels both carry one). */
export function Quoted({ children, style }: {
  children?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  return (
    <div style={{
      ...mono, background: T.bg, borderRadius: RADIUS.quote, padding: '9px 11px',
      fontSize: 11.5, lineHeight: 1.65, color: T.ink2, whiteSpace: 'pre-wrap',
      overflowX: 'auto', ...style,
    }}>{children}</div>
  );
}

/** The box at the bottom of a panel: `height:40px; border-radius:20px` on the
 *  page's colour under a hairline ring, `400 13.5px`, its placeholder in the
 *  meta grey. A real field — what a session is for is answering it. Given
 *  `onSend`, the return key sends and so does a round send disc at the end of
 *  the row, the chat composer's own (`TicketChat.tsx`): the ink disc while
 *  there is something to send, the quiet fill and a disabled button while
 *  there is not. The frame drew the key alone, and on a phone there is no key
 *  to see (6 Dec 2026: a reply nobody could find how to send).
 *
 *  Nothing about it is ever faded or shut: an answer in flight is a moment, and
 *  a box that greyed itself for it would be a screen saying "you cannot type"
 *  about the one thing it is for. Whether a press lands while the last one is
 *  still out is the screen's business, and it says so in words. */
export function Composer({ placeholder, value, onChange, onSend, readOnly, style, after, pill }: {
  placeholder: string;
  value: string;
  onChange: (text: string) => void;
  onSend?: () => void;
  /** Somebody is dictating into it (`Dictation.locked`). */
  readOnly?: boolean;
  style?: React.CSSProperties;
  /** Drawn on the right of the box, inside its margin: the microphone
   *  (`components/Mic.tsx`). A box with nothing beside it is the bare field. */
  after?: React.ReactNode;
  /** The microphone and the button inside one round box, which is the field. */
  pill?: boolean;
}) {
  const margin = '0 12px 12px';
  const row = !!(after || onSend);
  const ready = !!value.trim();
  const field = (
    <input
      type="text" value={value} readOnly={readOnly} placeholder={placeholder} aria-label={placeholder}
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={(e) => {
        if (e.key !== 'Enter' || !onSend) return;
        e.preventDefault();
        onSend();
      }}
      style={{
        flex: row ? 1 : 'none', minWidth: 0, margin: row ? 0 : margin,
        height: pill ? 38 : SIZE.field, boxSizing: 'border-box',
        borderRadius: pill ? 0 : RADIUS.field, background: pill ? 'transparent' : T.bg, border: 'none',
        boxShadow: pill ? 'none' : `0 0 0 1px ${T.line}`, padding: pill ? 0 : '0 14px',
        fontFamily: 'inherit', fontSize: pill ? 14 : 13.5, color: T.ink, outline: 'none',
        ...(row ? null : style),
      }}
    />
  );
  if (!row) return field;
  return (
    <div style={{
      flex: 'none', margin, display: 'flex', alignItems: 'center', gap: pill ? 4 : 8,
      ...(pill ? { boxSizing: 'border-box', height: 40, padding: '0 4px 0 16px', borderRadius: 20, boxShadow: `inset 0 0 0 1px ${T.line2}` } : null),
      ...style,
    }}>
      {field}
      {after}
      {onSend && (
        <button
          type="button" onClick={onSend} disabled={!ready}
          title={tl('divanSend')} aria-label={tl('divanSend')} data-send={ready ? 'armed' : 'rest'}
          style={{
            width: pill ? 32 : SIZE.field, height: pill ? 32 : SIZE.field, borderRadius: (pill ? 32 : SIZE.field) / 2, flexShrink: 0,
            cursor: ready ? 'pointer' : 'default', border: 'none', padding: 0,
            background: ready ? T.ink : pill ? T.line2 : T.s2,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}
        >
          <Icon path={P.send} size={16} color={ready ? T.onInk : T.ink3} width={2.4} />
        </button>
      )}
    </div>
  );
}

// ── 15 · the dock ───────────────────────────────────────────────────────────

/** A session put away, or one whose window is open: `width:136px; height:44px;
 *  border-radius:12px`, the open ones filled with the ink and the rest on the
 *  second surface, each carrying the square of whoever is in it (Web12 W1's
 *  bottom right corner). */
export function DockTab({ lead, label, open, onClick, title }: {
  lead?: React.ReactNode;
  label: React.ReactNode;
  /** Its window is on screen. */
  open?: boolean;
  onClick?: () => void;
  title?: string;
}) {
  return (
    <Tap onClick={onClick} title={title} current={open} style={{
      flex: 'none', width: SIZE.tab, height: SIZE.tabTall, boxSizing: 'border-box',
      borderRadius: RADIUS.tab, background: open ? T.ink : T.s2, color: open ? T.bg : T.ink,
      boxShadow: SHADOW.pop, display: 'flex', alignItems: 'center', gap: 8, padding: '0 10px',
    }}>
      {lead}
      <span style={{
        flex: 1, minWidth: 0, fontSize: 13, fontWeight: 500,
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
      }}>{label}</span>
    </Tap>
  );
}

/** …and the `+1` at the end of them: how many more are waiting than there is
 *  room to name, at `500 12px` mono in a square the height of a tab. */
export function DockMore({ n, onClick, title }: { n: number; onClick?: () => void; title?: string }) {
  return (
    <Tap onClick={onClick} title={title} style={{
      ...mono, flex: 'none', width: SIZE.tabTall, height: SIZE.tabTall, boxSizing: 'border-box',
      borderRadius: RADIUS.tab, background: T.s2, color: T.ink2, boxShadow: SHADOW.pop,
      display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 12, fontWeight: 500,
    }}>+{n}</Tap>
  );
}

// ── 16 · the command bar ────────────────────────────────────────────────────

/** The bar across the bottom of every desktop frame: `width:420px;
 *  height:52px; border-radius:26px` on the second surface, a line around it and
 *  a long fall, the placeholder at `400 15px` in the meta grey, the key that
 *  opens it in mono at the far end, and a 36 pt round button after that.
 *
 *  It is a **field**, which is what the frame draws: a placeholder, a send
 *  button and a key that says the bar can be reached from the keyboard. What is
 *  typed into it is said — it is the one composer on the page that is not
 *  already in a conversation — so the return key and the arrow do the same
 *  thing, and the arrow is a button only while there is something to send — an
 *  empty composer's send is not faded, it is simply not a button, which is the
 *  same thing said without a colour nobody can read. It says it in colour too,
 *  and in the panel's own way: a send that would send is the accent disc the
 *  chat's composer has always used — the same 36 pt circle, the same fill, a
 *  white glyph on it — and at rest it is the hairline fill the frame draws. One
 *  send button in the product, in two places.
 *
 *  One deviation from the frame, and it is the palette's own rule: the artboard
 *  draws the glyph in the *page* colour on that hairline fill — an empty
 *  composer whose send is not available yet — which composites to 2.2:1 in the
 *  dark and 1.6:1 in the light. Nothing in this panel is drawn at a weight that
 *  cannot be read, so the arrow takes the primary ink on the same fill. */
export function CommandBar({ placeholder, shortcut = '⌘K', value, onChange, onSend, field, style, after }: {
  placeholder: string;
  shortcut?: string;
  value?: string;
  /** Given, the bar is the field it looks like; left out — the gallery, a
   *  frame — it is the same box with its placeholder drawn in it. */
  onChange?: (text: string) => void;
  onSend?: () => void;
  field?: React.Ref<HTMLInputElement>;
  style?: React.CSSProperties;
  /** Drawn just before the send disc: the microphone (`components/Mic.tsx`). */
  after?: React.ReactNode;
}) {
  const text = value ?? '';
  const ready = !!text.trim() && !!onSend;
  return (
    <div style={{
      width: SIZE.bar, height: SIZE.barTall, boxSizing: 'border-box',
      borderRadius: RADIUS.bar, background: T.s2,
      boxShadow: `0 0 0 1px ${T.line2}, 0 14px 36px ${T.sh}`,
      display: 'flex', alignItems: 'center', gap: 10, padding: '0 8px 0 20px', ...style,
    }}>
      {onChange ? (
        <input
          ref={field} type="text" value={text} placeholder={placeholder} aria-label={placeholder}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || !ready) return;
            e.preventDefault();
            onSend!();
          }}
          style={{
            flex: 1, minWidth: 0, background: 'transparent', border: 'none', outline: 'none',
            fontFamily: 'inherit', fontSize: 15, color: T.ink,
          }}
        />
      ) : (
        <span style={{
          flex: 1, minWidth: 0, fontSize: 15, color: T.ink3,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>{placeholder}</span>
      )}
      <span style={{ ...mono, fontSize: 11, color: T.ink3, flex: 'none' }}>{shortcut}</span>
      {after}
      <Tap
        onClick={ready ? onSend : undefined} title={ready ? tl('divanSend') : undefined}
        style={{
          flex: 'none', width: SIZE.send, height: SIZE.send, borderRadius: SIZE.send / 2,
          background: ready ? T.ink : T.line2, color: ready ? T.onInk : T.ink,
          display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, fontWeight: 600,
        }}
      >↑</Tap>
    </div>
  );
}

// ── 17 · the word in a card's corner ────────────────────────────────────────

/** The worst true thing about a product, in the corner of its card: `500 11px`
 *  mono on its own wash, `padding:4px 8px; border-radius:7px` (Web12 W1, where
 *  four project cards carry one each).
 *
 *  The mark in front of it is what carries the state when the colour does not,
 *  which is why it is part of the tag and not decoration on it. */
export function Tag({ mark, label, tone = 'ink3', style }: {
  mark?: string;
  label: React.ReactNode;
  tone?: Tone;
  style?: React.CSSProperties;
}) {
  const t = toneColours(tone);
  return (
    <span style={{
      ...mono, flex: 'none', fontSize: 11, fontWeight: 500, whiteSpace: 'nowrap',
      color: t.fg, background: t.bg, padding: '4px 8px', borderRadius: RADIUS.chip, ...style,
    }}>{mark ? `${mark} ` : ''}{label}</span>
  );
}

// ── 18 · a line of the agent roster ─────────────────────────────────────────

/** Who is on what, where — one line of Web12 W1's right-hand column:
 *  `grid-template-columns:14px 52px 18px minmax(0,1fr); gap:8px; padding:7px 0`
 *  over a hairline, the state's character at `700 12px` mono in its own colour,
 *  the kind of worker at `500 11.5px` mono, the product's monogram at 18 pt and
 *  what it is doing in `ink2`.
 *
 *  Four columns rather than a sentence, so that the eye reads down them: five
 *  agents on four products is a table, and a table read sideways is five
 *  sentences. */
export function RosterRow({ mark, tone = 'run', who, lead, text, first, onClick, title }: {
  mark: string;
  tone?: Tone;
  /** `Coder`, `Branch`, `Research`. */
  who: React.ReactNode;
  /** The product's monogram. */
  lead?: React.ReactNode;
  text: React.ReactNode;
  /** The first row of the roster has no line above it. */
  first?: boolean;
  onClick?: () => void;
  title?: string;
}) {
  return (
    <Tap onClick={onClick} title={title} style={{
      display: 'grid', gridTemplateColumns: '14px 52px 18px minmax(0,1fr)', gap: 8,
      alignItems: 'center', padding: '7px 0', width: '100%', boxSizing: 'border-box',
      borderTop: first ? undefined : `1px solid ${T.line}`, color: T.ink,
    }}>
      <span style={{ ...mono, fontSize: 12, fontWeight: 700, color: toneColours(tone).fg }}>{mark}</span>
      <span style={{ ...mono, fontSize: 11.5, fontWeight: 500, whiteSpace: 'nowrap' }}>{who}</span>
      {lead ?? <span />}
      <span style={{
        fontSize: 12.5, color: T.ink2, minWidth: 0,
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
      }}>{text}</span>
    </Tap>
  );
}

// ── 19 · the numbers under a name ───────────────────────────────────────────

/** Two or three figures in three fixed slots: a branch card's own numbers
 *  (Web14 W6) and the same block again across the top of that branch's page
 *  (Web14 W7), where it sits against the title.
 *
 *  `grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px`, each figure a
 *  `500 17px` mono number tightened by `-.01em` over a `400 10.5px` mono label
 *  in `ink3`. The slots stay fixed at three: a branch with two numbers leaves
 *  the third empty, which is the frames' own arrangement and the reason a card
 *  with fewer figures still reads as complete rather than broken. A figure can
 *  carry a state — Web14 W7's `212/214 tests` is red — and takes the ordinary
 *  ink where it carries none. */
export function Figures({ figures, slots = 3, style }: {
  figures: { value: React.ReactNode; label: string; tone?: Tone }[];
  slots?: number;
  style?: React.CSSProperties;
}) {
  return (
    <div style={{
      display: 'grid', gridTemplateColumns: `repeat(${slots}, minmax(0, 1fr))`, gap: 8, ...style,
    }}>
      {Array.from({ length: Math.max(slots, figures.length) }, (_, i) => figures[i]).map((f, i) => (
        <div key={i} style={{ minWidth: 0 }}>
          {!!f && (
            <>
              <div style={{
                ...mono, fontSize: 17, fontWeight: 500, letterSpacing: '-.01em',
                whiteSpace: 'nowrap', color: f.tone ? toneColours(f.tone).fg : T.ink,
              }}>{f.value}</div>
              <div style={{
                ...mono, fontSize: 10.5, color: T.ink3, marginTop: 2, whiteSpace: 'nowrap',
              }}>{f.label}</div>
            </>
          )}
        </div>
      ))}
    </div>
  );
}

// ── 20 · a line with a clock in front of it ─────────────────────────────────

/** What happened, and when. Web14 W6 draws two lists of them down its right-hand
 *  side — the conversations filed under a product, and what its agents did — as
 *  `grid-template-columns:62px 1fr; gap:8px` with the moment in mono at
 *  `400 11px/19px` in `ink3` and the line beside it at `400 13.5px/1.4` in
 *  `ink2`. Web14 W8's live log is the same row one step tighter (`44px`, mono
 *  throughout at `12px/1.6`), which is `code`.
 *
 *  A line can carry a state — that log's red timeout, the amber of a sentence a
 *  person said — and takes the reading grey where it carries none. */
export function StampRow({ at, text, tone, code, style }: {
  at: React.ReactNode;
  text: React.ReactNode;
  tone?: Tone | null;
  /** The tighter, all-mono row of a live log. */
  code?: boolean;
  style?: React.CSSProperties;
}) {
  return (
    <div style={{
      display: 'grid', gridTemplateColumns: `${code ? 44 : 62}px minmax(0, 1fr)`, gap: 8,
      ...style,
    }}>
      <span style={{
        ...mono, fontSize: code ? 12 : 11, lineHeight: code ? 1.6 : '19px', color: T.ink3,
        whiteSpace: 'nowrap',
      }}>{at}</span>
      <span style={{
        ...(code ? mono : null), fontSize: code ? 12 : 13.5, lineHeight: code ? 1.6 : 1.4,
        color: tone ? toneColours(tone).fg : T.ink2, minWidth: 0, overflowWrap: 'anywhere',
      }}>{text}</span>
    </div>
  );
}

// ── 21 · a field of a details panel ────────────────────────────────────────

/** One row of the panel down the right of Web14 W8: what it is at `400 12.5px`
 *  in `ink3` against what it says at `500 13.5px`, on
 *  `grid-template-columns:110px minmax(0,1fr); gap:10px; padding:10px 0` over a
 *  hairline. `lead` is what the frame puts in front of a value that has a face —
 *  the executor's square, the creator's circle — and `note` the quieter half of
 *  a value: `Divan` *from your chat*, `4 min ago` *by Coder*. */
export function FieldRow({ label, value, lead, note, first, onClick, title, style }: {
  label: React.ReactNode;
  value: React.ReactNode;
  lead?: React.ReactNode;
  note?: React.ReactNode;
  /** The first row of the panel has no line above it. */
  first?: boolean;
  /** A row that is also how that field is changed. The frames draw no
   *  difference for it — a row is a row — so what says it is pressable is the
   *  cursor and the fact that it answers to a keyboard. */
  onClick?: () => void;
  title?: string;
  style?: React.CSSProperties;
}) {
  const Row: any = onClick ? 'button' : 'div';
  return (
    <Row
      {...(onClick ? { type: 'button', onClick, title } : {})}
      style={{
      display: 'grid', gridTemplateColumns: '110px minmax(0, 1fr)', gap: 10, alignItems: 'center',
      padding: '10px 0', borderTop: first ? undefined : `1px solid ${T.line}`, minWidth: 0,
      ...(onClick ? {
        width: '100%', background: 'transparent', border: 'none', font: 'inherit',
        textAlign: 'left' as const, cursor: 'pointer',
      } : {}),
      ...style,
    }}>
      <span style={{ fontSize: 12.5, color: T.ink3 }}>{label}</span>
      <span style={{
        display: 'flex', alignItems: 'center', gap: 8, minWidth: 0,
        fontSize: 13.5, fontWeight: 500, whiteSpace: 'nowrap', overflow: 'hidden',
      }}>
        {lead}
        <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{value}</span>
        {!!note && <span style={{ fontSize: 12, fontWeight: 400, color: T.ink3 }}>{note}</span>}
      </span>
    </Row>
  );
}

// ── 22 · a card being written into ─────────────────────────────────────────

/** The field of a card that is being typed rather than read: Web14 W9's new
 *  ticket, written in place at the top of Ice Box.
 *
 *  It has no box of its own — the card around it is the box — so this is a field
 *  with no chrome at all: the page's own surface behind it, the type the card
 *  would have set that line in, and the caret in the amber the frame draws it in.
 *  A composer inside a panel is a different thing and is `Composer`; this one is
 *  a line of a card.
 *
 *  `lines` makes it the block of sentences under the title, at the fixed height
 *  the frame gives that block (`height:60px`) so the card does not grow under the
 *  cursor. */
export function Write({
  value, onChange, onKeyDown, placeholder, lines = 1, autoFocus, secret, label, style,
}: {
  value: string;
  onChange: (value: string) => void;
  onKeyDown?: (e: React.KeyboardEvent) => void;
  placeholder?: string;
  lines?: number;
  autoFocus?: boolean;
  /** A value that must not be readable over a shoulder — a device token. The
   *  field is the same field; the browser is the one that draws the dots. */
  secret?: boolean;
  /** What it is, for a reader who cannot see the card it is in. */
  label?: string;
  style?: React.CSSProperties;
}) {
  const common = {
    value,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => onChange(e.target.value),
    onKeyDown,
    placeholder,
    autoFocus,
    'aria-label': label,
    style: {
      width: '100%', boxSizing: 'border-box' as const, background: 'transparent',
      border: 'none', outline: 'none', padding: 0, margin: 0,
      color: T.ink, caretColor: T.amber, font: 'inherit', resize: 'none' as const,
      ...style,
    },
  };
  return lines > 1
    ? <textarea {...common} rows={lines} spellCheck={false} />
    : <input {...common} type={secret ? 'password' : 'text'} autoComplete="off" spellCheck={false} />;
}

// ── 23 · a table ────────────────────────────────────────────────────────────

/** One column of it: what the head calls it, and the track it takes. */
export interface Column {
  /** Empty for the two columns that have no name — the glyph at the start of a
   *  row, and the buttons at the end. */
  label?: string;
  /** A CSS grid track, in the frames' own numbers: `34px`,
   *  `minmax(0, 1.4fr)`. */
  width: string;
}

export interface TableRow {
  key: string;
  /** One per column, in the head's order. */
  cells: React.ReactNode[];
  /** The row washed in a state, which is what Web15 W12 does to the machine
   *  that cannot be reached. */
  tone?: Tone;
  wash?: boolean;
  title?: string;
  onClick?: () => void;
}

/** The shape three of the Machine pages are: the machines of Web15 W12, the
 *  executors of W13 and the sign-ins of W16, which are one construction drawn
 *  three times.
 *
 *  A card with a grid in it. The head is the column names in mono at `400 11px`
 *  in `ink3` on `padding:10px 18px`, each row `padding:13px 18px` over a
 *  hairline, and every cell of every row on the same track as the name above it
 *  — `gap:14px` throughout. The eye reads down a column, which is the whole
 *  reason a table is a table and not a list of sentences.
 *
 *  A table with nothing in it draws its head and says so underneath, rather
 *  than drawing an empty card: the columns are what the page is about, and they
 *  are true before anything has answered. */
export function Table({ columns, rows, empty, style }: {
  columns: Column[];
  rows: TableRow[];
  /** What stands where the rows would be, with nothing to put in them. */
  empty?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  const grid: React.CSSProperties = {
    display: 'grid',
    gridTemplateColumns: columns.map((c) => c.width).join(' '),
    gap: 14,
    minWidth: 0,
  };
  return (
    <Card inset={false} style={style}>
      <div style={{ ...grid, ...mono, padding: '10px 18px', fontSize: 11, color: T.ink3 }}>
        {columns.map((c, i) => <span key={i} style={{ minWidth: 0 }}>{c.label ?? ''}</span>)}
      </div>
      {rows.map((row) => (
        <div key={row.key}
          role={row.onClick ? 'button' : undefined}
          tabIndex={row.onClick ? 0 : undefined}
          title={row.title}
          onClick={row.onClick && ((e) => {
            const hit = (e.target as { closest?: (s: string) => unknown } | null)?.closest?.(
              'button, a, input, select, textarea, [role="button"]',
            );
            if (hit && hit !== e.currentTarget) return;
            e.stopPropagation();
            row.onClick!();
          })}
          onKeyDown={row.onClick && ((e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); row.onClick!(); }
          })}
          className={row.wash && row.tone ? 'dv-tinted' : undefined} style={{
          ...grid, alignItems: 'center', padding: '13px 18px', width: '100%',
          boxSizing: 'border-box', color: T.ink,
          borderTop: `1px solid ${T.line}`,
          background: row.wash && row.tone ? toneColours(row.tone).bg : 'transparent',
          cursor: row.onClick ? 'pointer' : undefined,
        }}>
          {row.cells.map((cell, i) => (
            <span key={i} style={{ minWidth: 0, display: 'flex', alignItems: 'center', gap: 8 }}>
              {cell}
            </span>
          ))}
        </div>
      ))}
      {!rows.length && !!empty && (
        <div style={{
          padding: '14px 18px', borderTop: `1px solid ${T.line}`,
          fontSize: 13.5, lineHeight: 1.5, color: T.ink2,
        }}>{empty}</div>
      )}
    </Card>
  );
}

/** The mono cell a table says a figure in: a last contact, a count, a share of
 *  a plan. Grey unless something is wrong with it, which is the one thing a
 *  column of numbers has to be able to say. */
export function Cell({ text, tone, style }: {
  text: React.ReactNode;
  tone?: Tone;
  style?: React.CSSProperties;
}) {
  return (
    <span style={{
      ...mono, fontSize: 12.5, fontWeight: tone && tone !== 'ink3' ? 500 : 400,
      color: tone ? toneColours(tone).fg : T.ink2,
      whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0,
      ...style,
    }}>{text}</span>
  );
}

/** What a table puts in its first column: a name in `600 14px` over one grey
 *  line at `12px`, which is the same two lines `Row` sets and the reason a
 *  table row and a list row read as the same thing at two widths. */
export function NameCell({ title, note, mark, style }: {
  title: React.ReactNode;
  note?: React.ReactNode;
  /** A name set in mono: a machine's. */
  mark?: boolean;
  style?: React.CSSProperties;
}) {
  return (
    <span style={{ minWidth: 0, display: 'block', ...style }}>
      <span style={{
        ...(mark ? mono : null), display: 'block', fontSize: 14, fontWeight: 600,
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
      }}>{title}</span>
      {!!note && (
        <span style={{
          display: 'block', fontSize: 12, color: T.ink3, marginTop: 2,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>{note}</span>
      )}
    </span>
  );
}

// ── 24 · a slider ───────────────────────────────────────────────────────────

/** The one control in the frames that is neither a button nor a field: the
 *  thresholds of Web15 W11.
 *
 *  A `500 15px` label with the value in mono at `600 15px` at the far end, over
 *  a `6px` track of `s2` filled to the value in `ink`, with an `18px` knob
 *  standing on it at `0 0 0 1px var(--line2), 0 2px 6px var(--sh)`. Drawn
 *  rather than set on an `<input type="range">`, because every pixel of that
 *  arrangement is a browser-specific pseudo-element and a design system that
 *  cannot say what its own control looks like is not one.
 *
 *  It is a slider to the keyboard and to a reader as well as to a mouse: arrow
 *  keys move it by one step, Home and End take it to either end, and what it is
 *  and where it stands are on the element (`role`, `aria-valuenow`,
 *  `aria-valuetext`). A disabled one is drawn the same and says why in its own
 *  label — a value that cannot be moved is still a value worth reading. */
export function Slider({ label, value, onChange, step = 0.01, format, note, style }: {
  label: React.ReactNode;
  /** Between 0 and 1. */
  value: number;
  /** Absent for a value that is stated rather than set. */
  onChange?: (value: number) => void;
  step?: number;
  /** How the number is said: `20%`. */
  format: (value: number) => string;
  /** The grey line under the track, where there is something to say about what
   *  this one does. */
  note?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  const at = Math.min(1, Math.max(0, value));
  const move = (next: number) => onChange?.(Math.min(1, Math.max(0, next)));
  const fromPointer = (e: React.PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    if (!box.width) return;
    move(Math.round(((e.clientX - box.left) / box.width) / step) * step);
  };
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12, ...style }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 10 }}>
        <span style={{ fontSize: 15, fontWeight: 500, minWidth: 0 }}>{label}</span>
        <span style={{ ...mono, marginLeft: 'auto', fontSize: 15, fontWeight: 600 }}>
          {format(at)}
        </span>
      </div>
      <div
        role="slider" tabIndex={onChange ? 0 : -1}
        aria-label={typeof label === 'string' ? label : undefined}
        aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={Math.round(at * 100)} aria-valuetext={format(at)}
        aria-disabled={onChange ? undefined : true}
        onPointerDown={onChange && ((e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          fromPointer(e);
        })}
        onPointerMove={onChange && ((e) => { if (e.buttons) fromPointer(e); })}
        onKeyDown={onChange && ((e) => {
          const by = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? step
            : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -step : 0;
          if (by) { e.preventDefault(); move(at + by); }
          else if (e.key === 'Home') { e.preventDefault(); move(0); }
          else if (e.key === 'End') { e.preventDefault(); move(1); }
        })}
        style={{
          position: 'relative', height: 6, borderRadius: 3, background: T.s2,
          cursor: onChange ? 'pointer' : 'default', touchAction: 'none',
        }}
      >
        <div style={{
          position: 'absolute', left: 0, top: 0, bottom: 0, width: `${at * 100}%`,
          background: T.ink, borderRadius: 3,
        }} />
        <div style={{
          position: 'absolute', left: `calc(${at * 100}% - 9px)`, top: -6,
          width: 18, height: 18, borderRadius: 9, background: T.s1,
          boxShadow: `${outline(T.line2)}, 0 2px 6px ${T.sh}`,
        }} />
      </div>
      {!!note && <div style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3 }}>{note}</div>}
    </div>
  );
}

// ── 25 · a choice of two or three ───────────────────────────────────────────

/** What a setting is answered with in Web15 W18: a track of `s2` at
 *  `border-radius:10px; padding:3px` holding options `height:30px; padding:0
 *  14px; border-radius:8px` at `500 13px`, the chosen one lifted out of it —
 *  `s1` with `0 1px 2px var(--sh)` under it — and the rest in `ink2`.
 *
 *  `Tabs` is the same construction the other way up, on the page rather than on
 *  a card, and it names a place you go to. This names an answer you give, so it
 *  is a group of radio buttons to anything that is not looking at it. */
export function Choice<T extends string>({ value, options, onChange, label, style }: {
  value: T;
  options: { key: T; label: string }[];
  onChange?: (value: T) => void;
  /** What the group is, for a reader who cannot see the row it is in. */
  label?: string;
  style?: React.CSSProperties;
}) {
  return (
    <span role="radiogroup" aria-label={label} style={{
      flex: 'none', display: 'flex', background: T.s2, borderRadius: RADIUS.nav, padding: 3, ...style,
    }}>
      {options.map((o) => {
        const on = o.key === value;
        return (
          <button
            key={o.key} type="button" role="radio" aria-checked={on}
            onClick={onChange && (() => onChange(o.key))}
            style={{
              height: 30, padding: '0 14px', borderRadius: RADIUS.mark, border: 'none',
              display: 'flex', alignItems: 'center', whiteSpace: 'nowrap',
              font: 'inherit', fontSize: 13, fontWeight: 500,
              background: on ? T.s1 : 'transparent', color: on ? T.ink : T.ink2,
              boxShadow: on ? SHADOW.lift : undefined,
              cursor: onChange ? 'pointer' : 'default',
            }}
          >{o.label}</button>
        );
      })}
    </span>
  );
}

// ── 26 · a choice of many ───────────────────────────────────────────────────

/** `Choice` is two or three answers side by side. A model, a folder or a
 *  language is one of ten or of a hundred, and laid out the same way it is a
 *  page of rows to read before the one that is already right — which is what
 *  Settings was (26 Nov 2026: "I cannot find the thing I came for").
 *
 *  So this is the browser's own list, the control everybody already knows how
 *  to work with a mouse or without one, dressed as `Choice`'s track so that the
 *  two sit in one column of Web15 W18's rows: `s2` at `border-radius:10px`,
 *  `36px` high — the track's own height — at `500 13px`, with the chevron the
 *  frames end an opening row on. */
export function Select<T extends string>({ value, options, onChange, label, disabled, width = 260, style }: {
  value: T;
  options: { key: T; label: string }[];
  onChange?: (value: T) => void;
  /** What is being chosen, for a reader who cannot see the row it is in. */
  label?: string;
  disabled?: boolean;
  /** As wide as this and no wider: a folder's path is cut, not the row. */
  width?: number;
  style?: React.CSSProperties;
}) {
  return (
    <span style={{ position: 'relative', flex: 'none', display: 'flex', maxWidth: '100%', ...style }}>
      <select
        aria-label={label} value={value} disabled={disabled}
        onChange={(e) => onChange?.(e.target.value as T)}
        style={{
          appearance: 'none', WebkitAppearance: 'none', width, maxWidth: '100%', height: 36,
          padding: '0 34px 0 14px', border: 'none', borderRadius: RADIUS.nav,
          background: T.s2, color: T.ink, font: 'inherit', fontSize: 13, fontWeight: 500,
          textOverflow: 'ellipsis', cursor: disabled ? 'default' : 'pointer',
        }}
      >
        {options.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
      </select>
      <span style={{
        position: 'absolute', right: 11, top: 0, bottom: 0, display: 'flex', alignItems: 'center',
        pointerEvents: 'none',
      }}>
        <Icon path={P.chevronDown} size={14} color={T.ink3} />
      </span>
    </span>
  );
}
