/** A top-line button and the positioned dialog panel it opens under itself.
 *
 *  Shared by the Inbox bell and the Machines count: both keep the page under
 *  them, fit their panel inside the viewport as it resizes, and close on an
 *  outside press or Escape. */
import { useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { SHADOW, T } from '../lib/theme';
import { useDismiss } from '../lib/use-dismiss';

export function TopPopover({ open, onClose, width: maxWidth, label, button, children }: {
  open: boolean;
  onClose: () => void;
  width: number;
  label: string;
  button: ReactNode;
  children: ReactNode;
}) {
  const [, setTick] = useState(0);
  const box = useRef<HTMLDivElement>(null);

  useDismiss(open, onClose, {
    ref: box,
    onResize: () => setTick((n) => n + 1),
  });

  const panelPos = (): CSSProperties => {
    const r = box.current?.getBoundingClientRect();
    if (!r || !r.width || typeof window === 'undefined' || !window.innerWidth) {
      return { position: 'absolute', right: 0, top: 'calc(100% + 8px)', width: maxWidth, maxWidth: 'calc(100vw - 24px)', maxHeight: '70vh' };
    }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(maxWidth, Math.max(0, vw - 24));
    const left = Math.max(12, Math.min(r.right - width, vw - width - 12));
    const top = Math.max(12, Math.min(r.bottom + 8, vh - 12));
    return { position: 'fixed', left, top, width, maxHeight: Math.max(0, Math.min(Math.round(vh * 0.7), vh - top - 12)) };
  };

  return (
    <div ref={box} style={{ position: 'relative', flex: 'none' }}>
      {button}
      {open && (
        <div role="dialog" aria-label={label} style={{
          ...panelPos(), zIndex: 40,
          overflowY: 'auto', borderRadius: 14, background: T.s1,
          boxShadow: SHADOW.drawer, padding: 6, boxSizing: 'border-box',
        }}>
          {children}
        </div>
      )}
    </div>
  );
}
