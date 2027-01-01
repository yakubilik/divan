/** The Dashboard's own blocks, out of the design system's parts and nothing
 *  else.
 *
 *  What each of them *says* is decided in `src/dashboard.ts`, where a check can
 *  reach it without a phone; this is the drawing of it. Every shape here was
 *  measured off `design/divan/frames/01-mobile1-*.html` (V1 the busy top, V2 the
 *  project cards and the agent roster, V3 the calm morning) and
 *  `05-mobile5-*.html` (S1 a machine unreachable, S2 out of quota), and the
 *  frame each one came from is named above it.
 *
 *  Colour never comes from here: a tone is asked of the token table through
 *  `toneColours`, and the parts these are built out of (`components/divan`)
 *  bring their own. The one rule that survives every state: a figure with no
 *  source is not drawn. There is no placeholder in this file. */
import React from 'react';
import { Pressable, View, type StyleProp, type ViewStyle } from 'react-native';
import { Icon } from './icon';
import { Text } from './text';
import { Monogram, StatusDot, Tap } from './divan';
import { AgentOrb } from './orb';
import { em, RADIUS, toneColours, useTokens, type State, type Tone } from '../theme';
import { orbOfCount } from '../orb';

// ── 1 · a block that explains itself ────────────────────────────────────────

/** The one block on the screen that is a sentence rather than a number: the
 *  calm morning (Mobile1 V3, on `runBg`: a dot, one line in 15 pt semibold, and
 *  a mono line under it) and the quota running out (Mobile5 S2, on `redBg`: a
 *  glyph, the same 15 pt line, a 13.5 paragraph, and a mono footer).
 *
 *  Same block, two tones, because they are the same kind of thing — the screen
 *  saying in words what it would otherwise be leaving a person to infer from an
 *  absence. */
export function Note({ tone, icon, dot, title, body, foot, style }: {
  tone: Tone;
  icon?: string;
  /** A dot instead of a glyph, which is what the calm state uses. */
  dot?: boolean;
  title: string;
  body?: string;
  /** The mono line or lines at the foot. */
  foot?: React.ReactNode;
  style?: StyleProp<ViewStyle>;
}) {
  const t = useTokens();
  const col = toneColours(t, tone);
  return (
    <View style={[{ backgroundColor: col.bg, borderRadius: RADIUS.card,
                    padding: 14, paddingHorizontal: 16, gap: 10 }, style]}>
      {/* The calm block's sentence is ordinary ink with a green dot in front of
          it; the paused one's is in its own red, behind a glyph. The frames draw
          the difference and it is the right one — one of them is good news. */}
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
        {dot ? <StatusDot state={col.fg} size={8} />
             : !!icon && <Icon name={icon} size={18} color={col.fg} />}
        <Text style={{ flex: 1, fontSize: 15, fontWeight: '600', color: dot ? t.ink : col.fg }}>{title}</Text>
      </View>
      {!!body && <Text style={{ fontSize: 13.5, lineHeight: 13.5 * 1.45, color: t.ink }}>{body}</Text>}
      {!!foot && <View style={{ flexDirection: 'row', alignItems: 'center', gap: 14 }}>{foot}</View>}
    </View>
  );
}

/** One mono word of a `Note`'s footer: `used 100%`, `resets 04:00`, `14
 *  finished today`. Mobile5 S2 sets a `Quota ›` at the far end of the same row;
 *  that leads into the Machine place, which nothing on the Dashboard may do, so
 *  it is not here. */
export function NoteFoot({ text }: { text: string }) {
  const t = useTokens();
  return (
    <Text mono numberOfLines={1} style={{ fontSize: 12, fontWeight: '500', color: t.ink2 }}>{text}</Text>
  );
}

// ── 2 · the Dashboard of HANDOVER §4.1 (DashboardPhone) ─────────────────────

