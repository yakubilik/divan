import { useEffect } from 'react';
import type { ReactNode } from 'react';
import { C, R, RADIUS, SHADOW } from '../lib/theme';
import { Icon, P } from '../ui/kit';
import { t } from '../lib/i18n';

export function Modal({ children, onClose, width = 680, align = 'center', pinned, raised }: {
  children: ReactNode; onClose: () => void; width?: number; align?: 'center' | 'top';
  /** Holding something a stray click must not throw away — a sign-in that is
   *  half way through. Escape and a press beside the dialog do nothing; its own
   *  buttons are the way out. */
  pinned?: boolean;
  /** Something being written, rather than a question or a setting: the
   *  composer's surface and the larger corner. */
  raised?: boolean;
}) {
  useEffect(() => {
    if (pinned) return undefined;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, pinned]);

  return (
    <div
      onMouseDown={(e) => { if (!pinned && e.target === e.currentTarget) onClose(); }}
      style={{
        position: 'fixed', inset: 0, background: C.scrim, zIndex: 50,
        display: 'flex', alignItems: align === 'top' ? 'flex-start' : 'center',
        justifyContent: 'center', paddingTop: align === 'top' ? (raised ? 140 : 110) : 0,
      }}
    >
      {/* A dialog stands on a raised surface, where ink-3 is under 4.5:1. */}
      <div className="dv-tinted" style={{
        width, maxWidth: 'calc(100vw - 48px)', maxHeight: 'calc(100vh - 120px)',
        background: C.surface, border: `1px solid ${C.borderStrong}`, borderRadius: R.media,
        display: 'flex', flexDirection: 'column', overflow: 'hidden',
        ...(raised ? {
          maxHeight: 'calc(100vh - 164px)', background: C.surface3, borderRadius: RADIUS.lg, boxShadow: SHADOW.float,
        } : {}),
      }}>
        {children}
      </div>
    </div>
  );
}

export function ModalHead({ title, subtitle, onClose }: {
  title: string; subtitle?: ReactNode; onClose: () => void;
}) {
  return (
    <div style={{
      display: 'flex', alignItems: 'flex-start', gap: 12, padding: '16px 20px',
      borderBottom: `1px solid ${C.border}`, flexShrink: 0,
    }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 17, fontWeight: 600 }}>{title}</div>
        {subtitle && <div style={{ fontSize: 12, color: C.mute, marginTop: 3 }}>{subtitle}</div>}
      </div>
      <button
        type="button" onClick={onClose} aria-label={t('divanClose')}
        style={{
          width: 28, height: 28, borderRadius: R.btn, cursor: 'pointer', flexShrink: 0,
          background: C.surface2, border: `1px solid ${C.border}`,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}
      >
        <Icon path={P.x} size={13} color={C.mute} />
      </button>
    </div>
  );
}
