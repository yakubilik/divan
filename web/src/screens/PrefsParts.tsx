/** Shared building blocks for the Preferences sections and the sign-in sheet. */
import type { ReactNode } from 'react';
import { T, toneColours, type Tone } from '../lib/theme';
import { Icon, P, mono } from '../ui/kit';
import { Button, Card, Note, Quoted, Row, SectionHeader, Write } from '../ui/divan';
import { Modal, ModalHead } from '../components/Modal';
import { errText, t } from '../lib/i18n';

/** The daemon labels the machine's own account in English ("This computer's
 *  account") because it has no idea who is asking. i18n already carries the
 *  phrase, so the panel says it in its own language. */
export function accountName(a: { is_default: boolean; label: string }): string {
  return a.is_default ? t('useDefaultAccount') : a.label;
}

export function err(e: any): string {
  return errText(e?.code, e?.message);
}

/** A destructive step never happens on the click that asked for it. The shell
 *  is the panel's own dialog; what is inside it is the design system's. */
export function Confirm({ title, body, action, onConfirm, onClose }: {
  title: string; body: string; action: string; onConfirm: () => void; onClose: () => void;
}) {
  return (
    <Modal onClose={onClose} width={440}>
      <ModalHead title={title} onClose={onClose} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '16px 20px 18px' }}>
        <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>{body}</div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <Button face="outline" label={t('cancel')} onClick={onClose} />
          <Button label={action} onClick={() => { onConfirm(); onClose(); }} />
        </div>
      </div>
    </Modal>
  );
}

/** A sentence about the whole of a section rather than about one card. The
 *  quiet one is a card of `ink2`; the one that wants reading twice is the
 *  design's own washed note. */
export function Aside({ children, tone = 'mute' }: {
  children: ReactNode; tone?: 'mute' | 'warn';
}) {
  if (tone === 'warn') return <Note tone="amber" icon={P.warn} title={children} />;
  return (
    <Card>
      <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>{children}</div>
    </Card>
  );
}

/** The mono heading over a group of rows: Web15 W18's own, and `SectionHeader`
 *  already draws it. */
export function Mark({ children }: { children: ReactNode }) {
  return <SectionHeader kind="mark" title={children} />;
}

/** A value being typed: the card's own inset block with nothing but a field in
 *  it, which is what Web14 W9 writes a ticket into. */
export function Field({ value, onChange, placeholder, secret, autoFocus, onEnter, lines }: {
  value: string; onChange: (v: string) => void; placeholder?: string;
  secret?: boolean; autoFocus?: boolean; onEnter?: () => void; lines?: number;
}) {
  return (
    <Quoted>
      <Write
        value={value} onChange={onChange} placeholder={placeholder}
        secret={secret} autoFocus={autoFocus} lines={lines} label={placeholder}
        onKeyDown={(e) => { if (e.key === 'Enter' && onEnter && !lines) { e.preventDefault(); onEnter(); } }}
      />
    </Quoted>
  );
}

/** One of a set of answers, as a row rather than as a dot: the chosen one is
 *  the row filled with `s2`, which is how Web15 draws the one you are on. */
export function Pick({ label, hint, right, on, first, onPick }: {
  label: string; hint?: string; right?: string; on: boolean; first?: boolean; onPick: () => void;
}) {
  return (
    <Row
      first={first} title={label} note={hint} meta={right ?? null}
      tone={on ? 'ink2' : undefined} wash={on}
      right={on ? <Icon path={P.check} size={16} color={T.ink} /> : undefined}
      onClick={onPick}
      style={{ padding: '11px 18px' }}
    />
  );
}

/** Something a row can do that is not what the row is for: a word, not a
 *  button, so the one filled button beside it is the one that reads. */
export function Quiet({ label, onClick, disabled }: { label: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button type="button" className="dv-hit" onClick={onClick} disabled={disabled} style={{
      background: 'transparent', border: 'none', padding: '4px 0', font: 'inherit',
      fontSize: 13, fontWeight: 500, color: disabled ? T.ink3 : T.ink2, cursor: disabled ? 'default' : 'pointer',
      whiteSpace: 'nowrap',
    }}>{label}</button>
  );
}

/** Two columns side by side, one under the other where the page is too narrow
 *  for both (`.dv-prefs-cols`). */
export function Columns({ children }: { children: ReactNode }) {
  return <div className="dv-prefs-cols">{children}</div>;
}

export function Column({ children }: { children: ReactNode }) {
  return <div className="dv-prefs-col">{children}</div>;
}

/** A run of settings under one quiet label, in one card, with a sentence under
 *  it where the group needs one (the reference's `glabel` and `box`). */
export function Group({ label, foot, children }: {
  label: ReactNode; foot?: ReactNode; children: ReactNode;
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}>
      <Mark>{label}</Mark>
      <Card inset={false} style={{ padding: '2px 0' }}>{children}</Card>
      {!!foot && <div style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3, padding: '0 2px' }}>{foot}</div>}
    </div>
  );
}

/** A page's own title, with whatever stands at the far end of it. */
export function PageHead({ title, right }: { title: string; right?: ReactNode }) {
  return (
    <SectionHeader kind="page" title={title}>
      {!!right && (
        <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>{right}</span>
      )}
    </SectionHeader>
  );
}

/** One setting: its name, and its answer at the end of the row — a `Choice`, a
 *  `Select`, or a mono word where the answer is not the panel's to change. The
 *  layout is the stylesheet's (`.dv-setting`), so that the answer drops under
 *  the name on a phone instead of squeezing it. */
export function Setting({ title, note, first, meta, tone, children }: {
  title: string; note?: ReactNode; first?: boolean;
  meta?: ReactNode; tone?: Tone; children?: ReactNode;
}) {
  return (
    <div className="dv-setting" style={{ borderTop: first ? undefined : `1px solid ${T.line}` }}>
      <span className="dv-setting-what">
        <span style={{ display: 'block', fontSize: 14, fontWeight: 600 }}>{title}</span>
        {!!note && (
          <span style={{ display: 'block', fontSize: 12, lineHeight: 1.45, color: T.ink3, marginTop: 2 }}>{note}</span>
        )}
      </span>
      {!!meta && (
        <span style={{ ...mono, fontSize: 12.5, fontWeight: tone ? 500 : 400, color: tone ? toneColours(tone).fg : T.ink2 }}>
          {meta}
        </span>
      )}
      {children}
    </div>
  );
}
