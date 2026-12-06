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

/** A password, copied and taken off the clipboard again a minute later, as
 *  far as a page may. A page writes the clipboard only while it has the focus,
 *  and sees what was copied elsewhere only if the person let it read the
 *  clipboard. So once the minute is up and the panel is in front, the
 *  clipboard is emptied only where it is known to still hold the password:
 *  read back, or untouched because the panel never lost the focus and nothing
 *  was copied in it. Emptied blind, it could take what was copied after it. */
export async function copyForAMinute(text: string): Promise<boolean> {
  pending?.();
  if (!(await copyText(text))) return false;
  let touched = false;
  const touch = () => { touched = true; };
  const clear = async () => {
    stop();
    try {
      const read = await navigator.permissions?.query({ name: 'clipboard-read' as PermissionName })
        .then((p) => p.state === 'granted', () => false);
      if (read ? (await navigator.clipboard.readText()) === text : !touched) await navigator.clipboard.writeText('');
    } catch {
      // Not on an http page, or not in this browser: it stays.
    }
  };
  const due = () => (document.hasFocus() ? void clear() : window.addEventListener('focus', clear));
  const timer = window.setTimeout(due, CLIPBOARD_CLEAR_MS);
  const stop = () => {
    window.clearTimeout(timer);
    window.removeEventListener('focus', clear);
    window.removeEventListener('blur', touch);
    document.removeEventListener('copy', touch);
    document.removeEventListener('cut', touch);
    pending = null;
  };
  window.addEventListener('blur', touch);
  document.addEventListener('copy', touch);
  document.addEventListener('cut', touch);
  pending = stop;
  return true;
}
