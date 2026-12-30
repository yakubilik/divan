import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Keyboard, StyleSheet, View } from 'react-native';
import { useFocusEffect, useRouter } from 'expo-router';
import { useStore, useT } from '../store';
import { useTokens } from '../theme';
import { Button, EmptyState } from './divan';
import { Shell } from './shell';
import { BackRow } from './waiting';

/** How long one look at the phone opens the passwords for: what the code the
 *  web panel asks for opens them for (`daemon/divan/vault_lock.py`). */
const OPEN_MS = 10 * 60_000;

/** When the passwords close again. One for the three screens, in memory only:
 *  an app started again asks again. */
let until = 0;

/** A screen of the passwords behind the phone's own lock: Face ID, or the
 *  phone's passcode where there is none or it does not know the face. Asked as
 *  the screen comes into view. When the time is up what is on the screen is
 *  covered, not closed, so a form half filled in is still there after.
 *
 *  A phone with no lock of its own opens straight away, as the app does. */
export function behindVaultDoor(Screen: React.ComponentType): React.ComponentType {
  return function VaultDoor() {
    const router = useRouter();
    const T = useT();
    const t = useTokens();
    const authenticate = useStore((s) => s.authenticate);
    // Behind the app's own lock screen nothing is asked yet.
    const covered = useStore((s) => s.locked);
    const [open, setOpen] = useState(() => until > Date.now());
    const [drawn, setDrawn] = useState(open);
    const asking = useRef(false);

    const ask = useCallback(async () => {
      if (asking.current) return;
      asking.current = true;
      try {
        if (!await authenticate(T('pwUnlockReason'))) return;
        until = Date.now() + OPEN_MS;
        setOpen(true);
        setDrawn(true);
      } finally {
        asking.current = false;
      }
    }, [authenticate, T]);
    useFocusEffect(useCallback(() => {
      const still = until > Date.now();
      setOpen(still);
      if (still) setDrawn(true);
      else if (!covered) void ask();
    }, [ask, covered]));
    useEffect(() => {
      if (!open) return;
      const h = setTimeout(() => { until = 0; Keyboard.dismiss(); setOpen(false); }, until - Date.now());
      return () => clearTimeout(h);
    }, [open]);

    return (
      <View style={{ flex: 1 }}>
        {drawn && (
          <View style={{ flex: 1 }} accessibilityElementsHidden={!open}
            importantForAccessibility={open ? 'auto' : 'no-hide-descendants'}>
            <Screen />
          </View>
        )}
        {!open && (
          <View style={[StyleSheet.absoluteFill, { backgroundColor: t.bg }]}>
            <Shell place="machine">
              <View style={{ flex: 1, paddingTop: 8, paddingHorizontal: 16 }}>
                <BackRow label={T('back')} style={{ paddingHorizontal: 4 }}
                  onPress={() => (router.canGoBack() ? router.back() : router.replace('/settings'))} />
                <EmptyState title={T('pwLocked')} body={T('pwLockedBody')}
                  actions={<Button label={T('unlockBtn')} icon="lock" onPress={() => void ask()} />} />
              </View>
            </Shell>
          </View>
        )}
      </View>
    );
  };
}
