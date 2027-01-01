import { useEffect, useRef, useState } from 'react';
import { C, R, SHADOW } from '../lib/theme';
import { Icon, P } from '../ui/kit';
import { Modal } from './Modal';
import { GroupNameDialog } from './GroupDialogs';
import { Btn } from '../ui/kit';
import { bareTitle } from '../lib/format';
import type { Chat, Group } from '../lib/protocol';
import { t } from '../lib/i18n';

interface Entry {
  label: string;
  icon: string;
  danger?: boolean;
  /** Entries that swap the menu for a modal of their own must survive the
   *  click — closing here would unmount the modal before it ever painted. */
  keepOpen?: boolean;
  onPick: () => void;
}

function Sheet({ entries, groups, people, chat, onMove, onOwner, onNewGroup, onClose }: {
  entries: Entry[];
  groups: Group[];
  people: string[];
  chat: Chat;
  onMove: (groupId: string | null) => void;
  onOwner: (name: string) => void;
  onNewGroup: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [moving, setMoving] = useState(false);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  const row = (label: string, icon: string, onPick: () => void, danger?: boolean, on?: boolean) => (
    <button
      key={label} type="button" onClick={onPick}
      style={{
        display: 'flex', alignItems: 'center', gap: 10, width: '100%', height: 34,
        padding: '0 12px', background: 'transparent', border: 'none', cursor: 'pointer',
        textAlign: 'left', color: danger ? C.danger : C.text,
      }}
      onMouseEnter={(e) => { e.currentTarget.style.background = C.surface3; }}
      onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; }}
    >
      <Icon path={icon} size={14} color={danger ? C.danger : C.mute} />
      <span style={{ flex: 1, fontSize: 13 }}>{label}</span>
      {on && <Icon path={P.check} size={13} color={C.ok} />}
    </button>
  );

  return (
    <div
      ref={ref}
      style={{
        position: 'absolute', top: 42, right: 12, width: 232, zIndex: 40,
        background: C.surface, border: `1px solid ${C.borderStrong}`, borderRadius: R.card,
        padding: '6px 0', boxShadow: SHADOW.pop,
      }}
    >
      {moving ? (
        <>
          <div style={{ fontSize: 11, color: C.mute, padding: '4px 12px 6px' }}>{t('moveToGroup')}</div>
          {row(t('ungrouped'), P.folder, () => { onMove(null); onClose(); }, false, !chat.group_id && !chat.project_id)}
          {groups.map((g) => row(g.name, P.folder, () => { onMove(g.id); onClose(); }, false, chat.group_id === g.id))}
          {/* The group this chat belongs in may not exist yet, and this is
              where somebody finds that out. */}
          {row(t('chatMenuNewGroup'), P.plus, onNewGroup)}
          <div style={{ height: 1, background: C.border, margin: '6px 0' }} />
          {row(t('chatMenuBack'), P.chevronLeft, () => setMoving(false))}
        </>
      ) : (
        <>
          {entries.map((e) => row(e.label, e.icon, () => { e.onPick(); if (!e.keepOpen) onClose(); }, e.danger))}
          <div style={{ height: 1, background: C.border, margin: '6px 0' }} />
          {row(t('chatMenuMoveToGroup'), P.folder, () => setMoving(true))}
          {/* On a computer two people use, a chat can be handed to the other
              one — the only way a chat from before there were people gets to
              whoever it was really for. */}
          {people.length > 1 && people
            .filter((p) => p !== (chat.owner && people.includes(chat.owner) ? chat.owner : people[0]))
            .map((p) => row(t('chatMenuGiveTo', { p }), P.users, () => { onOwner(p); onClose(); }))}
        </>
      )}
    </div>
  );
}

/** Deleting a chat takes its history off the computer, which is said before it
 *  happens. The chat's own menu and its row in the list both ask it, so it is
 *  one dialog rather than two that drift. */
