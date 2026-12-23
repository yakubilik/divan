import { useEffect, useRef, useState } from 'react';
import { C, R } from '../lib/theme';
import { Icon, P, Spinner } from '../ui/kit';
import { Modal, ModalHead } from './Modal';
import { onAnyEvent, useFleet } from '../lib/fleet';
import { t } from '../lib/i18n';

/** Putting a computer on a phone: the QR code of a link pairing
 *  (`pair.phone`, docs/LINK.md) for the Divan AI app to scan.
 *
 *  A code is good once and for ten minutes, so the dialog never shows one for
 *  long: it asks for the next shortly before this one runs out, counted on
 *  this browser's clock from when the answer came (the computer's may not
 *  agree), and goes on doing so for as long as it is open. When that
 *  computer says a phone paired (`phone.paired`), it says so and closes. */

export const APP_STORE = 'https://apps.apple.com/app/id6815430115';
/** How long before a code runs out the next one is asked for. */
export const RENEW_EARLY_S = 60;
/** How long a refused ask waits before asking again: twice as long after each
 *  refusal in a row, up to RETRY_MAX_S, and from the start once one is answered. */
export const RETRY_S = 10;
export const RETRY_MAX_S = 300;
/** How long "your phone is connected" stays before the dialog closes. */
export const DONE_MS = 3000;

type Code = { link: string; svg: string; expires_in: number };

/** A refusal asking again would not change: the door is off until the
 *  computer is set up and restarted, or the computer is from before
 *  `pair.phone` (a peer that answers "unknown type"). Said once, and the dialog
 *  stops asking. `link_unreachable` is not one: a computer that started before
 *  its network has an address once the network comes. */
export function settled(e: any): boolean {
  return e?.code === 'link_off' || /unknown (type|request)|no such type/i.test(String(e?.message ?? ''));
}
type State = { kind: 'wait' } | { kind: 'code'; code: Code } | { kind: 'off' } | { kind: 'failed' } | { kind: 'done' };

export function PhonePairDialog({ hostKey, onClose }: { hostKey: string; onClose: () => void }) {
  const [state, setState] = useState<State>({ kind: 'wait' });
  // A parent that draws again hands a new `onClose`; that is no reason to
  // throw the code away and ask for another.
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    let live = true;
    let paired = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let retry = RETRY_S;
    const later = (s: number, then: () => void) => { clearTimeout(timer); timer = setTimeout(then, s * 1000); };
    const ask = () => {
      useFleet.getState().call<Code>(hostKey, 'pair.phone', {})
        .then((code) => {
          if (!live || paired) return;
          retry = RETRY_S;
          setState({ kind: 'code', code });
          later(Math.max(RETRY_S, (Number(code.expires_in) || 600) - RENEW_EARLY_S), ask);
        })
        .catch((e: any) => {
          if (!live || paired) return;
          if (settled(e)) { setState({ kind: 'off' }); return; }
          setState({ kind: 'failed' });
          later(retry, ask);
          retry = Math.min(retry * 2, RETRY_MAX_S);
        });
    };
    ask();
    const off = onAnyEvent((key, ev) => {
      if (key !== hostKey || ev.event !== 'phone.paired' || paired) return;
      paired = true;
      setState({ kind: 'done' });
      later(DONE_MS / 1000, () => close.current());
    });
    return () => { live = false; clearTimeout(timer); off(); };
  }, [hostKey]);

  const box = { width: 232, height: 232, borderRadius: R.card, flexShrink: 0 } as const;
  return (
    <Modal onClose={onClose} width={400}>
      <ModalHead title={t('phonePairTitle')} onClose={onClose} />
      <div data-phone-pair={state.kind} style={{
        padding: '18px 20px 20px', display: 'flex', flexDirection: 'column', alignItems: 'center',
        gap: 14, textAlign: 'center',
      }}>
        {state.kind === 'done' ? (
          <div role="status" style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 15, padding: '24px 0' }}>
            <Icon path={P.check} size={18} color={C.ok} />{t('phonePairDone')}
          </div>
        ) : (
          <>
            <div style={{ fontSize: 14, lineHeight: '20px' }}>{t('phonePairLine')}</div>
            {state.kind === 'code' ? (
              // An image and not markup: the SVG is the computer's answer, and
              // nothing in an answer is put into the page as HTML. Its own
              // white ground is what a camera needs, in either theme.
              <img data-phone-qr src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(state.code.svg)}`}
                alt={t('phonePairQr')} width={box.width} height={box.height}
                style={{ ...box, display: 'block' }} />
            ) : (
              <div role="status" style={{
                ...box, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24,
                boxSizing: 'border-box', background: C.surface2, border: `1px solid ${C.border}`,
                fontSize: 13, lineHeight: '19px', color: C.text2,
              }}>
                {state.kind === 'wait' ? <Spinner size={18} />
                  : state.kind === 'off' ? t('phonePairOff') : t('phonePairFailed')}
              </div>
            )}
            {state.kind !== 'off' && <div style={{ fontSize: 12, color: C.mute }}>{t('phonePairRenews')}</div>}
            <a href={APP_STORE} target="_blank" rel="noopener noreferrer"
              style={{ fontSize: 13, color: C.text2, textDecoration: 'underline', textUnderlineOffset: 2 }}>
              {t('phonePairAppStore')}
            </a>
          </>
        )}
      </div>
    </Modal>
  );
}

/** "Show QR code", under the message a computer leaves in the chat it opens
 *  to say how to connect a phone (origin `pair_phone`). */
export function PhonePairButton({ hostKey }: { hostKey: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="dv-btn dv-btn--primary dv-hit" data-phone-pair-open
        onClick={() => setOpen(true)} style={{ marginTop: 10 }}>
        {t('phonePairShow')}
      </button>
      {open && <PhonePairDialog hostKey={hostKey} onClose={() => setOpen(false)} />}
    </>
  );
}
