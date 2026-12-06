/** What stops the clear a copied password is waiting for (`copyForAMinute`). */
let pending: (() => void) | null = null;

/** Copying text from a panel that is almost never on https.
 *
 *  `navigator.clipboard` only exists in a secure context, and the panel's
 *  ordinary address is `http://<tailnet-name>:8790` — which is not one. Every
 *  copy button here was therefore a button that did nothing on every machine
 *  but the one running the daemon, and said nothing about it either, because
 *  the promise it was waiting on was never created.
 *
 *  The old `execCommand` path still works on an insecure origin, so it is the
 *  fallback. It needs a real click behind it, which every caller has.
 */
export async function copyText(text: string): Promise<boolean> {
  if (!text) return false;
  // Whatever this copies is not the password a timer is waiting to clear.
  pending?.();
  try {
    if (window.isSecureContext && navigator.clipboard) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Permission refused, or a clipboard the browser will not hand over.
  }
  try {
    const box = document.createElement('textarea');
    box.value = text;
    box.setAttribute('readonly', '');
    // Off-screen but focusable: `display: none` cannot be selected, and a
    // visible one would scroll the page to itself.
    box.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;padding:0;border:0;';
    document.body.appendChild(box);
    box.select();
    box.setSelectionRange(0, text.length);
    const ok = document.execCommand('copy');
    document.body.removeChild(box);
    return ok;
  } catch {
    return false;
  }
}

/** How long a copied password stays on the clipboard, as on the phone. */
export const CLIPBOARD_CLEAR_MS = 60_000;

/** A password, copied and taken off the clipboard again once a minute has
 *  passed, as on the phone: at the first press or key in the panel after it,
 *  since Safari and Firefox let a page write the clipboard only inside one.
 *  It is emptied only while it most likely still holds the password: the
 *  panel kept the focus all along and nothing was copied in it. Once the panel
 *  loses the focus the person may copy anything elsewhere, which a page cannot
 *  see, so the password is left rather than their copy taken with it. A copy
 *  the panel cannot see while in front (from a phone, from a terminal) can
 *  still go with it. */
export async function copyForAMinute(text: string): Promise<boolean> {
  pending?.();
  if (!(await copyText(text))) return false;
  let due = false;
  // Until a write is taken, every press tries again: a browser refuses one
  // from a key like Shift or Escape, and `execCommand` from a password field.
  const clear = () => {
    if (!due) return;
    // Inside the press, with nothing awaited first: all Safari counts.
    if (window.isSecureContext && navigator.clipboard) {
      navigator.clipboard.writeText('').then(stop, () => {});
      return;
    }
    let wiped = false;
    const wipe = (e: ClipboardEvent) => { e.clipboardData?.setData('text/plain', ''); e.preventDefault(); wiped = true; };
    document.addEventListener('copy', wipe);
    try { document.execCommand('copy'); } catch { /* the next press */ } finally { document.removeEventListener('copy', wipe); }
    if (wiped) stop();
  };
  // `contextmenu`: the browser's own Copy link address, which fires no `copy`.
  const away = ['blur', 'copy', 'cut', 'contextmenu'];
  const press = ['click', 'keydown'];
  const timer = window.setTimeout(() => { due = true; }, CLIPBOARD_CLEAR_MS);
  const stop = () => {
    window.clearTimeout(timer);
    for (const k of away) window.removeEventListener(k, stop);
    for (const k of press) window.removeEventListener(k, clear, true);
    // A write that lands late must not let go of a newer copy's clear.
    if (pending === stop) pending = null;
  };
  for (const k of away) window.addEventListener(k, stop);
  for (const k of press) window.addEventListener(k, clear, true);
  pending = stop;
  return true;
}
