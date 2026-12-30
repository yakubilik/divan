/** Passwords (Machine › Settings › Passwords, `/machine/passwords`): the
 *  person's vault on the computer the Machine place's picker holds. A list with
 *  not one password in it, an item opened to read, copy or change, and a new
 *  one written.
 *
 *  The contract is `vault.*` (docs/PROTOCOL.md, "Passwords"). The daemon holds
 *  the keys and decrypts; a password crosses the socket only on `vault.reveal`,
 *  and lands in the state of the one view that asked for it, which lets go of
 *  it when it closes or after `REVEAL_MS`, whichever comes first. Nothing here
 *  writes it to a store, the address or the console.
 *
 *  A computer set up to mail a code answers `vault_locked` until it is typed in
 *  (`Unlock`), and again ten minutes later. What is being written in the form
 *  stays under the question.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Modal, ModalHead } from '../components/Modal';
import { copyForAMinute, copyText } from '../lib/clipboard';
import { useFleet } from '../lib/fleet';
import { t } from '../lib/i18n';
import {
  collectionLabel, keepUnlock, linkOf, matching, newPassword, REVEAL_MS, unlockOf,
  type VaultCollection, type VaultItem, type VaultList, type VaultSecret,
} from '../lib/vault';
import { Card, EmptyState, Monogram, Row, SectionHeader, Select } from '../ui/divan';
import { Icon, P } from '../ui/kit';

type Load =
  | { state: 'loading' }
  | { state: 'ok'; list: VaultList }
  /** No `[vault]` on this computer: nothing went wrong, there is just no vault. */
  | { state: 'none' }
  | { state: 'failed'; message: string };

type Open =
  | { kind: 'view'; item: VaultItem }
  | { kind: 'add' }
  /** `notes` is what the item holds now, read when Edit was pressed: the list
   *  never carries notes, and a form that started them empty would erase them.
   *  Null where they could not be read: the form leaves them out. */
  | { kind: 'edit'; item: VaultItem; notes: string | null };

/** A request about this computer's vault, with what the code opened. */
type Call = <T>(type: string, data?: Record<string, unknown>) => Promise<T>;

const DOTS = '•'.repeat(12);

