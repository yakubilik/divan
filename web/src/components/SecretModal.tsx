import { useState } from 'react';
import { Modal, ModalHead } from './Modal';
import { useFleet } from '../lib/fleet';
import { sendError, t } from '../lib/i18n';
import { C, R } from '../lib/theme';
import { Icon, P } from '../ui/kit';

/** Masked input for sending a password or key directly to the computer's
 *  keychain (`secret.put`) without ever putting the raw value into chat
 *  drafts, local storage or message history. */
export function SecretModal({ hostKey, initialLabel = '', onClose, onSend }: {
  hostKey: string;
  initialLabel?: string;
  onClose: () => void;
  onSend: (placeholder: string, label: string) => Promise<void>;
}) {
  const [label, setLabel] = useState(initialLabel);
  const [value, setValue] = useState('');
  const [plain, setPlain] = useState(false);
  const [multiline, setMultiline] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    if (!value || busy) return;
    setBusy(true);
    setError('');
    try {
      const r = await useFleet.getState().call<{ service?: string; placeholder?: string }>(
        hostKey, 'secret.put', { value },
      );
      const placeholder = String(r?.placeholder ?? '');
      if (!placeholder) throw new Error(t('secretModalFailed'));
      await onSend(placeholder, label);
      setValue('');
      onClose();
    } catch (e: any) {
      setError(e?.message || sendError(e) || t('secretModalFailed'));
      setBusy(false);
    }
  };

  return (
    <Modal onClose={onClose} width={480} pinned={busy || !!value}>
      <ModalHead title={t('secretModalTitle')} onClose={onClose} />
      <form
        className="dv-vault-form"
        data-secret-modal=""
        onSubmit={(e) => { e.preventDefault(); void submit(); }}
      >
        <div className="dv-field">
          <label htmlFor="secret-label">{t('secretModalLabel')}</label>
          <input
            id="secret-label"
            name="secret-label"
            autoComplete="off"
            value={label}
            placeholder={t('secretModalLabelPlaceholder')}
            onChange={(e) => setLabel(e.target.value)}
          />
        </div>
        <div className="dv-field">
          <label htmlFor="secret-value">{t('secretModalValue')}</label>
          <div className="dv-vault-pw">
            {multiline ? (
              <textarea
                id="secret-value"
                name="secret-value"
                rows={4}
                autoFocus
                autoComplete="off"
                spellCheck={false}
                value={value}
                placeholder={t('secretModalValuePlaceholder')}
                onChange={(e) => setValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void submit(); }
                }}
                style={{
                  flex: 1, minWidth: 0, fontFamily: 'var(--font-mono)',
                  WebkitTextSecurity: plain ? 'none' : 'disc',
                } as React.CSSProperties}
              />
            ) : (
              <input
                id="secret-value"
                name="secret-value"
                type={plain ? 'text' : 'password'}
                autoFocus
                autoComplete="new-password"
                spellCheck={false}
                value={value}
                placeholder={t('secretModalValuePlaceholder')}
                onChange={(e) => setValue(e.target.value)}
                onPaste={(e) => {
                  const raw = e.clipboardData?.getData('text/plain') ?? '';
                  if (!raw.includes('\n')) return;
                  e.preventDefault();
                  const el = e.currentTarget;
                  const s = el.selectionStart ?? value.length;
                  const end = el.selectionEnd ?? value.length;
                  setMultiline(true);
                  setValue(value.slice(0, s) + raw + value.slice(end));
                }}
              />
            )}
            <button
              type="button"
              className="dv-btn dv-btn--ghost dv-hit"
              aria-label={plain ? t('secretModalHide') : t('secretModalShow')}
              title={plain ? t('secretModalHide') : t('secretModalShow')}
              data-secret-plain=""
              onClick={() => setPlain((p) => !p)}
              style={{
                width: 40, height: 40, padding: 0, borderRadius: R.btn, flexShrink: 0,
                display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              }}
            >
              <Icon path={plain ? P.eyeOff : P.eye} size={16} color={C.mute} />
            </button>
          </div>
          <p className="dv-vault-hint">{t('secretModalHint')}</p>
        </div>
        {!!error && <p className="dv-vault-said" role="alert" data-bad="">{error}</p>}
        <div className="dv-vault-acts">
          <button type="button" className="dv-btn dv-btn--ghost dv-hit" onClick={onClose} disabled={busy}>
            {t('cancel')}
          </button>
          <button type="submit" className="dv-btn dv-btn--primary dv-hit" disabled={!value || busy} data-secret-send="">
            {t('secretModalSend')}
          </button>
        </div>
      </form>
    </Modal>
  );
}
