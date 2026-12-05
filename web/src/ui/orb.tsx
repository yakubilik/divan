/** An agent at work, drawn as a Thinking orb (`thinking-orbs`, MIT, Jakub
 *  Antalik — https://libraries.dev/orbs). The library's own component, as it
 *  ships: this wrapper only picks the panel's theme and the label.
 *
 *  `Spinner` in `kit.tsx` stays for everything that is not an agent: a button
 *  waiting on its request, an upload, a list being read.
 */
import { ThinkingOrb } from 'thinking-orbs';
import type { OrbState } from '../lib/orb';
import { useTheme } from '../lib/theme';

export function AgentOrb({ state, size = 20, label, onInk = false, style }: {
  state: OrbState;
  /** 20 inline in a row or a chip, 64 where the orb is the subject. */
  size?: 20 | 64;
  /** What it says to a screen reader; the row's own words when it has them. */
  label?: string;
  /** Drawn on an ink fill (a selected pill), whose ground is the other theme's. */
  onInk?: boolean;
  style?: React.CSSProperties;
}) {
  const { scheme } = useTheme();
  // The library's `dark` is light ink for a dark ground.
  const ground = onInk ? (scheme === 'dark' ? 'light' : 'dark') : scheme;
  return (
    <ThinkingOrb
      state={state} size={size} theme={ground}
      aria-label={label} data-orb={state} data-orb-size={size} data-orb-theme={ground}
      style={{ flexShrink: 0, display: 'block', ...style }}
    />
  );
}
