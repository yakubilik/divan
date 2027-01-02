import { useCallback } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { ownerOf } from './chat-list';
import { alert, prompt, replaceMenu, type MenuItem } from './components/overlay';
import type { Chat, Group } from './protocol';
import { useStore, useT } from './store';

const NOBODY = { names: [] as string[], me: null };
const NO_GROUPS: Group[] = [];

export interface ChatMenuOptions {
  /** Called after archiving an unarchived chat completes. */
  onArchived?: (chat: Chat) => void;
  /** Called right before `deleteChat` runs when Delete is confirmed. */
  onDeleted?: (chat: Chat) => void;
  /** Screen-specific rows added after the shared actions. */
  extra?: (chat: Chat) => MenuItem[];
}

/** A chat's own menu on the phone: the panel's `ChatMenu`, entry for entry and
 *  in its order, shared between the list and an open conversation. */
export function useChatMenu(options: ChatMenuOptions = {}) {
  const T = useT();
  const groups = useStore((s) => s.groups) ?? NO_GROUPS;
  const chatView = useStore((s) => s.prefs?.chatView);
  const people = useStore((s) => s.people) ?? NOBODY;
  const { updateChat, deleteChat, createGroup, setPrefs } = useStore(useShallow((s) => ({
    updateChat: s.updateChat, deleteChat: s.deleteChat, createGroup: s.createGroup, setPrefs: s.setPrefs,
  })));
  const err = useCallback((e: any) => alert(T('error'), e?.message ?? String(e)), [T]);

  function newGroup(then?: (id: string) => Promise<void> | void) {
    prompt({
      title: T('newGroupTitle'), message: then ? undefined : T('newGroupHint'),
      placeholder: T('groupName'), confirm: T('create'), cancel: T('cancel'),
      submit: async (n) => {
        if (!n.trim()) return T('groupNameEmpty');
        const g = await createGroup(n.trim().slice(0, 60));
        // A new group is invisible in the flat view, which would read as the
        // tap having done nothing. Show the view that can hold it.
        if (chatView !== 'grouped') await setPrefs?.({ chatView: 'grouped' });
        await then?.(g.id);
      },
    });
  }

  function archiveChat(chat: Chat) {
    const archiving = !chat.archived;
    void updateChat(chat.id, { archived: archiving ? 1 : 0 } as any)
      .then(() => { if (archiving) options.onArchived?.(chat); })
      .catch(err);
  }

  function confirmDelete(chat: Chat) {
    alert(T('deleteChat'), T('deleteChatBody'), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('delete'), style: 'destructive', onPress: () => {
          options.onDeleted?.(chat);
          void deleteChat(chat.id).catch(err);
        } },
    ]);
  }

  /** Where a chat can go, in the web's order (`ChatMenu.tsx`): Daily, every
   *  group, a new one. */
  function moveItems(chat: Chat, back?: () => void): MenuItem[] {
    return [
      ...(back ? [{ kind: 'back' as const, label: T('moveToGroup'), onPress: back }] : []),
      // Daily is out of every group and every product, for good: a chat the
      // computer filed under a product would otherwise stay there.
      { label: T('noGroup'), checked: !chat.group_id && !chat.project_id, onPress: () => void updateChat(chat.id, { group_id: null, project_id: '' }).catch(err) },
      ...groups.map((g) => ({ label: g.name, checked: g.id === chat.group_id, onPress: () => void updateChat(chat.id, { group_id: g.id } as any).catch(err) })),
      { label: T('newGroupAction'), icon: 'add', onPress: () => newGroup((id) => updateChat(chat.id, { group_id: id } as any)) },
    ];
  }

  function chatItems(chat: Chat): MenuItem[] {
    const names = people.names;
    const owner = names.length > 1 ? ownerOf(chat, names) : null;
    const tail = options.extra ? options.extra(chat) : [];
    return [
      { label: T('rename'), icon: 'edit', onPress: () => prompt({
          title: T('renameChat'), value: chat.title, placeholder: T('chatName'), confirm: T('save'), cancel: T('cancel'),
          submit: async (t) => { await updateChat(chat.id, { title: t.trim() || chat.title } as any); },
        }) },
      { label: chat.pinned ? T('unpin') : T('pin'), icon: chat.pinned ? 'keep_off' : 'keep', onPress: () => void updateChat(chat.id, { pinned: chat.pinned ? 0 : 1 } as any).catch(err) },
      { label: chat.archived ? T('unarchive') : T('archiveAction'), icon: chat.archived ? 'unarchive' : 'inventory_2', onPress: () => archiveChat(chat) },
      { label: T('deleteChat'), icon: 'delete', danger: true, onPress: () => confirmDelete(chat) },
      { kind: 'divider' },
      { label: T('moveToGroupMore'), icon: 'folder_open', submenu: true, onPress: () => replaceMenu(moveItems(chat, () => replaceMenu(chatItems(chat)))) },
      // On a computer two people use, a chat can be handed to the other one.
      ...(owner ? names.filter((p) => p !== owner).map((p) => ({
        label: T('giveTo', { name: p }), icon: 'group', onPress: () => void updateChat(chat.id, { owner: p } as any).catch(err) })) : []),
      ...tail,
    ];
  }

  return { chatItems, moveItems, newGroup, archiveChat, confirmDelete, err };
}
