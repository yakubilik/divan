/** A shell drawn by xterm.js, behind the `TermView` the Terminal tab talks to
 *  (term.ts). Loaded on demand, with its stylesheet, the first time a shell is
 *  drawn. */
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import { copyText } from './clipboard';
import { MEDIA, MONO } from './theme';
import type { TermView } from './term';

/** A terminal is dark whatever the panel's scheme is: it is what a shell is
 *  expected to look like, and programs pick their colours assuming it. */
const THEME = {
  background: MEDIA.term,
  foreground: MEDIA.ink,
  cursor: MEDIA.termCursor,
  cursorAccent: MEDIA.term,
  selectionBackground: MEDIA.termSelection,
  // xterm makes its scrollbar out of the foreground at a fifth, which is no
  // colour of the panel's: the floating chrome's own pair instead.
  scrollbarSliderBackground: MEDIA.chromeLine,
  scrollbarSliderHoverBackground: MEDIA.inkDim,
  scrollbarSliderActiveBackground: MEDIA.inkDim,
};

const isMac = () => typeof navigator !== 'undefined'
  && /Mac|iPhone|iPad|iPod/i.test((navigator as any).userAgentData?.platform || navigator.platform || navigator.userAgent || '');

/** Keep printable characters, tabs and newlines in pasted text. */
export function cleanPaste(text: string): string {
  return text.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/g, '');
}

export async function createView(el: HTMLElement): Promise<TermView> {
  const term = new Terminal({
    fontFamily: MONO,
    fontSize: 13,
    lineHeight: 1.15,
    cursorBlink: true,
    scrollback: 5000,
    theme: THEME,
  });
  const fit = new FitAddon();
  term.loadAddon(fit);
  term.open(el);

  const onPaste = (e: ClipboardEvent) => {
    const raw = e.clipboardData?.getData('text/plain') ?? e.clipboardData?.getData('text');
    if (raw == null) return;
    e.preventDefault();
    e.stopPropagation();
    const text = cleanPaste(raw);
    if (text) term.paste(text);
  };
  el.addEventListener('paste', onPaste, true);

  // Copy and paste. ⌘C / ⌘V on a Mac are the browser's own copy and paste
  // events, which xterm.js already answers. Elsewhere Ctrl+C is the shell's
  // interrupt, so copying is Ctrl+Shift+C and pasting Ctrl+Shift+V, the way
  // every Linux terminal does it.
  term.attachCustomKeyEventHandler((e) => {
    if (e.type !== 'keydown') return true;
    const key = e.key.toLowerCase();
    const mac = isMac();
    if (!mac && e.ctrlKey && e.shiftKey && key === 'c') {
      if (term.hasSelection()) void copyText(term.getSelection());
      e.preventDefault();
      return false;
    }
    if (!mac && e.ctrlKey && e.shiftKey && key === 'v') {
      return false;
    }
    // ⌘C with nothing selected would otherwise do nothing; with a selection it
    // is the copy event, left to the browser.
    return true;
  });

  return {
    write: (data, done) => term.write(data, done),
    onData: (fn) => { term.onData(fn); },
    onResize: (fn) => { term.onResize(fn); },
    fit: () => {
      // A hidden pane measures as nothing; fitting it would shrink the shell
      // to one column.
      if (!el.offsetWidth || !el.offsetHeight) return;
      try { fit.fit(); } catch { /* not laid out yet */ }
    },
    focus: () => term.focus(),
    dispose: () => {
      el.removeEventListener('paste', onPaste, true);
      term.dispose();
    },
    get cols() { return term.cols; },
    get rows() { return term.rows; },
  };
}