export function Passwords({ hostKey }: { hostKey: string }) {
  const [last, setLoad] = useState<Load>({ state: 'loading' });
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState<Open | null>(null);
  const [locked, setLocked] = useState(false);
  const load = locked ? { state: 'locked' as const } : last;
  /** The question over a form, until it is put aside. */
  const [asking, setAsking] = useState(false);

  // An item being read closes with the vault; a form keeps what was typed.
  const lock = useCallback(() => {
    setLocked(true);
    setAsking(true);
    setOpen((o) => (o?.kind === 'view' ? null : o));
  }, []);
  const call = useCallback<Call>(async (type, data = {}) => {
    const held = unlockOf(hostKey);
    try {
      return await useFleet.getState().call(hostKey, type, held ? { ...data, unlock: held.unlock } : data);
    } catch (e: any) {
      if (e?.code === 'vault_locked') lock();
      throw e;
    }
  }, [hostKey, lock]);

  // A read after a save keeps the list on screen until the new one is in.
  const read = useCallback(async () => {
    try {
      const r = await call<Partial<VaultList>>('vault.list');
      setLoad({ state: 'ok', list: { items: r?.items ?? [], collections: r?.collections ?? [], unreadable: r?.unreadable ?? 0 } });
    } catch (e: any) {
      setLoad(e?.code === 'vault_not_set_up' ? { state: 'none' } : { state: 'failed', message: e?.message || t('error') });
    }
  }, [call]);
  useEffect(() => { void read(); }, [read]);
  // Locked again when its time is up, whether or not anybody asks for anything.
  useEffect(() => {
    const held = locked ? null : unlockOf(hostKey);
    if (!held) return;
    const h = window.setTimeout(lock, held.until - Date.now());
    return () => window.clearTimeout(h);
  }, [hostKey, locked, lock]);
  const opened = (unlock: string, seconds: number) => {
    keepUnlock(hostKey, unlock, seconds);
    setLocked(false);
    setLoad((l) => (l.state === 'ok' ? l : { state: 'loading' }));
    void read();
  };
  const unlock = <Unlock call={call} onOpened={opened} />;

  const list = load.state === 'ok' ? load.list : null;
  const shown = useMemo(() => (list ? matching(list.items, query) : []), [list, query]);
  const done = () => { setOpen(null); void read(); };
  const add = (
    <button type="button" className="dv-btn dv-btn--primary dv-hit" data-vault-add="" onClick={() => setOpen({ kind: 'add' })}>
      <Icon path={P.plus} color="currentColor" />{t('vaultNew')}
    </button>
  );

  return (
    // In the Machine place's page column, which brings the scroll and the
    // padding, under the computer picker.
    <div className="dv-vault" data-passwords={load.state} style={{ display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0 }}>
      <SectionHeader kind="page" title={t('shellPasswords')} />
      {load.state === 'locked' && !open && <EmptyState title={t('vaultLocked')} body={unlock} style={{ padding: '8px 0' }} />}
      {load.state === 'loading' && <p className="dv-vault-said">{t('vaultReading')}</p>}
      {!!list?.items.length && (
        <div className="dv-vault-bar">
          <input type="search" className="dv-vault-search" data-vault-search="" value={query}
            aria-label={t('vaultSearch')} placeholder={t('vaultSearch')} onChange={(e) => setQuery(e.target.value)} />
          {add}
        </div>
      )}

      {load.state === 'none' && <EmptyState title={t('vaultNotSetUp')} style={{ padding: '8px 0' }} />}
      {load.state === 'failed' && (
        <EmptyState title={t('vaultCouldNotRead')} body={load.message} style={{ padding: '8px 0' }}
          actions={(
            <button type="button" className="dv-btn dv-hit" data-vault-retry=""
              onClick={() => { setLoad({ state: 'loading' }); void read(); }}>{t('tryAgain')}</button>
          )} />
      )}
      {!!list && !list.items.length && <EmptyState title={t('vaultEmpty')} actions={add} style={{ padding: '8px 0' }} />}
      {!!list?.items.length && (shown.length ? (
        <Card inset={false}>
          {shown.map((item, n) => (
            // A row that becomes the first is drawn anew: `first` drops its
            // top border, and a border taken away under `border: none` hands
            // the button its default one back.
            <Row key={n === 0 ? `${item.id}:first` : item.id} first={n === 0} lead={<Monogram name={item.name} size={32} />}
              title={item.name} note={item.username || undefined} chevron
              right={item.shared ? <SharedMark item={item} /> : null}
              onClick={() => setOpen({ kind: 'view', item })} />
          ))}
        </Card>
      ) : <p className="dv-vault-said">{t('vaultNoMatch', { q: query.trim() })}</p>)}
      {!!list?.unreadable && (
        <p className="dv-meta" data-vault-unreadable="" style={{ margin: '0 4px' }}>
          {list.unreadable === 1 ? t('vaultOneUnreadable') : t('vaultNUnreadable', { n: list.unreadable })}
        </p>
      )}

      {open?.kind === 'view' && (
        // Not into the form when reading the notes is what found it locked.
        <ItemView call={call} item={open.item} onClose={() => setOpen(null)} onGone={done}
          onEdit={(notes) => setOpen((o) => o && { kind: 'edit', item: open.item, notes })} />
      )}
      {(open?.kind === 'add' || open?.kind === 'edit') && (
        <ItemForm call={call} item={open.kind === 'edit' ? open.item : null}
          notes={open.kind === 'edit' ? open.notes : ''} collections={last.state === 'ok' ? last.list.collections : []}
          onSaved={done} onClose={() => setOpen(null)} />
      )}
      {locked && asking && !!open && (
        <Modal onClose={() => setAsking(false)} width={400}>
          <ModalHead title={t('vaultLocked')} onClose={() => setAsking(false)} />
          <div className="dv-vault-form">{unlock}</div>
        </Modal>
      )}
    </div>
  );
}