/** `Good evening.` at 38/40, and the one counted line under it. */
export function Greeting({ hello, said }: {
  hello: string;
  said: { key: string; text: string; n: number }[];
}) {
  const t = useTokens();
  return (
    <View style={{ marginTop: 16, gap: 10 }}>
      <Text accessibilityRole="header"
        style={{ fontSize: 38, lineHeight: 40, fontWeight: '500', letterSpacing: em(38, -0.04), color: t.ink }}>
        {hello}
      </Text>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', columnGap: 14, rowGap: 6 }}>
        {said.map((s) => (
          <View key={s.key} style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
            {/* One agent at work is `working`; several at once, `weaving`. */}
            {s.key === 'working' && s.n > 0 && <AgentOrb state={orbOfCount(s.n)} label={s.text} />}
            {s.key === 'stuck' && s.n > 0 && <StatusDot state="stuck" size={7} />}
            <Text style={{ fontSize: 14, lineHeight: 22, color: t.ink2 }}>{s.text}</Text>
          </View>
        ))}
      </View>
    </View>
  );
}

/** One thing waiting (`dv-wait`): the product, how long, the question, and the
 *  answers as buttons — the first amber, the one the worker proposed. */
export function WaitCard({ project, index, age, question, word, tone, actions, note, noteTone }: {
  project: string; index: number | null; age: string | null; question: string;
  word: string; tone: Tone;
  actions: { label: string; face: 'amber' | 'ink' | 'outline' | 'ghost'; onPress?: () => void }[];
  note?: string | null; noteTone?: Tone;
}) {
  const t = useTokens();
  const c = toneColours(t, tone);
  return (
    <View style={{ backgroundColor: t.s1, borderRadius: RADIUS.md, borderWidth: 1, borderColor: t.line,
                   padding: 14, paddingBottom: 12, gap: 8 }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
        <Monogram name={project} index={index} size={20} />
        <Text numberOfLines={1} style={{ flex: 1, fontSize: 12.5, fontWeight: '500', color: t.ink2 }}>{project}</Text>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, height: 22, paddingHorizontal: 8,
                       borderRadius: RADIUS.pill, backgroundColor: c.bg }}>
          <StatusDot state={tone === 'red' ? 'stuck' : tone === 'amber' ? 'asking' : 'quiet'} size={7} />
          <Text style={{ fontSize: 11.5, fontWeight: '500', color: c.fg }}>{word}</Text>
        </View>
        {!!age && <Text mono style={{ fontSize: 11.5, color: t.ink3 }}>{age}</Text>}
      </View>
      <Text style={{ fontSize: 14, lineHeight: 20, fontWeight: '500', color: t.ink }}>{question}</Text>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6 }}>
        {actions.map((a) => {
          const bg = a.face === 'amber' ? t.amber : a.face === 'ink' ? t.ink : a.face === 'outline' ? t.s2 : 'transparent';
          const fg = a.face === 'amber' ? t.onAmber : a.face === 'ink' ? t.onInk : a.face === 'ghost' ? t.ink2 : t.ink;
          return (
            <Pressable key={a.label} accessibilityRole="button" onPress={a.onPress}
              style={{ minHeight: 44, justifyContent: 'center' }}>
              <View style={{ height: 36, paddingHorizontal: 12, borderRadius: RADIUS.pill, justifyContent: 'center',
                             backgroundColor: bg, borderWidth: a.face === 'outline' ? 1 : 0, borderColor: t.line }}>
                <Text style={{ fontSize: 12.5, fontWeight: '500', color: fg }}>{a.label}</Text>
              </View>
            </Pressable>
          );
        })}
      </View>
      {!!note && <Text mono style={{ fontSize: 11.5, color: toneColours(t, noteTone ?? 'ink3').fg }}>{note}</Text>}
    </View>
  );
}

