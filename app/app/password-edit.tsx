import React, { useEffect, useRef, useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useT } from '../src/store';
import { useTokens } from '../src/theme';
import { errText } from '../src/i18n';
import { client } from '../src/ws';
import {
  collectionLabel, generatePassword, savePayload, useVault, type VaultCollection, type VaultItem,
} from '../src/vault';
import { Button, EmptyState, FieldRow, Group, ListRow, RowButton } from '../src/components/divan';
import { PageHead } from '../src/components/machine';
import { BackRow } from '../src/components/waiting';
import { Shell } from '../src/components/shell';
import { Text } from '../src/components/text';
import { alert, measure, openMenu } from '../src/components/overlay';
import { behindVaultDoor } from '../src/components/vault-door';

/** A new item for the vault, or a change to one (`?id=`): a name, the username,
 *  the password — typed, or generated on the phone — the address, the notes,
 *  and for a new one who it is shared with. Saved, it goes back to the page it
 *  came from, which asks the computer for the list again as it comes back. */
export default behindVaultDoor(function PasswordEdit() {
  const T = useT();
  const { id } = useLocalSearchParams<{ id?: string }>();
  const { list, online } = useVault();
  const item = id ? list?.items.find((it) => it.id === id) ?? null : null;
  if (id && !item) {
    return (
      <Shell place="machine">
        <EmptyState title={T(list ? 'pwGone' : 'acLoading')} />
      </Shell>
    );
  }
  return <Form item={item} collections={list?.collections ?? []} online={online} />;
});

function Form({ item, collections, online }: { item: VaultItem | null; collections: VaultCollection[]; online: boolean }) {
  const router = useRouter();
  const T = useT();
  const t = useTokens();
  const [name, setName] = useState(item?.name ?? '');
  const [username, setUsername] = useState(item?.username ?? '');
  const [password, setPassword] = useState('');
  const [shown, setShown] = useState(false);
  const [uri, setUri] = useState(item?.uri ?? '');
  // An item's notes come only with its password, so a change reads them first
  // and keeps the password out of it. Until they are read there is no box to
  // type them over in, and notes that could not be read are not sent at all.
  const [notes, setNotes] = useState<string | null>(item?.has_notes ? null : '');
  const notesBefore = useRef('');
  // What the form was filled from. The list is read again as the form comes
  // into view, and a change made elsewhere since is no change made here: a
  // field is sent only when it differs from what this form started with.
  const base = useRef(item).current;
  const [notesFailed, setNotesFailed] = useState(false);
  const [collection, setCollection] = useState('');
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const shareRef = useRef<View>(null);

  useEffect(() => {
    if (!item?.has_notes) return;
    let live = true;
    client.call<{ notes?: string }>('vault.reveal', { id: item.id }).then((r) => {
      if (!live) return;
      notesBefore.current = String(r?.notes ?? '');
      setNotes(notesBefore.current);
    }).catch(() => { if (live) setNotesFailed(true); });
    return () => { live = false; };
  }, [item?.id, item?.has_notes]);

  const leave = () => (router.canGoBack() ? router.back() : router.replace('/passwords'));
  const ready = !!name.trim() && online && !busy;

  const generate = () => {
    try { setPassword(generatePassword()); setShown(true); } catch { alert(T('error'), T('pwNoRandom')); }
  };

  // Only the collections this account may write into; an item does not move
  // between the account's own vault and a collection once it is saved.
  const targets = collections.filter((c) => !c.read_only);
  const chosen = targets.find((c) => c.id === collection);
  const shareText = item
    ? (item.shared ? item.collections.join(', ') || T('pwShared') : T('pwOnlyMe'))
    : chosen ? collectionLabel(chosen) : T('pwOnlyMe');
  const pickShare = async () => {
    const anchor = await measure(shareRef);
    openMenu({ anchor, align: 'right', items: [
      { label: T('pwOnlyMe'), checked: !collection, onPress: () => setCollection('') },
      ...targets.map((c) => ({ label: collectionLabel(c), checked: c.id === collection, onPress: () => setCollection(c.id) })),
    ] });
  };

  const save = async () => {
    if (!ready) return;
    const data = savePayload({ name, username, password, uri, notes, collection }, base, notesBefore.current);
    // A change that changed nothing has nothing to send.
    if (item && Object.keys(data).length === 1) { leave(); return; }
    setBusy(true);
    setFailed(null);
    try {
      await client.call('vault.save', data);
      leave();
    } catch (e: any) {
      setFailed(errText(e?.code, e?.message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Shell place="machine">
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
        <ScrollView keyboardShouldPersistTaps="handled"
          contentContainerStyle={{ flexGrow: 1, paddingTop: 8, paddingHorizontal: 16, paddingBottom: 32, gap: 10 }}>
          <BackRow label={T('cancel')} onPress={leave} style={{ paddingHorizontal: 4 }} />
          <PageHead title={item ? item.name : T('pwNew')} lines={2} style={{ marginTop: 6, marginBottom: 2 }} />
          <Group>
            <FieldRow first label={T('pwName')} value={name} onChange={setName} />
            <FieldRow label={T('pwUsername')} value={username} onChange={setUsername} />
            <FieldRow label={T('pwPassword')} value={password} onChange={setPassword}
              placeholder={item?.has_password ? T('pwKeep') : undefined}
              secret shown={shown} onShow={() => setShown((v) => !v)}
              right={<RowButton label={T('pwGenerate')} onPress={generate} />} />
            <FieldRow label={T('pwAddress')} value={uri} onChange={setUri} placeholder="https://" />
            {notes === null
              ? <ListRow boxed chevron={false} title={T('pwNotes')} note={notesFailed ? T('pwNotesKept') : T('acLoading')}
                  noteLines={2} />
              : <FieldRow label={T('pwNotes')} value={notes} onChange={setNotes} multiline />}
          </Group>
          <Group>
            <View ref={shareRef} collapsable={false}>
              <ListRow first boxed title={T('pwShareWith')} monoMeta={false} meta={shareText}
                note={item ? T('pwShareFixed') : null} chevron={!item && targets.length > 0}
                onPress={!item && targets.length ? () => void pickShare() : undefined} />
            </View>
          </Group>
          {!!(failed || !online) && (
            <Text style={{ fontSize: 12.5, lineHeight: 12.5 * 1.4, color: failed ? t.red : t.ink3, paddingHorizontal: 4 }}>
              {failed || T('hintOffline')}
            </Text>
          )}
          <View style={{ marginTop: 'auto', paddingTop: 14 }}>
            <Button label={busy ? T('pwSaving') : T('save')} tall onPress={() => void save()}
              style={ready ? undefined : { opacity: 0.4 }} />
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </Shell>
  );
}
