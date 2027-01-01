import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { MEDIA, R, useTheme } from '../lib/theme';
import { Icon, P, mono } from '../ui/kit';
import { t } from '../lib/i18n';

export interface Shot {
  /** what to show — the daemon's own viewable copy where there is one */
  src: string;
  /** the same file with a Content-Disposition, so the browser saves it */
  download: string;
  name: string;
  /** A video plays here in the browser's own player; anything else is a picture. */
  kind?: 'image' | 'video';
  /** Where to read it from when `src` will not load — the copy the computer
   *  kept for the bubble, which outlives the original being deleted. */
  fallback?: string;
}

function Tool({ icon, title, onClick, href }: {
  icon: string; title: string; onClick?: () => void; href?: string;
}) {
  const style: React.CSSProperties = {
    width: 34, height: 34, borderRadius: R.btn, flexShrink: 0, cursor: 'pointer',
    background: MEDIA.chrome, border: `1px solid ${MEDIA.chromeLine}`,
    display: 'flex', alignItems: 'center', justifyContent: 'center', textDecoration: 'none',
    // One of these two is an <a>, and an <a> that names no colour is the
    // browser's own blue — which is in no palette and sits over a photograph.
    color: MEDIA.ink,
  };
  const glyph = <Icon path={icon} size={16} color={MEDIA.ink} />;
  return href
    ? <a href={href} title={title} download style={style}>{glyph}</a>
    : <button type="button" title={title} onClick={onClick} style={style}>{glyph}</button>;
}

/** One photo or video at a time, the whole of it: letterboxed (`contain`),
 *  never cropped, the way the messengers' viewers show it.
 *  A video is the browser's own player — play, scrub, volume, full screen and
 *  picture-in-picture are whatever the browser offers — and it is keyed by its
 *  address, so stepping away unmounts it and it stops. */
function Media({ shot }: { shot: Shot }) {
  const [failed, setFailed] = useState(false);
  const src = failed && shot.fallback ? shot.fallback : shot.src;
  const style: React.CSSProperties = {
    display: 'block', maxWidth: '100%', maxHeight: '100%', minWidth: 0, minHeight: 0,
    objectFit: 'contain', borderRadius: R.media, background: MEDIA.stage,
  };
  const onError = () => { if (!failed && shot.fallback) setFailed(true); };
  return shot.kind === 'video'
    ? <video src={src} controls autoPlay playsInline onError={onError} style={style} />
    : <img src={src} alt={shot.name} onError={onError} style={style} />;
}

/** A picture or a video, looked at. A picture used to open in a tab, which
 *  threw away the chat behind it and handed the person a bare file on a
 *  localhost URL; here the chat is still there when they close it, and the
 *  photos and videos of one message can be stepped through without going back
 *  and forth.
 *
 *  Drawn on the body, as a diagram's full size is: a chat in a pane of the
 *  Panes screen or in the floating window sits in a layer of its own, and the
 *  panes after it and their dividers would be drawn over the picture. */
export function Lightbox(props: LightboxProps) {
  return createPortal(<LightboxView {...props} />, document.body);
}

type LightboxProps = { shots: Shot[]; start: number; onClose: () => void };

/** What the lightbox draws, wherever it is put. */
export function LightboxView({ shots, start, onClose }: LightboxProps) {
  const [i, setI] = useState(Math.min(Math.max(start, 0), Math.max(shots.length - 1, 0)));
  const many = shots.length > 1;
  const { scheme } = useTheme();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      if (!many) return;
      if (e.key === 'ArrowLeft') setI((n) => (n - 1 + shots.length) % shots.length);
      if (e.key === 'ArrowRight') setI((n) => (n + 1) % shots.length);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, many, shots.length]);

  const shot = shots[i];
  if (!shot) return null;

  return (
    <div
      className="dv-root" data-theme={scheme} data-lightbox=""
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
      style={{
        position: 'fixed', inset: 0, zIndex: 60, background: MEDIA.backdrop,
        display: 'flex', flexDirection: 'column', padding: 16, gap: 12,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
        <span style={{
          ...mono, flex: 1, minWidth: 0, fontSize: 12.5, color: MEDIA.ink,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>{shot.name}</span>
        {many && (
          <span style={{ ...mono, fontSize: 12, color: MEDIA.inkDim, flexShrink: 0 }}>
            {i + 1} / {shots.length}
          </span>
        )}
        <Tool icon={P.download} title={t('lightboxDownload')} href={shot.download} />
        <Tool icon={P.external} title={t('lightboxOpenInATab')} onClick={() => window.open(shot.src, '_blank', 'noopener')} />
        <Tool icon={P.x} title={t('divanClose')} onClick={onClose} />
      </div>

      {/* The backdrop closes on a click that lands on it, so the row around the
          picture counts as backdrop too — only the picture itself does not. */}
      <div
        onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
        style={{ flex: 1, minHeight: 0, display: 'flex', alignItems: 'center', gap: 12 }}
      >
        {many && <Tool icon={P.chevronLeft} title={t('lightboxPrevious')} onClick={() => setI((n) => (n - 1 + shots.length) % shots.length)} />}
        <div
          onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
          style={{
            flex: 1, minWidth: 0, height: '100%',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}
        >
          <Media key={shot.src} shot={shot} />
        </div>
        {many && <Tool icon={P.chevronRight} title={t('lightboxNext')} onClick={() => setI((n) => (n + 1) % shots.length)} />}
      </div>
    </div>
  );
}
