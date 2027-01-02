import React, { useCallback, useEffect, useRef, useSyncExternalStore } from 'react';
import { getLocales } from 'expo-localization';
import { langVersionNow, onLang, setDeviceLocale } from '../src/i18n';
import { followBrandFonts } from '../src/brand-fonts';
import { AppState, Platform, Settings, View } from 'react-native';
import { Stack, useRouter } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider, useSafeAreaInsets } from 'react-native-safe-area-context';
import { useFonts } from 'expo-font';
import * as Notifications from 'expo-notifications';
import { useStore, useT } from '../src/store';
import { saveHistoryNow } from '../src/store-disk';
import { em, FONTS, useColors } from '../src/theme';
import { Button, Icon, Text } from '../src/components/ui';
import { DialogHost, MenuHost } from '../src/components/overlay';
import { getOpenChat, jumpInChat, protectChat, registerForPush } from '../src/push';
import { follow, inOpenChat, Taps } from '../src/tap';
import { CONNECT_GRACE_MS, deliver, fillBox, shares } from '../src/share';
import { alert, closeMenu, Layer } from '../src/components/overlay';
import * as ScreenOrientation from 'expo-screen-orientation';
import { skipLaunch } from '../src/launch';
import { LanConsent } from '../src/components/lan-consent';
import { UpdateWall } from '../src/components/update-wall';
import { parsePairCode } from '../src/pair';
import { voiceNoteTarget } from '../src/voice-note';
import { configureVoiceNote } from '../modules/voice-note';

/** Presented over the page by the app's own sheet (see components/sheet). */
const SHEET = { presentation: 'transparentModal', animation: 'none', contentStyle: { backgroundColor: 'transparent' } } as const;

