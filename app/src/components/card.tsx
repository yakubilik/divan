/** What a ticket card draws: its activity trail, the agent's brief, the live
 *  run lines, and the reply box, out of the design system's parts and nothing
 *  else.
 *
 *  What each block *says* is decided in `src/card.ts`, where a check can reach
 *  it without a phone; this is the drawing of it.
 *
 *  Colour never comes from here: a tone is asked of the token table through
 *  `toneColours`, and the parts these are built out of (`components/divan`)
 *  bring their own. There is no placeholder in this file: a row with nothing in
 *  it is not drawn. */
import React from 'react';
import { View, type StyleProp, type ViewStyle } from 'react-native';
import { Icon } from './icon';
import { Text, TextInput } from './text';
import { Tap } from './divan';
import { RADIUS, toneColours, useTokens, em, type Tone } from '../theme';
import { useT } from '../store';

// ── 1 · the activity trail ──────────────────────────────────────────────────

/** One line of the activity trail: a 52 pt time in mono `ink3`, and what
 *  happened at 13 pt in `ink2`. */
export function TrailRow({ time, text, style }: {
  time: string; text: string; style?: StyleProp<ViewStyle>;
}) {
  const t = useTokens();
  return (
    <View style={[{ flexDirection: 'row', gap: 8, paddingVertical: 5 }, style]}>
      <Text mono style={{ width: 52, fontSize: 11, lineHeight: 18, color: t.ink3 }}>{time}</Text>
      <Text style={{ flex: 1, fontSize: 13, lineHeight: 18, color: t.ink2 }}>{text}</Text>
    </View>
  );
}

// ── 3 · the agent face (T2) ─────────────────────────────────────────────────

/** One block of the brief: a mono label in `ink3` at `600 10.5` with the
 *  frame's own letter-spacing, and the block under it. */
export function Block({ label, count, children, style }: {
  label: string; count?: string | null; children: React.ReactNode; style?: StyleProp<ViewStyle>;
}) {
  const t = useTokens();
  return (
    <View style={style}>
      <Text mono style={{ fontSize: 10.5, fontWeight: '600', color: t.ink3, marginBottom: 5,
                          letterSpacing: em(10.5, 0.02) }}>
        {count ? `${label} · ${count}` : label}
      </Text>
      {children}
    </View>
  );
}

/** A line of the brief. Mono at `12.5/1.55`, which is the whole agent face's
 *  measure; `quiet` is the one the frame draws a shade back, which is the file
 *  list. */
export function BriefLine({ text, quiet, style }: {
  text: string; quiet?: boolean; style?: StyleProp<ViewStyle>;
}) {
  const t = useTokens();
  return (
    <Text mono style={[{ fontSize: 12.5, lineHeight: 12.5 * 1.55, color: quiet ? t.ink2 : t.ink }, style]}>
      {text}
    </Text>
  );
}

/** One done-criterion, with what the verifier made of it: `✓` in `run` where it
 *  was met, `○` in `ink3` where nothing has been said about it yet, `×` in `red`
 *  where it was not. A 16 pt column, the frame's own. */
export function Criterion({ text, met }: { text: string; met?: boolean | null }) {
  const t = useTokens();
  const glyph = met == null ? '○' : met ? '✓' : '×';
  const colour = met == null ? t.ink3 : met ? t.run : t.red;
  return (
    <View style={{ flexDirection: 'row', gap: 6, paddingTop: 3 }}>
      <Text mono style={{ width: 16, fontSize: 12.5, lineHeight: 12.5 * 1.55, color: colour }}>{glyph}</Text>
      <BriefLine text={text} style={{ flex: 1 }} />
    </View>
  );
}

/** The commands that settle it, drawn as the block of code they are: `s2`, the
 *  design's own smallest corner, one command a line. */
export function Commands({ lines }: { lines: string[] }) {
  const t = useTokens();
  return (
    <View style={{ backgroundColor: t.s2, borderRadius: RADIUS.well, paddingVertical: 9, paddingHorizontal: 11 }}>
      {lines.map((line, i) => (
        <Text key={i} mono style={{ fontSize: 12, lineHeight: 12 * 1.6 }}>{line}</Text>
      ))}
    </View>
  );
}

// ── 3 · the live face (T3) ──────────────────────────────────────────────────

/** One line of the run: a 58 pt time and what happened, both mono, the whole row
 *  on the design's smallest corner. The step being written right now is the one
 *  row with a wash behind it and the cursor after it. */
export function LiveRow({ time, text, tone, now }: {
  time?: string | null;
  text: string;
  /** `null` is the ordinary line, in `ink2`. */
  tone?: Tone | null;
  now?: boolean;
}) {
  const t = useTokens();
  const col = tone ? toneColours(t, tone) : null;
  return (
    <View style={{ flexDirection: 'row', gap: 8, paddingVertical: 6, paddingHorizontal: 10,
                   borderRadius: RADIUS.mark, backgroundColor: now ? t.runBg : 'transparent' }}>
      <Text mono style={{ width: 58, fontSize: 11, lineHeight: 17, color: t.ink3 }}>{time || ''}</Text>
      <Text mono numberOfLines={2}
        style={{ flex: 1, fontSize: 12, lineHeight: 17, color: now ? t.ink : col ? col.fg : t.ink2 }}>
        {now ? `${text} ▍` : text}
      </Text>
    </View>
  );
}

/** The one line a person can say into a run while it is working: a 48 pt pill
 *  with the send button in it, and the mono line under it saying what sending
 *  will do.
 *
 *  It is offered only where there is a worker to read it (`src/card.ts
 *  saying`); the screen draws the foot alone where there is not, because "the
 *  run doesn't stop" is not true of a card nothing is running on. */
export function SayBox({ value, onChangeText, onSend, placeholder, foot, label, busy, error, style }: {
  value: string;
  onChangeText: (text: string) => void;
  onSend: () => void;
  placeholder: string;
  foot: string;
  /** What the field is called, for a reader who cannot see the placeholder. */
  label?: string;
  busy?: boolean;
  error?: string | null;
  style?: StyleProp<ViewStyle>;
}) {
  const t = useTokens();
  const T = useT();
  const ready = !!value.trim() && !busy;
  return (
    <View style={[{ gap: 6 }, style]}>
      {!!error && <Text style={{ fontSize: 12, color: t.red, paddingHorizontal: 16 }}>{error}</Text>}
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 48,
                     borderRadius: 24, backgroundColor: t.s1, borderWidth: 1, borderColor: t.line2,
                     paddingLeft: 16, paddingRight: 6 }}>
        <TextInput value={value} onChangeText={onChangeText} editable={!busy} multiline
          accessibilityLabel={label ?? placeholder}
          placeholder={placeholder} placeholderTextColor={t.ink3}
          style={{ flex: 1, fontSize: 15, color: t.ink, paddingVertical: 12, maxHeight: 120 }} />
        {/* Still the send colour while the sentence is in flight, at half
            strength: the box has already emptied by then, and a button that
            goes grey the moment it is pressed reads as a button that refused. */}
        <Tap onPress={ready ? onSend : undefined} label={T('send')}
          style={{ width: 36, height: 36, borderRadius: 18, alignItems: 'center', justifyContent: 'center',
                   backgroundColor: ready || busy ? t.ink : t.s2, opacity: busy ? 0.5 : 1 }}>
          <Icon name="arrow_upward" size={18} weight={500} color={ready || busy ? t.bg : t.ink3} />
        </Tap>
      </View>
      {!!foot && <Text mono style={{ fontSize: 11, color: t.ink3, textAlign: 'center' }}>{foot}</Text>}
    </View>
  );
}