/** A project tile (`dv-tile`), two to a row on the phone. */
export function Tile({ name, index, now, counts, when, onPress }: {
  name: string; index: number; now: string;
  counts: { state: State; n: number; word: string }[];
  when: string | null;
  onPress: () => void;
}) {
  const t = useTokens();
  return (
    <Pressable accessibilityRole="link" accessibilityLabel={name} onPress={onPress}
      style={{ flex: 1, minWidth: 0, minHeight: 132, padding: 14, gap: 10, borderRadius: RADIUS.lg,
               backgroundColor: t.s1, borderWidth: 1, borderColor: t.line }}>
      <Monogram name={name} index={index} size={30} />
      <Text numberOfLines={1} style={{ fontSize: 15, lineHeight: 22, fontWeight: '600', color: t.ink }}>{name}</Text>
      <Text numberOfLines={2} style={{ fontSize: 13, lineHeight: 19, color: t.ink2 }}>{now}</Text>
      <View style={{ marginTop: 'auto', flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
        {counts.map((c) => (
          <View key={c.state} style={{ flexDirection: 'row', alignItems: 'center', gap: 5 }}>
            <StatusDot state={c.state} size={7} />
            <Text mono style={{ fontSize: 12, fontWeight: '500', color: c.state === 'asking' ? t.amber : t.ink2 }}>{c.n}</Text>
            <Text style={{ fontSize: 12, color: t.ink3 }}>{c.word}</Text>
          </View>
        ))}
        {/* A busy tile's footer wraps, and the time is cut short rather than
            run past the tile's edge (the web tile does the same). */}
        {!!when && <Text mono numberOfLines={1} style={{ marginLeft: 'auto', flexShrink: 1, minWidth: 0, fontSize: 11.5, color: t.ink3 }}>{when}</Text>}
      </View>
    </Pressable>
  );
}

/** A dormant product as one dimmed line (`dv-live`) under the tiles. */
export function QuietRow({ name, index, meta, first, onPress }: {
  name: string; index: number; meta: string; first?: boolean; onPress: () => void;
}) {
  const t = useTokens();
  return (
    <Pressable accessibilityRole="link" accessibilityLabel={name} onPress={onPress}
      style={{ flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 44, paddingVertical: 10,
               borderTopWidth: first ? 0 : 1, borderTopColor: t.line2 }}>
      <Monogram name={name} index={index} size={20} />
      <Text numberOfLines={1} style={{ flex: 1, fontSize: 13, color: t.ink3 }}>{name}</Text>
      <Text mono style={{ fontSize: 11.5, color: t.ink3 }}>{meta}</Text>
    </Pressable>
  );
}

/** One line of Working now: a dot, the title, and project · executor · machine · time. */
export function LiveRow({ state, hollow, title, meta, metaTone, first, onPress }: {
  /** A state, or the dot's colour outright. */
  state: State | string; hollow?: boolean; title: string; meta: string;
  /** The meta in amber: it is the word `asking`. */
  metaTone?: 'amber';
  first?: boolean; onPress?: () => void;
}) {
  const t = useTokens();
  return (
    <Tap onPress={onPress}
      style={{ flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 44, paddingVertical: 10,
               borderTopWidth: first ? 0 : 1, borderTopColor: t.line2 }}>
      <StatusDot state={state} hollow={hollow} size={7} />
      <Text numberOfLines={1} style={{ flex: 1, fontSize: 13, color: t.ink }}>{title}</Text>
      <Text mono numberOfLines={1} style={{ fontSize: 11.5, color: metaTone === 'amber' ? t.amber : t.ink3, maxWidth: '55%' }}>{meta}</Text>
    </Tap>
  );
}

/** The rows' own surface (`dv-glass` at `--radius-md`, `padding:4px 14px`). */
export function Rows({ children }: { children: React.ReactNode }) {
  const t = useTokens();
  return (
    <View style={{ backgroundColor: t.s1, borderRadius: RADIUS.md, borderWidth: 1, borderColor: t.line,
                   paddingVertical: 4, paddingHorizontal: 14 }}>{children}</View>
  );
}