/** The code that opens the vault: mailed when it is asked for, never by just
 *  coming to the page, and sent as soon as its sixth digit is in. */
function Unlock({ call, onOpened }: { call: Call; onOpened: (unlock: string, seconds: number) => void }) {
  /** Where the last code went, as much of the address as the computer says. */
  const [to, setTo] = useState('');
  const [wait, setWait] = useState(0);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  useEffect(() => {
    if (!wait) return;
    const h = window.setTimeout(() => setWait(wait - 1), 1000);
    return () => window.clearTimeout(h);
  }, [wait]);

  const attempt = async (what: () => Promise<void>) => {
    setBusy(true);
    setRefused('');
    try {
      await what();
    } catch (e: any) {
      setRefused(e?.message || t('error'));
      if (e?.code === 'vault_code_expired') setWait(0);
    } finally {
      setCode('');
      setBusy(false);
    }
  };
  const send = () => attempt(async () => {
    const r = await call<{ to: string; resend_in: number }>('vault.code');
    setTo(r.to);
    setWait(r.resend_in);
  });
  const type = (typed: string) => {
    const digits = typed.replace(/\D/g, '').slice(0, 6);
    setCode(digits);
    if (digits.length === 6) {
      void attempt(async () => {
        const r = await call<{ unlock: string; seconds: number }>('vault.unlock', { code: digits });
        onOpened(r.unlock, r.seconds);
      });
    }
  };

  return (
    <div className="dv-vault-unlock" data-vault-unlock={to ? 'sent' : 'ask'}>
      <p>{to ? t('vaultCodeSent', { to }) : t('vaultLockedBody')}</p>
      {!!to && (
        <div className="dv-field">
          <label htmlFor="vault-code">{t('vaultCode')}</label>
          <input id="vault-code" name="vault-code" autoFocus inputMode="numeric" autoComplete="one-time-code"
            readOnly={busy} value={code} onChange={(e) => type(e.target.value)} />
        </div>
      )}
      {!!refused && <p className="dv-vault-said" role="alert" data-bad="">{refused}</p>}
      <button type="button" className={`dv-btn dv-hit${to ? '' : ' dv-btn--primary'}`} data-vault-send=""
        disabled={busy || wait > 0} onClick={() => void send()}>
        {!to ? t('vaultSendCode') : wait ? t('vaultSendAgainIn', { n: wait }) : t('vaultSendAgain')}
      </button>
    </div>
  );
}

/** Which collections a shared item is in, by name. */
function sharedIn(item: VaultItem): string {
  return item.collections.length ? `${t('vaultShared')} · ${item.collections.join(', ')}` : t('vaultShared');
}

function SharedMark({ item }: { item: VaultItem }) {
  return (
    <span className="dv-vault-shared" data-vault-shared="" title={sharedIn(item)}>
      <Icon path={P.users} size={13} color="currentColor" />
      <span>{item.collections.join(', ') || t('vaultShared')}</span>
    </span>
  );
}

function IconButton({ label, icon, onClick, disabled, ...data }: {
  label: string; icon: string; onClick: () => void; disabled?: boolean; [data: `data-${string}`]: string;
}) {
  return (
    <button type="button" className="dv-icon-btn dv-hit" aria-label={label} title={label}
      disabled={disabled} onClick={onClick} {...data}>
      <Icon path={icon} color="currentColor" />
    </button>
  );
}

/** One item, read. Its password and notes are fetched on the first reveal or
 *  copy and held only here. An item whose collection hides its password from
 *  this account offers neither: the daemon would refuse (`vault_hidden`), and
 *  its notes come only with the password. */
