import { useEffect, useRef } from 'react';
import { AppState } from 'react-native';
import { usePathname } from 'expo-router';
import { useStore, useT } from '../store';
import { alert } from './overlay';

/** Older pairings had an automatic LAN shortcut. Ask once, after unlock, so
 *  moving to explicit trust does not silently strand a LAN-only computer.
 *  The same question comes back when a computer whose shortcut is on reports
 *  another local address: the consent is for the address it names. */
export function LanConsent() {
  const { ready, locked, host } = useStore();
  const T = useT();
  const pathname = usePathname();
  const asked = useRef(new Set<string>());
  useEffect(() => {
    const ask = () => {
      if (pathname === '/pair' || pathname === '/link') return;
      const st = useStore.getState();
      const h = st.host;
      if (!st.ready || st.locked || AppState.currentState !== 'active' || !h?.lan || h.link || h.lanTrusted !== undefined) return;
      const key = `${h.id}:${h.lan}`;
      if (asked.current.has(key)) return;
      asked.current.add(key);
      const choose = (trusted: boolean) => {
        const now = useStore.getState();
        if (now.locked || now.hosts.find((x) => x.id === h.id)?.token !== h.token) { asked.current.delete(key); return; }
        void now.setLanTrusted(h.id, trusted, h.lan).catch(() => {
          asked.current.delete(key);
          alert(T('error'), T('lanSaveFailed'));
        });
      };
      alert(T('lanTrustTitle', { name: h.name }),
        `${h.host}:${h.port} → ${h.lan}:${h.port}\n\n${T('lanTrustBody')}`, [
          { text: T('lanKeepAddress'), onPress: () => choose(false) },
          { text: T('lanTrustConfirm'), onPress: () => choose(true) },
        ]);
    };
    ask();
    const sub = AppState.addEventListener('change', ask);
    return () => sub.remove();
  }, [ready, locked, host?.id, host?.lan, host?.lanTrusted, pathname, T]);
  return null;
}
