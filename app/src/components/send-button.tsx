/** The chat box's send button: a dark disc in a ring of liquid metal, as
 *  libraries.dev's Metal draws its send button (`vendor/metal-fx-native`,
 *  MIT, Jakub Antalik). The ring's light moves on its own; the press is the
 *  disc inside it. In the light theme the ring is the library's light
 *  material around a light disc.
 *
 *  It costs a frame of drawing for every frame it moves, so it moves only
 *  while it can be seen: it holds still while the chat is covered by another
 *  screen or the app is in the background, and for good under Reduce Motion.
 *  The library's tilt (the ring bending as the phone tilts) is left off: it
 *  would read the motion sensor sixty times a second for a 34-point button. */
import React, { useEffect, useState } from 'react';
import { AppState, Pressable } from 'react-native';
import { useIsFocused } from '@react-navigation/native';
import { MetalFx } from '../../vendor/metal-fx-native/src';
import { useReducedMotion } from '../reduced-motion';
import { useScheme } from '../theme';
import { Icon } from './ui';

function useAppActive(): boolean {
  const [active, setActive] = useState(AppState.currentState === 'active');
  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => setActive(s === 'active'));
    return () => sub.remove();
  }, []);
  return active;
}

export function SendButton({ label, onPress, onPressIn, onPressOut }: {
  label: string; onPress: () => void; onPressIn?: () => void; onPressOut?: () => void;
}) {
  const dark = useScheme() === 'dark';
  const focused = useIsFocused();
  const active = useAppActive();
  const seen = focused && active;
  const still = useReducedMotion();
  return (
    <MetalFx variant="circle" preset="chromatic" theme={dark ? 'dark' : 'light'} innerShadow
      tilt={false} paused={!seen || still}>
      <Pressable accessibilityRole="button" accessibilityLabel={label} hitSlop={10}
        onPress={onPress} onPressIn={onPressIn} onPressOut={onPressOut}
        style={{ width: 34, height: 34, alignItems: 'center', justifyContent: 'center' }}>
        <Icon name="arrow_upward" size={20} weight={500} color={dark ? '#f8f8f8' : '#111111'} />
      </Pressable>
    </MetalFx>
  );
}