function ItemView({ call, item, onEdit, onGone, onClose }: {
  call: Call; item: VaultItem;
  /** Null: the notes could not be read, and the form leaves them out. */
  onEdit: (notes: string | null) => void;
  /** It went to the trash. */
  onGone: () => void;
  onClose: () => void;
}) {
  const [secret, setSecret] = useState<VaultSecret | null>(null);
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const link = linkOf(item.uri);
  const hidden = item.view_password === false;

  // Let go on time, whether or not anybody is still looking.
  useEffect(() => {
    if (!secret) return;
    const h = window.setTimeout(() => { setSecret(null); setShown(false); }, REVEAL_MS);
    return () => window.clearTimeout(h);
  }, [secret]);
  useEffect(() => {
    if (!said || said.bad) return;
    const h = window.setTimeout(() => setSaid(null), 1800);
    return () => window.clearTimeout(h);
  }, [said]);

  const reveal = async (): Promise<VaultSecret | null> => {
    if (secret) return secret;
    setBusy(true);
    try {
      const r = await call<Partial<VaultSecret>>('vault.reveal', { id: item.id });
      const got = { password: String(r?.password ?? ''), notes: String(r?.notes ?? '') };
      setSecret(got);
      return got;
    } catch (e: any) {
      setSaid({ text: e?.message || t('error'), bad: true });
      return null;
    } finally {
      setBusy(false);
    }
  };
  // Hidden again is dropped again: the next look asks the computer.
  const toggle = async () => {
    if (shown) { setShown(false); setSecret(null); return; }
    if (await reveal()) { setShown(true); setSaid(null); }
  };
  const copy = async (what: 'username' | 'password') => {
    const text = what === 'username' ? item.username : (await reveal())?.password;
    if (text == null) return;
    const copied = await (what === 'password' ? copyForAMinute : copyText)(text);
    setSaid(copied ? { text: t('copied') } : { text: t('shareChiCouldNotCopy'), bad: true });
  };
  // The notes are read to be shown in the form; where they cannot be, the
  // form goes without them and they stay as they are.
  const edit = async () => {
    onEdit(!item.has_notes ? '' : hidden ? null : (await reveal())?.notes ?? null);
  };
  const remove = async () => {
    setBusy(true);
    try {
      await call('vault.delete', { id: item.id });
      onGone();
    } catch (e: any) {
      setSaid({ text: e?.message || t('error'), bad: true });
      setDeleting(false);
      setBusy(false);
    }
  };

  const open = shown && !!secret;
  // The eye is on the password; an item with only notes has it there.
  const eye = (
    <IconButton label={open ? t('vaultHide') : t('vaultShow')} icon={open ? P.eyeOff : P.eye}
      disabled={busy} onClick={() => void toggle()} data-vault-reveal="" />
  );
  return (
    <Modal onClose={onClose} width={480}>
      <ModalHead title={item.name} subtitle={item.shared ? sharedIn(item) : undefined} onClose={onClose} />
      <div className="dv-vault-item" data-vault-item={item.id}>
        <dl className="dv-vault-fields">
          {!!item.username && (
            <div>
              <dt>{t('vaultUsername')}</dt>
              <dd>
                <span className="v" data-vault-username="">{item.username}</span>
                <IconButton label={t('vaultCopy')} icon={P.copy} onClick={() => void copy('username')} data-vault-copy="username" />
              </dd>
            </div>
          )}
          {item.has_password && (
            <div>
              <dt>{t('vaultPassword')}</dt>
              <dd>
                <span className="v" data-secret="" data-vault-password={open ? 'shown' : 'hidden'}>
                  {open ? secret!.password : DOTS}
                </span>
                {!hidden && eye}
                {!hidden && (
                  <IconButton label={t('vaultCopy')} icon={P.copy} disabled={busy}
                    onClick={() => void copy('password')} data-vault-copy="password" />
                )}
              </dd>
            </div>
          )}
          {!!item.uri && (
            <div>
              <dt>{t('vaultAddress')}</dt>
              <dd>
                {link
                  ? <a className="v" href={link} target="_blank" rel="noopener noreferrer" data-vault-link="">{item.uri}</a>
                  : <span className="v">{item.uri}</span>}
              </dd>
            </div>
          )}
          {item.has_notes && !hidden && (
            <div>
              <dt>{t('vaultNotes')}</dt>
              <dd>
                {open
                  ? <span className="v" data-notes="" data-vault-notes="">{secret!.notes}</span>
                  : <span className="v" data-quiet="">{t('vaultNotesHidden')}</span>}
                {!item.has_password && eye}
              </dd>
            </div>
          )}
        </dl>
        {hidden && <p className="dv-vault-said" data-vault-hidden="">{t('errVaultHidden')}</p>}
        {!!said && <p className="dv-vault-said" role="status" data-bad={said.bad ? '' : undefined}>{said.text}</p>}
        {item.edit && (deleting ? (
          <div className="dv-glass dv-confirm" role="group" aria-label={t('vaultDelete')}>
            <p>{t('vaultDeleteBody', { name: item.name })}</p>
            <div className="dv-vault-acts">
              <button type="button" className="dv-btn dv-hit" onClick={() => setDeleting(false)}>{t('cancel')}</button>
              <button type="button" className="dv-btn dv-btn--ghost dv-btn--danger dv-hit" disabled={busy}
                data-vault-delete="confirm" onClick={() => void remove()}>{t('vaultDelete')}</button>
            </div>
          </div>
        ) : (
          <div className="dv-vault-acts">
            <button type="button" className="dv-btn dv-btn--ghost dv-btn--danger dv-hit" data-vault-delete=""
              onClick={() => setDeleting(true)}>
              <Icon path={P.trash} color="currentColor" />{t('vaultDelete')}
            </button>
            <button type="button" className="dv-btn dv-hit" disabled={busy} data-vault-edit="" onClick={() => void edit()}>
              <Icon path={P.pencil} color="currentColor" />{t('vaultEdit')}
            </button>
          </div>
        ))}
      </div>
    </Modal>
  );
}

