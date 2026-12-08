import { useMemo, useState } from 'react';
import { C, R } from '../lib/theme';
import { Icon, P, Radio, Label } from '../ui/kit';
import { Modal, ModalHead } from './Modal';
import { ModelGroups } from './ModelGroups';
import {
  FIELD_LABEL, accountName, fieldRows, fieldValue, type Field,
} from '../lib/fields';
import type { Catalog, Chat, CliAccount, LimitWindow, Project } from '../lib/protocol';
import { t } from '../lib/i18n';

export type { Field };
export { accountName };

export function FieldSheet({ field, chat, catalog, projects, accounts, accountsLoading, accountsError, limits, busy, onPick, onClose }: {
  field: Field;
  chat: Chat;
  catalog: Catalog | null;
  projects: Project[];
  accounts: CliAccount[];
  /** `account.list` is being asked right now. */
  accountsLoading?: boolean;
  /** Why the last `account.list` failed: said here, so an empty sheet does
   *  not read as a computer with no accounts. */
  accountsError?: string | null;
  limits: Record<string, LimitWindow[]>;
  /** A turn is running; moving the chat now would cut it off. */
  busy: boolean;
  onPick: (value: string | null) => void;
  onClose: () => void;
}) {
  const [query, setQuery] = useState('');

  const rows = useMemo(
    () => fieldRows(field, { chat, catalog, projects, accounts, limits, query }),
    [field, catalog, projects, accounts, limits, chat.provider, chat.model, query],
  );

  const current = fieldValue(field, chat);

  // Moving a chat to another account starts a new thread there: a resume id
  // belongs to one account's transcript store, and the daemon drops it on the
  // way over. That is a whole conversation's memory, so it is said first.
  const pick = (value: string) => {
    if (field !== 'account_id') { onPick(value); onClose(); return; }
    if (value === current) { onClose(); return; }
    if (busy) {
      window.alert(t('fieldSheATurnIsRunning'));
      return;
    }
    const ok = window.confirm(
      t('fieldSheCarryOnInThis')
      + t('fieldSheThisChatStaysBut'),
    );
    if (!ok) return;
    onPick(value || null);
    onClose();
  };

  return (
    <Modal onClose={onClose} width={560}>
      <ModalHead
        title={FIELD_LABEL[field]}
        subtitle={<span>{chat.title || t('newChat')}{' '}{t('fieldSheAppliesImmediately')}</span>}
        onClose={onClose}
      />
      {field === 'cwd' && (
        <div style={{ padding: 12, borderBottom: `1px solid ${C.border}` }}>
          <div style={{
            display: 'flex', alignItems: 'center', gap: 8, height: 34, padding: '0 10px',
            background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.input,
          }}>
            <Icon path={P.search} size={14} color={C.mute} />
            <input
              autoFocus name="folder-search"
              value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder={t('fieldSheSearchFolders')}
              style={{ flex: 1, background: 'transparent', border: 'none', outline: 'none', fontSize: 13, color: C.text }}
            />
            <span style={{ fontSize: 11, color: C.faint }}>{t('fieldSheFolders', { length: rows.length })}</span>
          </div>
        </div>
      )}
      <div style={{ overflowY: 'auto' }}>
        {field === 'model' && rows.length ? (
          // The chat's own tool as the pickers draw it: its first models, and More.
          <ModelGroups catalog={catalog} only={chat.provider} chosen={{ provider: chat.provider, model: chat.model }}
            row={(_, m) => (
              <Radio key={m.id} label={m.label || m.id} hint={m.hint} right={m.id}
                on={m.id === current} onPick={() => pick(m.id)} />
            )} />
        ) : rows.map((r) => (
          <Radio
            key={r.value} label={r.label} hint={r.hint} right={r.right}
            on={r.value === current} onPick={() => pick(r.value)}
          />
        ))}
        {field === 'account_id' && accountsError && !accountsLoading && (
          <div role="alert" data-accounts-error style={{ padding: '12px 16px', fontSize: 13, color: C.danger }}>
            {t('fieldSheTheAccountsCouldNot', { accountsError })}
          </div>
        )}
        {!rows.length && field === 'account_id' && accountsLoading && (
          <div style={{ padding: 24, fontSize: 13, color: C.mute, textAlign: 'center' }}>
            {t('moveLoadingHost')}
          </div>
        )}
        {!rows.length && !(field === 'account_id' && (accountsLoading || accountsError)) && (
          <div style={{ padding: 24, fontSize: 13, color: C.mute, textAlign: 'center' }}>
            {t('fieldSheNothingToChooseThe')}
          </div>
        )}
      </div>
      {field === 'cwd' && (
        <div style={{ padding: '10px 16px', borderTop: `1px solid ${C.border}` }}>
          <Label>{t('fieldSheOnlyFoldersUnderThe')}</Label>
        </div>
      )}
      {field === 'account_id' && (
        <div style={{ padding: '10px 16px', borderTop: `1px solid ${C.border}` }}>
          <Label>{t('fieldSheAnotherSignInIs')}</Label>
        </div>
      )}
    </Modal>
  );
}
