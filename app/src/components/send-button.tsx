/** The chat box's send button: a dark disc in a ring of liquid metal, as
 *  libraries.dev's Metal draws its send button (`vendor/metal-fx-native`,
 *  MIT, Jakub Antalik). The ring's light moves on its own and bends a little
 *  with the phone's tilt; the press is the disc inside it. In the light theme
 *  the ring is the library's light material around a light disc. */
import React from 'react';
import { Pressable } from 'react-native';
import { MetalFx } from '../../vendor/metal-fx-native/src';
import { useScheme } from '../theme';
import { Icon } from './ui';

export function SendButton({ label, onPress, onPressIn, onPressOut }: {
  label: string; onPress: () => void; onPressIn?: () => void; onPressOut?: () => void;
}) {
  const dark = useScheme() === 'dark';
  return (
    <MetalFx variant="circle" preset="chromatic" theme={dark ? 'dark' : 'light'} innerShadow>
      <Pressable accessibilityRole="button" accessibilityLabel={label} hitSlop={10}
        onPress={onPress} onPressIn={onPressIn} onPressOut={onPressOut}
        style={{ width: 34, height: 34, alignItems: 'center', justifyContent: 'center' }}>
        <Icon name="arrow_upward" size={20} weight={500} color={dark ? '#f8f8f8' : '#111111'} />
      </Pressable>
    </MetalFx>
  );
}
