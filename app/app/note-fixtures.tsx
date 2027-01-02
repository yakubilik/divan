import React, { useEffect } from 'react';
import { LogBox, ScrollView, View } from 'react-native';
import { Redirect, useLocalSearchParams } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { ForceScheme, useColors } from '../src/theme';
import { UserBubble } from '../src/components/chat';
import { AssistantText } from '../src/components/markdown';

/** A note another agent sent into a chat (`divan chat send --from-chat`),
 *  drawn by the chat's own rows between the person's message and the reply it
 *  started, without a computer to send them.
 *
 *  Reached with `divan://note-fixtures`, `?scheme=dark|light` to force a theme.
 *  Development only, like `diagram-fixtures`: a release build turns away. */
const ROWS: { key: string; text: string; user?: boolean; from?: string; queued?: boolean }[] = [
  { key: 'q', user: true, text: 'What is left on the release?' },
  { key: 'a', text: 'Two things: the review of PR 12 and the nightly build.' },
  { key: 'n1', from: 'Planner', text: 'Planner here. Please review PR 12 before the release.\nThe failing test is in web/scripts.' },
  { key: 'r1', text: 'Reviewed PR 12: one comment on the retry loop, otherwise good to merge.' },
  { key: 'n2', from: 'Builder', queued: true, text: 'Builder here: the nightly is green.' },
];

export default function NoteFixtures() {
  const { scheme } = useLocalSearchParams<{ scheme?: string }>();
  const forced = scheme === 'dark' || scheme === 'light' ? scheme : null;
  return <ForceScheme scheme={forced}><Fixtures /></ForceScheme>;
}

function Fixtures() {
  const insets = useSafeAreaInsets();
  const c = useColors();
  useEffect(() => { LogBox.ignoreAllLogs(true); return () => LogBox.ignoreAllLogs(false); }, []);
  if (!__DEV__) return <Redirect href="/" />;
  return (
    <View style={{ flex: 1, backgroundColor: c.bg, paddingTop: insets.top }}>
      <ScrollView contentContainerStyle={{ padding: 14, gap: 12 }}>
        {ROWS.map((r) => (r.user || r.from !== undefined
          ? <UserBubble key={r.key} text={r.text} from={r.from} queued={r.queued} />
          : <AssistantText key={r.key} text={r.text} />))}
      </ScrollView>
    </View>
  );
}
