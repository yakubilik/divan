/** An agent at work, drawn as a Thinking orb: the library's own React Native
 *  port (`vendor/thinking-orbs-native`, MIT, Jakub Antalik —
 *  https://libraries.dev/orbs), unchanged. This wrapper only picks the app's
 *  theme and the label.
 *
 *  `Spinner` in `ui.tsx` stays for everything that is not an agent: a button
 *  waiting on its request, an upload, a tool call's pending mark.
 */
import React from 'react';
import { View, type ViewStyle } from 'react-native';
import { ThinkingOrb } from '../../vendor/thinking-orbs-native/src';
import type { OrbState } from '../orb';
import { useScheme } from '../theme';

export function AgentOrb({ state, size = 20, label, style }: {
  state: OrbState;
  /** 20 inline in a row or a chip, 64 where the orb is the subject (a call). */
  size?: 20 | 64;
  /** What it says to a screen reader; the row's own words when it has them. */
  label?: string;
  style?: ViewStyle;
}) {
  // The app's own scheme, which a screen may force (the gallery does): the
  // port's `auto` would follow the phone and miss that. The library's `dark`
  // is light ink for a dark ground.
  const scheme = useScheme();
  return (
    <View testID={`orb-${state}-${size}`} style={style}>
      <ThinkingOrb state={state} size={size} theme={scheme} accessibilityLabel={label} />
    </View>
  );
}