export default function RootLayout() {
  // A language pack arriving for the first time, or a change of language,
  // re-renders the app in it.
  const langVersion = useSyncExternalStore(onLang, langVersionNow, langVersionNow);
  const init = useStore((s) => s.init);
  const ready = useStore((s) => s.ready);
  const locked = useStore((s) => s.locked);
  const unlock = useStore((s) => s.unlock);
  const lock = useStore((s) => s.lock);
  const pushToken = useStore((s) => s.pushToken);
  const setPushToken = useStore((s) => s.setPushToken);
  const ensurePush = useCallback(() => {
    if (useStore.getState().pushToken) return;
    void registerForPush().then((t) => { if (t) setPushToken(t); });
  }, [setPushToken]);
  const router = useRouter();
  const bg = useRef<number | null>(null);
  const c = useColors();

  /* A notification tap. What it opens, what it does with one reported twice,
   * and what it does with one that arrived before the app could act on it are
   * all in src/tap.ts, where they can be driven by a test — this is the part
   * that needs a router and a store: the computer the tap was sent to, and the
   * chat that must not be swept away by the pop on the way to it. */
  const taps = useRef(new Taps());

  const deliverTap = useCallback(async () => {
    const st = useStore.getState();
    // Not yet: `take` keeps it, and the effect below asks again the moment
    // either of these turns.
    const tap = taps.current.take(st);
    if (!tap) return;

    // A notification says which computer it came from, and the phone may be
    // connected to another one — a chat id means nothing to a computer that
    // does not have that chat, and what opened was a screen that could never
    // fill.
    if (tap.device && tap.device !== st.activeHostId
        && st.hosts.some((h) => h.id === tap.device)) {
      try { await st.switchHost(tap.device); } catch {}
    }
    // We are already reading this chat: the tap only brought the app forward,
    // or, for a handover, moves the chat to its card.
    const here = inOpenChat(tap, getOpenChat());
    if (here) {
      if (here.at) jumpInChat(tap.chat!, here.at);
      return;
    }
    // The pop unmounts the chat screens above the list, and an unused one
    // deletes itself on the way out — including, once, the very chat being
    // opened. Name it first so it is spared.
    if (tap.chat) protectChat(tap.chat);
    follow(tap, router);
  }, [router]);

  useEffect(() => { void deliverTap(); }, [ready, locked, deliverTap]);

  /* A link shared to Divan from another app's share sheet. `app/share.tsx`
   * puts it in the pen; it is taken out here the first time the app is ready,
   * unlocked and talking to a computer, and a fresh chat is opened the way the
   * pen opens one, with the link in its box for the person to send. Until then
   * it is held and, if that takes longer than a reconnect, the person is told
   * so (src/share.ts). */
  const conn = useStore((s) => s.conn);
  const hostInfo = useStore((s) => s.hostInfo);
  const paired = useStore((s) => !!s.host);
  const T = useT();
  const sharing = useRef(false);
  const deliverShare = useCallback(async () => {
    if (sharing.current) return;
    sharing.current = true;
    const st = useStore.getState();
    try {
      await deliver(shares, { ...st, paired: !!st.host, createChat: st.createChat as any }, {
        opened: (chat, text) => { fillBox(chat.id, text); protectChat(chat.id); follow({ chat: chat.id }, router); },
        say: (s) => {
          if (s.kind === 'pair') alert(T('sharePair'), T('sharePairBody'));
          else if (s.kind === 'connect') alert(T('shareWait'), T('shareWaitBody', { host: st.host?.name ?? '' }));
          else if (s.kind === 'failed') alert(T('shareFailed'), s.message, [
            { text: T('shareDiscard'), style: 'cancel', onPress: () => shares.discard() },
            { text: T('tryAgain'), onPress: () => void deliverShare() },
          ]);
        },
      });
    } finally {
      sharing.current = false;
    }
  }, [router, T]);
  useEffect(() => { void deliverShare(); }, [ready, locked, conn, hostInfo, paired, deliverShare]);
  useEffect(() => shares.subscribe(() => {
    skipLaunch();       // the shared link opens its own chat
    void deliverShare();
    // Asked again once the grace is over, so a link still waiting is said out loud.
    setTimeout(() => void deliverShare(), CONNECT_GRACE_MS + 100);
  }), [deliverShare]);
  // Where the Action button's recordings go, told to the native side ahead of
  // the press: nothing of this runs when it comes (modules/voice-note).
  const host = useStore((s) => s.host);
  const defaults = useStore((s) => s.defaults);
  const accounts = useStore((s) => s.accounts);
  const catalog = useStore((s) => s.catalog);
  useEffect(() => {
    if (ready) configureVoiceNote(voiceNoteTarget({ host, defaults, accounts, catalog }));
  }, [ready, host, defaults, accounts, catalog, langVersion]);
  const [fontsLoaded, fontError] = useFonts(FONTS);
  // A brand pack's typefaces, over Geist once they load (src/brand.ts).
  useEffect(() => followBrandFonts(), []);

  useEffect(() => {
    // The binary allows landscape so that the screen viewer can ask for it.
    // Everything else is the portrait app it was drawn as, and says so once.
    void ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {});
    // Settings › Language › System follows the phone's own language.
    const deviceLocale = () => { try { setDeviceLocale(getLocales()[0]?.languageTag); } catch { /* English */ } };
    deviceLocale();
    void init();
    ensurePush();
    const sub = AppState.addEventListener('change', (st) => {
      if (st === 'active') {
        deviceLocale();
        useStore.getState().foreground();
        ensurePush();
        // re-lock after 60s in background
        if (bg.current && Date.now() - bg.current > 60_000) lock();
        bg.current = null;
      } else if (st === 'background') {
        bg.current = Date.now();
        // The transcripts in hand, onto disk before iOS stops the timers that
        // would have written them (history.ts).
        void saveHistoryNow();
      }
    });
    const queue = (r: Notifications.NotificationResponse | null) => {
      if (!taps.current.offer(r?.notification.request.content.data ?? {})) return;
      skipLaunch();     // the tapped chat opens, not the launch's empty one
      void deliverTap();
    };
    // A tap that launched the app is delivered before any listener can be
    // attached, so it has to be asked for as well; the listener catches every
    // tap after that, and the pair of them cannot double-open a chat.
    // The response is kept by the system past the launch it came with; one
    // from minutes ago is a tap this app already acted on in an earlier run,
    // and acting on it again would swap the launch's empty chat for an old one.
    void Notifications.getLastNotificationResponseAsync()
      .then((r) => {
        // Seconds on iOS, milliseconds on Android.
        const d = r?.notification.date || 0;
        if (r && Date.now() - (d < 1e12 ? d * 1000 : d) < 120_000) queue(r);
      })
      .catch(() => {});
    const tap = Notifications.addNotificationResponseReceivedListener(queue);
    return () => { sub.remove(); tap.remove(); };
  }, [init, ensurePush, lock, router, deliverTap]);

  useEffect(() => { if (conn === 'online' && !pushToken) ensurePush(); }, [conn, pushToken, ensurePush]);

  useEffect(() => { if (ready && locked) void unlock(); }, [ready, locked, unlock]);
  // A menu open when the app locks is put away; it was about what the lock now
  // covers. A dialog waits behind the lock and comes back when it is lifted.
  const shut = ready && locked;
  useEffect(() => { if (shut) closeMenu(); }, [shut]);

  /* Development only: a route to open once the app is up, given as a launch
   * argument (`xcrun simctl launch <udid> <bundle> -DivanRoute /diagram-fixtures`).
   * iOS puts `-Key value` arguments in the user defaults, which Settings reads.
   * It lets a simulator screenshot reach a fixture screen without `simctl
   * openurl`, whose "Open in Divan?" prompt nothing headless can answer.
   * `-DivanPair 'divan://pair?host=…&port=…&token=…'` pairs with a computer
   * first, without the "Connect?" question, for the same reason. */
  const devRoute = useRef(false);
  useEffect(() => {
    if (!__DEV__ || Platform.OS !== 'ios' || !ready || devRoute.current) return;
    devRoute.current = true;
    const route = Settings.get('DivanRoute');
    const go = () => { if (typeof route === 'string' && route.startsWith('/')) setTimeout(() => router.push(route as never), 300); };
    const pairing = Settings.get('DivanPair');
    const cfg = typeof pairing === 'string' ? parsePairCode(pairing) : null;
    if (cfg) useStore.getState().addHost(cfg).then(go, (e) => console.warn('DivanPair', e)); else go();
  }, [ready, router]);

  // Without the fonts the system face stands in; a blank app would not.
  if (!fontsLoaded && !fontError) return <View style={{ flex: 1, backgroundColor: c.bg }} />;

  return (
    <SafeAreaProvider>
      <StatusBar style={c.scheme === 'dark' ? 'light' : 'dark'} />
      <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: c.bg }, animation: 'default' }}>
        <Stack.Screen name="index" />
        <Stack.Screen name="welcome" />
        <Stack.Screen name="pair" />
        {/* A link-door pairing code opened as a link: handed on to `pair`. */}
        <Stack.Screen name="link" options={{ animation: 'none' }} />
        {/* The share extension's way in: it hands a link over and is gone. */}
        <Stack.Screen name="share" options={{ animation: 'none' }} />
        {/* Divan's three places. They replace each other at the root of the
            stack rather than stacking up, so Back leaves the app from any of
            them and everything else is pushed over whichever one is up. */}
        <Stack.Screen name="dashboard" />
        <Stack.Screen name="chat/index" />
        <Stack.Screen name="machine" />
        <Stack.Screen name="chat/[id]" />
        {/* One resident agent: its routines, how often it speaks up, its
            quiet hours. Reached from its home chat's header. */}
        <Stack.Screen name="agent" />
        {/* The Needs-you counter, opened up: everything waiting on a person
            across every project and every machine. Pushed over the Dashboard
            rather than being a fourth place — it is one of the Dashboard's own
            numbers with the things behind it shown. */}
        <Stack.Screen name="waiting" />
        {/* A branch's own page is gone from the phone. The route stays so that
            a link somebody kept lands on the product it named. */}
        <Stack.Screen name="branch/[id]" />
        {/* One card of a board, opened: what it is, what the machine was told,
            and what the worker on it is doing right now. Pushed over the
            Dashboard the way the Waiting screen is — it is a card of one of its
            boards opened up, and Back leads to the board it came from. */}
        <Stack.Screen name="card/[id]" />
        {/* The company board, one press from the line over every place, and one
            of its items opened over it. */}
        <Stack.Screen name="board" />
        <Stack.Screen name="board-item/[id]" />
        {/* Writing one down (Mobile8 S9). A modal over the board rather than a
            page pushed onto it: it is a thing you do mid-thought, and Cancel
            has to leave the board exactly where it was. */}
        <Stack.Screen name="new-ticket" options={{ presentation: 'modal' }} />
        <Stack.Screen name="new-chat" options={SHEET} />
        <Stack.Screen name="chat-settings" options={SHEET} />
        <Stack.Screen name="model-sheet" options={SHEET} />
        <Stack.Screen name="host-sheet" options={SHEET} />
        {/* The two pages of the Machine drawer that are made of what the
            computers answered (Mobile11 S15, S14): the machines themselves,
            with the one that stopped answering said out loud, and everyone who
            can be handed a ticket. Pushed over the Machine tab, which stays
            lit under them. */}
        <Stack.Screen name="machines" />
        <Stack.Screen name="executors" />
        <Stack.Screen name="terminal" />
        {/* A call is a mode, not a place: it comes up over whatever you were
            reading and leaves it exactly where it was. */}
        <Stack.Screen name="talk" options={{ presentation: 'fullScreenModal' }} />
        <Stack.Screen name="settings" />
        {/* The computer's own screen. Full bleed and no animation: it is a
            window onto something already happening, not a page. */}
        <Stack.Screen name="screen" options={{ animation: 'fade', contentStyle: { backgroundColor: '#000' } }} />
        {/* A captcha an agent stopped at: the box alone, solved by hand. */}
        <Stack.Screen name="captcha" options={{ animation: 'fade', contentStyle: { backgroundColor: '#000' } }} />
        <Stack.Screen name="accounts" />
        <Stack.Screen name="pool" />
        {/* The computer's password vault: the list, one item, and the form. */}
        <Stack.Screen name="passwords" />
        <Stack.Screen name="password" />
        <Stack.Screen name="password-edit" />
        {/* The ticket queue on the computer, and one of its tickets — twice.
            `ticket/[id]` is the chat: what the agent on it is printing, as it
            prints it, which is where a push about a red ticket lands.
            `ticket-about/[id]` is the reading of it: the steps, the criteria
            and the rest of the card. They replace each other rather than
            stacking, so Back leads to the wall from either. */}
        <Stack.Screen name="ustabasi" />
        <Stack.Screen name="inbox" />
        {/* Every agent on the computer as a pixel character (daemon office.py). */}
        <Stack.Screen name="office" />
        <Stack.Screen name="ticket/[id]" />
        <Stack.Screen name="ticket-about/[id]" />
        <Stack.Screen name="login-method" options={{ presentation: 'fullScreenModal' }} />
        <Stack.Screen name="account-login" />
        <Stack.Screen name="login-web" options={{ presentation: 'fullScreenModal' }} />
        <Stack.Screen name="move-signin" />
        {/* The Divan design system, part by part. Nothing links here outside a
            development build, and the screen itself turns away in one. */}
        <Stack.Screen name="divan-gallery" />
        <Stack.Screen name="orb-gallery" />
        <Stack.Screen name="orb-chat" />
        {/* Photo and video bubbles over fixture media, for the simulator. */}
        <Stack.Screen name="media-fixtures" />
        {/* Answers with ```mermaid diagrams in them, for the simulator. */}
        <Stack.Screen name="diagram-fixtures" />
        {/* Notes from another agent as one collapsed line, for the simulator. */}
        <Stack.Screen name="note-fixtures" />
      </Stack>
      <LanConsent />
      <MenuHost hidden={shut} />
      <DialogHost hidden={shut} />
      {/* On the window, over every sheet, full-screen page, menu and dialog:
          what is open when the app locks stays under it. */}
      {shut && <LockScreen onUnlock={() => void unlock()} />}
      {/* An app the App Store has a newer version of is held here, over all of
          it, until it is updated (src/app-update.ts). */}
      <UpdateWall />
    </SafeAreaProvider>
  );
}

function LockScreen({ onUnlock }: { onUnlock: () => void }) {
  const c = useColors();
  const T = useT();
  const insets = useSafeAreaInsets();
  return (
    <Layer onRequestClose={() => {}}>
    <View accessibilityViewIsModal style={{ position: 'absolute', left: 0, right: 0, top: 0, bottom: 0, backgroundColor: c.bg, paddingTop: insets.top }}>
      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', gap: 18, paddingHorizontal: 40 }}>
        <View style={{ width: 84, height: 84, borderRadius: 42, backgroundColor: c.fill, alignItems: 'center', justifyContent: 'center' }}>
          <Icon name="lock" size={38} />
        </View>
        <Text style={{ fontSize: 22, fontWeight: '600', letterSpacing: em(22, -0.01) }}>{T('locked')}</Text>
      </View>
      <View style={{ paddingHorizontal: 24, paddingBottom: insets.bottom + 22 }}>
        <Button title={T('unlockBtn')} onPress={onUnlock} />
      </View>
    </View>
    </Layer>
  );
}