export function DeleteChatDialog({ onDelete, onClose }: {
  onDelete: () => unknown;
  onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await onDelete();
      onClose();
    } catch (e: any) {
      setError(e?.message ?? t('terminalThatDidNotWork'));
      setBusy(false);
    }
  };

  return (
    <Modal onClose={onClose} width={440}>
      <div style={{ padding: 20 }}>
        <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 8 }}>{t('deleteChat')}</div>
        <div style={{ fontSize: 13, color: C.mute, lineHeight: '19px', marginBottom: error ? 10 : 16 }}>
          {t('chatDeleteWholeHistory')}
        </div>
        {error && <div role="alert" style={{ fontSize: 12, color: C.danger, marginBottom: 12 }}>{error}</div>}
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <Btn onClick={onClose}>{t('cancel')}</Btn>
          <Btn kind="danger" disabled={busy} onClick={() => { void submit(); }}>{t('delete')}</Btn>
        </div>
      </div>
    </Modal>
  );
}

export function ChatMenu({ chat, groups, people = [], onUpdate, onNewGroup, onDelete, onClose }: {
  chat: Chat;
  groups: Group[];
  /** Who shares the computer this chat is on. */
  people?: string[];
  onUpdate: (patch: Record<string, any>) => unknown;
  /** Make a group by this name and put this chat in it. */
  onNewGroup: (name: string) => Promise<unknown>;
  onDelete: () => unknown;
  onClose: () => void;
}) {
  const [renaming, setRenaming] = useState(false);
  // The name as the header and the list show it, not with the project in front.
  const [title, setTitle] = useState(() => bareTitle(chat.title, chat.cwd, chat.project));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [grouping, setGrouping] = useState(false);

  const apply = (patch: Record<string, any>) => {
    Promise.resolve(onUpdate(patch)).catch((e) => window.alert(e?.message ?? t('terminalThatDidNotWork')));
  };

  const entries: Entry[] = [
    { label: t('rename'), icon: P.gear, keepOpen: true, onPick: () => setRenaming(true) },
    {
      label: chat.pinned ? t('unpin') : t('pin'),
      icon: P.bolt,
      onPick: () => apply({ pinned: chat.pinned ? 0 : 1 }),
    },
    {
      label: chat.archived ? t('unarchive') : t('archive'),
      icon: P.layout,
      onPick: () => apply({ archived: chat.archived ? 0 : 1 }),
    },
    { label: t('deleteChat'), icon: P.x, danger: true, keepOpen: true, onPick: () => setConfirming(true) },
  ];

  if (renaming) {
    const submitRename = async () => {
      if (busy) return;
      setBusy(true);
      setError(null);
      try {
        await onUpdate({ title: title.trim() || chat.title });
        onClose();
      } catch (e: any) {
        setError(e?.message ?? t('terminalThatDidNotWork'));
        setBusy(false);
      }
    };
    return (
      <Modal onClose={onClose} width={440}>
        <form
          onSubmit={(e) => { e.preventDefault(); void submitRename(); }}
          style={{ padding: 20 }}
        >
          <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 12 }}>{t('chatMenuRenameChat')}</div>
          <input
            autoFocus name="chat-title"
            value={title} onChange={(e) => setTitle(e.target.value)}
            style={{
              width: '100%', boxSizing: 'border-box', height: 38, padding: '0 12px',
              background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.input,
              outline: 'none', fontSize: 14, color: C.text, marginBottom: error ? 8 : 16,
            }}
          />
          {error && <div role="alert" style={{ fontSize: 12, color: C.danger, marginBottom: 12 }}>{error}</div>}
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <Btn onClick={onClose}>{t('cancel')}</Btn>
            <Btn kind="primary" type="submit" disabled={busy}>{t('save')}</Btn>
          </div>
        </form>
      </Modal>
    );
  }

  if (confirming) {
    return <DeleteChatDialog onDelete={onDelete} onClose={onClose} />;
  }

  if (grouping) {
    return <GroupNameDialog title={t('newGroupTitle')} confirm={t('chatMenuCreate')} onSubmit={onNewGroup} onClose={onClose} />;
  }

  return (
    <Sheet
      entries={entries} groups={groups} people={people} chat={chat}
      // Daily is out of every group and every product: a chat the computer
      // filed under a product would otherwise stay listed there.
      onMove={(groupId) => apply(groupId ? { group_id: groupId } : { group_id: null, project_id: '' })}
      onOwner={(name) => apply({ owner: name })}
      onNewGroup={() => setGrouping(true)}
      onClose={onClose}
    />
  );
}
