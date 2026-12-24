/** What `test-send-disc-ui.mjs` drives: one composer-shaped box with the real
 *  send disc and the real dictation glow, moved from state to state by hand. */
import { useState } from 'react';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { SendButton, type SendMode } from '../src/components/SendButton';
import { VoiceGlow } from '../src/components/Voice';
import { hear } from '../src/lib/dictate';

interface At { chat: number; mode: SendMode; glow: boolean }

function Box() {
  const [at, setAt] = useState<At>({ chat: 1, mode: 'idle', glow: false });
  Object.assign(window, {
    __hear: hear,
    __set: (next: Partial<At>) => flushSync(() => setAt((was) => ({ ...was, ...next }))),
  });
  return (
    <header style={{ padding: 60 }}>
      <div className="dv-composer" style={{ position: 'relative', isolation: 'isolate', width: 680, height: 56, display: 'flex', alignItems: 'center', justifyContent: 'flex-end', padding: 10, boxSizing: 'border-box' }}>
        <SendButton key={at.chat} size={36} glyph={16} mode={at.mode} disabled={at.mode === 'idle'} onClick={() => {}} label="Send" />
        <VoiceGlow on={at.glow} radius={28} />
      </div>
    </header>
  );
}

createRoot(document.getElementById('root')!).render(<Box />);
