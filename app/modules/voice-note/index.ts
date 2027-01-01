import { requireNativeModule } from 'expo-modules-core';
import { Platform } from 'react-native';

const native: { configure(target: string | null): void } | null = (() => {
  if (Platform.OS !== 'ios') return null;
  try {
    return requireNativeModule('DivanVoiceNote');
  } catch {
    console.warn('voice-note: the native module is not in this build');
    return null;
  }
})();

/** Where the Action button's recordings go, kept natively: the app's own
 *  JavaScript is not running when the button is pressed. Null forgets it. */
export function configureVoiceNote(target: string | null): void { native?.configure(target); }