/** A new item, or one being changed. On a change only what was changed is
 *  sent, and an empty password field is the password left as it is. Where an
 *  item is shared is chosen when it is made: the daemon does not move one. */
function ItemForm({ call, item, notes: notesNow, collections, onSaved, onClose }: {
  call: Call; item: VaultItem | null; notes: string | null; collections: VaultCollection[];
  onSaved: () => void; onClose: () => void;
}) {
  // Notes that could not be read are not in the form, so never sent.
  const start = { name: item?.name ?? '', username: item?.username ?? '', uri: item?.uri ?? '', notes: notesNow ?? '' };
  const [name, setName] = useState(start.name);
  const [username, setUsername] = useState(start.username);
  const [password, setPassword] = useState('');
  const [uri, setUri] = useState(start.uri);
  const [notes, setNotes] = useState(start.notes);
  const [share, setShare] = useState('');
  const [plain, setPlain] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');

  const now = { name, username, uri, notes };
  const changed = (Object.keys(start) as (keyof typeof start)[]).filter((k) => now[k] !== start[k]);
  const dirty = !!changed.length || !!password || !!share;
  const ready = !!name.trim() && !busy && (!item || dirty);

  // Where it is shared, as a choice: every collection this account may write
  // into for a new item, and for one being changed only where it already is.
  const options = item
    ? [{ key: '', label: item.shared ? sharedIn(item) : t('vaultOnlyMe') }]
    : [{ key: '', label: t('vaultOnlyMe') },
       ...collections.filter((c) => !c.read_only).map((c) => ({ key: c.id, label: collectionLabel(c) }))];

  const save = async () => {
    if (!ready) return;
    const data: Record<string, string> = {};
    if (item) {
      data.id = item.id;
      for (const k of changed) data[k] = now[k];
    } else {
      for (const k of Object.keys(now) as (keyof typeof now)[]) if (now[k]) data[k] = now[k];
      if (share) data.collection_id = share;
    }
    if (password) data.password = password;
    setBusy(true);
    setRefused('');
    try {
      await call('vault.save', data);
      onSaved();
    } catch (e: any) {
      // Locked is asked about over the form; the next Save sends this again.
      setRefused(e?.code === 'vault_locked' ? '' : e?.message || t('error'));
      setBusy(false);
    }
  };

  return (
    // What has been typed is not thrown away by a press beside the dialog.
    <Modal onClose={onClose} width={520} pinned={busy || dirty}>
      <ModalHead title={item ? t('vaultEditTitle', { name: item.name }) : t('vaultNew')} onClose={onClose} />
      <form className="dv-vault-form" data-vault-form={item ? 'edit' : 'add'}
        onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div className="dv-field">
          <label htmlFor="vault-name">{t('vaultName')}</label>
          <input id="vault-name" name="vault-name" required autoFocus autoComplete="off" value={name}
            onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="dv-field">
          <label htmlFor="vault-username">{t('vaultUsername')}</label>
          <input id="vault-username" name="vault-username" autoComplete="off" spellCheck={false} value={username}
            onChange={(e) => setUsername(e.target.value)} />
        </div>
        <div className="dv-field">
          <label htmlFor="vault-password">{t('vaultPassword')}</label>
          <div className="dv-vault-pw">
            <input id="vault-password" name="vault-password" type={plain ? 'text' : 'password'} autoComplete="new-password"
              spellCheck={false} value={password} aria-describedby={item ? 'vault-password-kept' : undefined}
              onChange={(e) => setPassword(e.target.value)} />
            <IconButton label={plain ? t('vaultHide') : t('vaultShow')} icon={plain ? P.eyeOff : P.eye}
              onClick={() => setPlain(!plain)} data-vault-plain="" />
            <button type="button" className="dv-btn dv-hit" data-vault-generate=""
              onClick={() => { setPassword(newPassword()); setPlain(true); }}>{t('vaultGenerate')}</button>
          </div>
          {!!item && <p className="dv-vault-hint" id="vault-password-kept">{t('vaultPasswordKept')}</p>}
        </div>
        <div className="dv-field">
          <label htmlFor="vault-uri">{t('vaultAddress')}</label>
          <input id="vault-uri" name="vault-uri" inputMode="url" autoComplete="off" spellCheck={false} value={uri}
            onChange={(e) => setUri(e.target.value)} />
        </div>
        {notesNow == null ? (
          <div className="dv-field">
            <span>{t('vaultNotes')}</span>
            <p className="dv-vault-hint" data-vault-notes-kept="">{t('vaultNotesKept')}</p>
          </div>
        ) : (
          <div className="dv-field">
            <label htmlFor="vault-notes">{t('vaultNotes')}</label>
            <textarea id="vault-notes" name="vault-notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
          </div>
        )}
        <div className="dv-field" data-vault-share="">
          <span>{t('vaultShareWith')}</span>
          <Select value={item ? '' : share} options={options} onChange={setShare} label={t('vaultShareWith')}
            disabled={!!item} width={480} />
        </div>
        {!!refused && <p className="dv-vault-said" role="alert" data-bad="">{refused}</p>}
        <div className="dv-vault-acts">
          <button type="button" className="dv-btn dv-btn--ghost dv-hit" onClick={onClose}>{t('cancel')}</button>
          <button type="submit" className="dv-btn dv-btn--primary dv-hit" disabled={!ready} data-vault-save="">{t('save')}</button>
        </div>
      </form>
    </Modal>
  );
}
