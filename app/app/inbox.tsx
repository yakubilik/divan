/** The inbox: what the queue sent, newest first. A press opens the chat it was
 *  put in, or the ticket when there is none. */
import React, { useEffect, useRef, useState } from 'react';
import { FlatList, View, type ViewToken } from 'react-native';
import { useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useT } from '../src/store';
import { useNavGuard } from '../src/nav';
import { useColors } from '../src/theme';
import { BackBar, EmptyState, Text } from '../src/components/ui';
import { ListRow } from '../src/components/divan';
import { kindWord, useInbox, useInboxPolling, useShownInbox } from '../src/inbox';
import { since } from '../src/tickets';

export default function InboxScreen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const go = useNavGuard();
  const T = useT();
  const c = useColors();
  const { items, host } = useShownInbox();
  const active = useInboxPolling();
  const markSeen = useInbox((s) => s.markSeen);

  const [visible, setVisible] = useState<{ host: string | null; top: number } | null>(null);
  const owner = useRef(host);
  owner.current = host;
  const viewable = useRef(({ viewableItems }: { viewableItems: ViewToken[] }) => {
    setVisible({ host: owner.current, top: Math.max(0, ...viewableItems.map((v) => v.item.ts)) });
  }).current;
  const viewability = useRef({ itemVisiblePercentThreshold: 50, minimumViewTime: 300 }).current;
  useEffect(() => {
    if (active && visible?.host && visible.host === host) markSeen(visible.host, visible.top);
  }, [active, host, visible, markSeen]);

  const now = Date.now() / 1000;
  return (
    // A pushed page of its own: the back button sits under the status bar,
    // and the last row clears the home indicator.
    <View style={{ flex: 1, backgroundColor: c.bg, paddingTop: insets.top }}>
      <BackBar onPress={() => router.back()} />
      <FlatList data={items} keyExtractor={(n) => String(n.id)}
        contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: insets.bottom + 32, gap: 8 }}
        onViewableItemsChanged={viewable} viewabilityConfig={viewability}
        ListHeaderComponent={<Text style={{ fontSize: 30, fontWeight: '600', marginBottom: 8 }}>{T('inboxTitle')}</Text>}
        ListEmptyComponent={<EmptyState title={T('inboxEmpty')} />}
        renderItem={({ item: n, index: i }) => (
          <ListRow key={n.id} boxed first={i === 0}
            icon={n.kind === 'done' ? 'check_circle' : n.kind === 'failed' ? 'error' : n.kind === 'blocked' ? 'chat_bubble' : 'info'}
            tone={n.kind === 'done' ? undefined : n.kind === 'failed' ? 'red' : 'amber'}
            title={n.title || n.headline}
            note={[n.ticket ? `#${n.ticket} · ${kindWord(n.kind, T)}` : kindWord(n.kind, T),
                   n.project, T('inboxAgo', { d: since(now - n.ts, (k) => T(k)) })].filter(Boolean).join(' · ')}
            noteLines={1}
            onPress={n.chat ? () => go(() => router.push(`/chat/${n.chat}`))
              : n.ticket != null ? () => go(() => router.push(`/ticket/${n.ticket}`)) : undefined}
          />
        )} />
    </View>
  );
}
