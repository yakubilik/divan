import React, { useEffect, useRef, useState } from 'react';
import { AppState, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { checkStore, openStore, type StorePage } from '../app-update';
import { useT } from '../store';
import { em, useColors } from '../theme';
import { Icon } from './icon';
import { Text } from './text';
import { Button } from './ui';
import { Layer } from './overlay';

/** The page an out-of-date app is held at until it is updated (app-update.ts).
 *
 *  Asked at launch and on every return to the foreground. Once up it stays up
 *  until a lookup answers that this version is no longer behind: going to the
 *  App Store and coming back asks again rather than letting the person through,
 *  and a lookup that fails on the way back leaves it where it was. It is drawn
 *  on the window, over the navigator, its sheets and its tab bar, and Back on
 *  Android does nothing to it. */
export function UpdateWall() {
  const [store, setStore] = useState<StorePage | null>(null);
  const asked = useRef(0);
  useEffect(() => {
    const ask = () => {
      const n = ++asked.current;
      void checkStore().then((v) => {
        if (n !== asked.current || v.kind === 'unknown') return;
        setStore(v.kind === 'behind' ? v.store : null);
      });
    };
    ask();
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') ask(); });
    return () => sub.remove();
  }, []);
  return store ? <UpdatePage store={store} /> : null;
}

function UpdatePage({ store }: { store: StorePage }) {
  const c = useColors();
  const T = useT();
  const insets = useSafeAreaInsets();
  return (
    <Layer onRequestClose={() => {}}>
      <View accessibilityViewIsModal style={{ position: 'absolute', left: 0, right: 0, top: 0, bottom: 0,
                                              backgroundColor: c.bg, paddingTop: insets.top }}>
        <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', gap: 14, paddingHorizontal: 40 }}>
          <View style={{ width: 84, height: 84, borderRadius: 42, backgroundColor: c.fill,
                         alignItems: 'center', justifyContent: 'center', marginBottom: 4 }}>
            <Icon name="download" size={40} />
          </View>
          <Text accessibilityRole="header"
            style={{ fontSize: 22, fontWeight: '600', letterSpacing: em(22, -0.01), textAlign: 'center' }}>
            {T('updateTitle')}
          </Text>
          <Text style={{ fontSize: 15, lineHeight: 21, color: c.muted, textAlign: 'center' }}>{T('updateBody')}</Text>
        </View>
        <View style={{ paddingHorizontal: 24, paddingBottom: insets.bottom + 22 }}>
          <Button title={T('updateBtn')} onPress={() => void openStore(store)} />
        </View>
      </View>
    </Layer>
  );
}
