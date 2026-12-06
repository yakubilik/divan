import React, { useEffect, useState } from 'react';
import { LogBox } from 'react-native';
import { Redirect } from 'expo-router';
import { useStore } from '../src/store';

/** The chat screen itself in the middle of a turn, without a computer: a
 *  fixture conversation is put in the store and the real `chat/[id]` opened on
 *  it. The model is thinking (`solving`), a web search is running
 *  (`searching`), a second message waits its turn (`breathing`), and the phone
 *  is getting its connection back (`connecting`) — which is also why the screen
 *  asks the computer for nothing.
 *
 *  Reached on a simulator with `-DivanRoute /orb-chat` (see `_layout.tsx`).
 *  Development only, like `divan-gallery`: in a release build the route turns
 *  away and seeds nothing. The fixture's words are a conversation's, not
 *  anything a user reads. */
const ID = 'orb-fixture';

export default function OrbChat() {
  const [seeded, setSeeded] = useState(false);
  useEffect(() => {
    // A release build only turns away (below): the fixture never reaches the
    // live store, its chat list or its connection state.
    if (!__DEV__) return;
    // The development warnings toast would sit over the rows being looked at.
    LogBox.ignoreAllLogs(true);
    const now = Date.now() / 1000;
    const ev = (seq: number, event: string, data: any) => ({ seq, chat_id: ID, event, data, ts: now - 40 + seq });
    const st = useStore.getState();
    useStore.setState({
      conn: 'connecting',
      chats: {
        ...st.chats,
        [ID]: {
          id: ID, group_id: null, title: 'Thinking orbs', provider: 'claude', model: 'opus', effort: null,
          perm_mode: 'default', cwd: '/fixture/divan', provider_session_id: null, account_id: null,
          status: 'running', last_preview: '', max_turns: null, max_budget_usd: null, total_cost_usd: 0.12,
          pinned: 0, archived: 0, created_at: now - 60, updated_at: now,
        } as any,
      },
      events: {
        ...st.events,
        [ID]: [
          ev(1, 'message.user', { text: 'Which loader does the library ship?', attachments: [] }),
          ev(2, 'tool.use', { id: 'w1', tool: 'WebSearch', input: { query: 'thinking orbs libraries.dev' } }),
          ev(3, 'message.user', { text: 'And does it work on the phone?', attachments: [], queued: true }),
        ] as any,
      },
      busy: { ...st.busy, [ID]: true },
      thinking: { ...st.thinking, [ID]: 'The page lists nine states and two sizes; the phone needs the Skia port.' },
      loadedChats: { ...st.loadedChats, [ID]: true },
    } as any);
    setSeeded(true);
  }, []);

  if (!__DEV__) return <Redirect href="/" />;
  if (!seeded) return null;
  return <Redirect href={`/chat/${ID}`} />;
}
