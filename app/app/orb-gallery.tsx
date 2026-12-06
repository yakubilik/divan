import React, { useEffect, useState } from 'react';
import { AccessibilityInfo, LogBox, ScrollView, View } from 'react-native';
import { Redirect, useLocalSearchParams } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { ForceScheme, useTokens, type Scheme } from '../src/theme';
import { Text } from '../src/components/text';
import { AgentOrb } from '../src/components/orb';
import { ORB_STATES } from '../src/orb';

/** Every Thinking orb the app can draw — the nine states at both sizes — in
 *  the app's own wrapper (`src/components/orb.tsx`), for holding next to the
 *  library's page (https://libraries.dev/orbs) and the panel's.
 *
 *  Reached with `divan://orb-gallery`; `?scheme=light|dark` forces a theme,
 *  `?still=1` answers the port's reduced-motion question with yes, so every
 *  orb holds the library's one still frame and three captures of the same
 *  state can be compared pixel for pixel. `?at=<ms>` holds the clock instead:
 *  `performance.now()` reads that many milliseconds, so the orbs draw the frame
 *  of that instant — the same one the panel and the library's page draw with
 *  their clocks held there (`web/scripts/shot-orbs.mjs`). Nothing of the port
 *  is changed for either: it asks `AccessibilityInfo` and `performance`, and
 *  this screen is what answers.
 *
 *  Development only, like `divan-gallery`: the route turns away in a release
 *  build. Its words are the library's state names, not anything a user reads. */
export default function OrbGallery() {
  const { scheme, still, at } = useLocalSearchParams<{ scheme?: string; still?: string; at?: string }>();
  const forced: Scheme | null = scheme === 'light' || scheme === 'dark' ? scheme : null;
  const [ready, setReady] = useState(false);

  useEffect(() => {
    // A release build only turns away (below), with nothing of the app patched.
    if (!__DEV__) return;
    LogBox.ignoreAllLogs(true);
    const realReduced = AccessibilityInfo.isReduceMotionEnabled;
    const perf = globalThis.performance;
    const realNow = perf.now;
    if (still === '1') AccessibilityInfo.isReduceMotionEnabled = () => Promise.resolve(true);
    if (at && Number.isFinite(Number(at))) perf.now = () => Number(at);
    setReady(true);
    return () => {
      AccessibilityInfo.isReduceMotionEnabled = realReduced;
      perf.now = realNow;
      LogBox.ignoreAllLogs(false);
    };
  }, [still, at]);

  if (!__DEV__) return <Redirect href="/" />;
  if (!ready) return null;
  return (
    <ForceScheme scheme={forced}>
      <Grid />
    </ForceScheme>
  );
}

function Grid() {
  const t = useTokens();
  const insets = useSafeAreaInsets();
  return (
    <ScrollView style={{ flex: 1, backgroundColor: t.bg }}
      contentContainerStyle={{ paddingTop: insets.top + 8, paddingBottom: insets.bottom + 16, paddingHorizontal: 16 }}>
      {ORB_STATES.map((state) => (
        <View key={state} testID={`row-${state}`}
          style={{ flexDirection: 'row', alignItems: 'center', height: 76, borderBottomWidth: 1, borderBottomColor: t.line }}>
          <Text mono style={{ width: 110, fontSize: 13, color: t.ink2 }}>{state}</Text>
          <View style={{ width: 84, alignItems: 'center' }}><AgentOrb state={state} size={64} /></View>
          <View style={{ width: 60, alignItems: 'center' }}><AgentOrb state={state} size={20} /></View>
        </View>
      ))}
    </ScrollView>
  );
}
