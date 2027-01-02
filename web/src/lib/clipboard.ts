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

function armClear(): void {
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
}

/** A password, copied and taken off the clipboard again once a minute has
 *  passed, as on the phone: at the first press or key in the panel after it,
 *  since Safari and Firefox let a page write the clipboard only inside one.
 *  When `source` is a Promise, `navigator.clipboard.write` is started
 *  synchronously inside the press with a Promise-backed `ClipboardItem` so
 *  Safari still counts the user gesture when the socket answers. */
export async function copyForAMinute(source: string | Promise<string>): Promise<boolean> {
  pending?.();
  if (typeof source === 'string') {
    if (!(await copyText(source))) return false;
    armClear();
    return true;
  }
  if (window.isSecureContext && typeof ClipboardItem === 'function' && typeof navigator.clipboard?.write === 'function') {
    let got = '';
    let hasErr = false;
    let sourceErr: unknown = null;
    const blob = source.then(
      (val) => {
        got = String(val ?? '');
        if (!got) throw new Error('empty');
        return new Blob([got], { type: 'text/plain' });
      },
      (err) => {
        hasErr = true;
        sourceErr = err;
        throw err;
      },
    );
    blob.catch(() => {});
    try {
      await navigator.clipboard.write([new ClipboardItem({ 'text/plain': blob })]);
      if (hasErr) throw sourceErr;
      if (!got) return false;
      armClear();
      return true;
    } catch {
      if (hasErr) throw sourceErr;
      if (!got) got = String((await source) ?? '');
      if (!got || !(await copyText(got))) return false;
      armClear();
      return true;
    }
  }
  const got = String((await source) ?? '');
  if (!got || !(await copyText(got))) return false;
  armClear();
  return true;
}
