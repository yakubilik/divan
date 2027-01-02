/** Close a menu or popover on a press outside it and on Escape.
 *
 *  Escape is caught in the capture phase and stopped there so the key that puts
 *  an open list away does not also close a dialog, discard a dictation or
 *  shrink a pane underneath it. */
import { useEffect, useRef, type RefObject } from 'react';

export interface DismissOptions {
  /** Element whose subtree counts as inside the open surface. */
  ref?: RefObject<HTMLElement | null>;
  /** Extra predicate for targets that count as inside (such as an external toggle). */
  inside?: (target: HTMLElement) => boolean;
  /** Element to return keyboard focus to when Escape closes the surface. */
  restoreFocus?: () => HTMLElement | null | undefined;
  /** Also listen to `click` for outside presses. */
  click?: boolean;
  /** Re-measure or redraw while open when the browser window resizes. */
  onResize?: () => void;
}

export function useDismiss(open: boolean, onClose: () => void, options: DismissOptions = {}): void {
  const latest = useRef({ onClose, options });
  latest.current = { onClose, options };
  const listenClick = !!options.click;
  const listenResize = !!options.onResize;

  useEffect(() => {
    if (!open) return undefined;
    const away = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      const { ref, inside } = latest.current.options;
      if (ref?.current?.contains(target)) return;
      if (inside?.(target)) return;
      if (!ref && !inside) return;
      latest.current.onClose();
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      latest.current.onClose();
      latest.current.options.restoreFocus?.()?.focus();
    };
    const resize = () => latest.current.options.onResize?.();
    window.addEventListener('mousedown', away);
    if (listenClick) window.addEventListener('click', away);
    window.addEventListener('keydown', esc, true);
    if (listenResize) window.addEventListener('resize', resize);
    return () => {
      window.removeEventListener('mousedown', away);
      if (listenClick) window.removeEventListener('click', away);
      window.removeEventListener('keydown', esc, true);
      if (listenResize) window.removeEventListener('resize', resize);
    };
  }, [open, listenClick, listenResize]);
}
