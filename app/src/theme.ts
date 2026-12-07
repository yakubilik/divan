import { createContext, createElement, useContext, useMemo, useSyncExternalStore, type ReactNode } from 'react';
import { useColorScheme } from 'react-native';
import { paletteOf, type Palette, type Scheme, type Tokens } from './tokens';
import { brandChanges, brandFamily, brandTokens, onBrand } from './brand';

/** The palette is plain data and lives next door with the tokens it is made
 *  of, so that a check can read it without a phone. What is left here is how a
 *  screen gets at it, and the two typefaces. */
export * from './tokens';

/** Normally nothing: the app follows the phone and there is no switch in it,
 *  because the phone already has one. The design gallery is the exception —
 *  the frames exist in both themes and the point of the gallery is to be held
 *  up against them, so it can ask a subtree to be drawn in the other one. */
const Forced = createContext<Scheme | null>(null);

export function ForceScheme({ scheme, children }: { scheme: Scheme | null; children: ReactNode }) {
  // `createElement` rather than JSX so that the palette stays a `.ts` file:
  // every script and document in the repository points at `src/theme.ts`.
  return createElement(Forced.Provider, { value: scheme }, children);
}

export function useScheme(): Scheme {
  const forced = useContext(Forced);
  const phone = useColorScheme();
  return forced ?? (phone === 'dark' ? 'dark' : 'light');
}

/** Re-render when a brand pack arrives, is read back at launch, or its fonts
 *  finish loading (brand.ts). */
export function useBrandChanges(): number {
  return useSyncExternalStore(onBrand, brandChanges, brandChanges);
}

/** Divan's palette, with the computer's brand colours laid over it when it
 *  has a brand pack (brand.ts). Without one it is Divan's own, unchanged. */
export function useColors(): Palette {
  const scheme = useScheme();
  const v = useBrandChanges();
  return useMemo(() => paletteOf(brandTokens(scheme)), [scheme, v]);
}

/** The design's own sixteen names, for anything drawn from the Divan frames.
 *  `useColors` is the same table under the names the older screens use. */
export function useTokens(): Tokens {
  const scheme = useScheme();
  useBrandChanges();
  return brandTokens(scheme);
}

/** Font families as registered in the root layout. React Native cannot pick a
 *  weight out of a family of static files, so each weight is its own family
 *  and `Text` maps `fontWeight` onto it. */
export const FONTS = {
  'Geist-Regular': require('../assets/fonts/Geist-Regular.ttf'),
  'Geist-Medium': require('../assets/fonts/Geist-Medium.ttf'),
  'Geist-SemiBold': require('../assets/fonts/Geist-SemiBold.ttf'),
  'Geist-Bold': require('../assets/fonts/Geist-Bold.ttf'),
  'GeistMono-Regular': require('../assets/fonts/GeistMono-Regular.ttf'),
  'GeistMono-Medium': require('../assets/fonts/GeistMono-Medium.ttf'),
  'GeistMono-SemiBold': require('../assets/fonts/GeistMono-SemiBold.ttf'),
};

/** Stands in for a font family in a style: `Text` swaps it for the mono file
 *  of the right weight. */
export const MONO = 'mono';

export function family(weight: string | number | undefined, mono: boolean): string {
  const w = Number(weight === 'bold' ? 700 : weight === 'normal' || weight == null ? 400 : weight) || 400;
  // A brand pack's typeface for this role, once its files are loaded; Geist otherwise.
  const branded = brandFamily(mono ? 'mono' : 'ui', w);
  if (branded) return branded;
  if (mono) return w >= 600 ? 'GeistMono-SemiBold' : w >= 500 ? 'GeistMono-Medium' : 'GeistMono-Regular';
  return w >= 700 ? 'Geist-Bold' : w >= 600 ? 'Geist-SemiBold' : w >= 500 ? 'Geist-Medium' : 'Geist-Regular';
}

/** CSS letter-spacing is in em; React Native's is in points. */
export const em = (size: number, e: number) => size * e;

/** The provider's two-letter mark, as the design draws it. */
export function providerMark(provider: string): string {
  return provider === 'codex' ? 'Cx' : provider === 'gemini' ? 'Ge' : 'Cl';
}
