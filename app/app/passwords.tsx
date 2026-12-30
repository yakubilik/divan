import React, { useState } from 'react';
import { Pressable, ScrollView, View } from 'react-native';
import { useRouter } from 'expo-router';
import { useStore, useT } from '../src/store';
import { useNavGuard } from '../src/nav';
import { useTokens } from '../src/theme';
import { matches, useVault } from '../src/vault';
import { Button, EmptyState, Group, ListRow, RowButton } from '../src/components/divan';
import { HeadAction, PageHead } from '../src/components/machine';
import { BackRow } from '../src/components/waiting';
import { Shell } from '../src/components/shell';
import { Icon } from '../src/components/icon';
import { Text, TextInput } from '../src/components/text';
import { behindVaultDoor } from '../src/components/vault-door';

/** Settings › more › Passwords: the login items of the vault the computer
 *  signs in to (`daemon/divan/vault.py`).
 *
 *  The list carries no password and no notes — the daemon does not send them
 *  in it — so nothing on this page can show one. An item opens on its own page
 *  (`app/password.tsx`), which asks for the password when it is to be shown or
 *  copied.
 *
 *  A computer that has stopped answering shows the list it last gave, read
 *  only: nothing here can be added from it, and what an item's page needs the
 *  computer for is not offered there either. */
export default behindVaultDoor(function Passwords() {
  const router = useRouter();
  const go = useNavGuard();
  const T = useT();
  const t = useTokens();
  const hostName = useStore((s) => s.hostInfo?.name?.replace('.local', '') || s.host?.name || '');
  const { list, failure, online, connecting, reload } = useVault();
  const [q, setQ] = useState('');

  const add = () => go(() => router.push('/password-edit'));
  const open = (id: string) => go(() => router.push({ pathname: '/password', params: { id } }));
  const quiet = (s: string) => (
    <Text mono style={{ fontSize: 12, lineHeight: 12 * 1.5, color: t.ink3, paddingHorizontal: 4 }}>{s}</Text>
  );

  let body: React.ReactNode;
  if (!list && !online && !connecting) {
    body = <EmptyState title={T('cantConnect', { host: hostName || T('computer') })} body={T('hintOffline')} />;
  } else if (failure?.code === 'vault_not_set_up') {
    body = <EmptyState title={T('pwNotSetUp')} body={T('pwNotSetUpBody')} />;
  } else if (failure && !list) {
    body = <EmptyState title={T('error')} body={failure.message}
      actions={<Button label={T('tryAgain')} face="outline" onPress={() => void reload()} />} />;
  } else if (!list) {
    body = quiet(T('acLoading'));
  } else if (!list.items.length) {
    body = <EmptyState title={T('pwEmpty')} body={T('pwEmptyBody')}
      actions={online ? <Button label={T('pwNew')} icon="add" onPress={add} /> : undefined} />;
  } else {
    const found = list.items.filter((it) => matches(it, q));
    body = (
      <>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, borderRadius: 999, backgroundColor: t.s1,
                       borderWidth: 1, borderColor: q ? t.ink : t.line, paddingVertical: 8, paddingHorizontal: 12 }}>
          <Icon name="search" size={18} color={t.ink3} />
          <TextInput value={q} onChangeText={setQ} placeholder={T('pwSearch')} placeholderTextColor={t.ink3}
            autoCapitalize="none" autoCorrect={false} returnKeyType="search" style={{ flex: 1, fontSize: 14 }} />
          {!!q && (
            <Pressable accessibilityLabel={T('cancel')} onPress={() => setQ('')} hitSlop={8}>
              <Icon name="cancel" size={18} color={t.ink3} />
            </Pressable>
          )}
        </View>
        {found.length ? (
          <Group>
            {found.map((it, i) => (
              <ListRow key={it.id} first={i === 0} boxed icon="key" title={it.name} note={it.username || null}
                monoMeta={false}
                meta={it.shared ? [T('pwShared'), it.collections.join(', ')].filter(Boolean).join(' · ') : null}
                onPress={() => open(it.id)} />
            ))}
          </Group>
        ) : quiet(T('pwNoMatch', { q: q.trim() }))}
      </>
    );
  }

  return (
    <Shell place="machine">
      <ScrollView keyboardShouldPersistTaps="handled"
        contentContainerStyle={{ flexGrow: 1, paddingTop: 8, paddingHorizontal: 16, paddingBottom: 32, gap: 10 }}>
        <BackRow label={T('mSettings')} style={{ paddingHorizontal: 4 }}
          onPress={() => (router.canGoBack() ? router.back() : router.replace('/settings'))} />
        <PageHead title={T('pwTitle')} count={list?.items.length || null} style={{ marginTop: 6, marginBottom: 2 }}
          right={online && list && !failure ? <HeadAction label={T('pwAdd')} onPress={add} /> : undefined} />
        {/* What is on this page is a copy: said once, over it. */}
        {!online && !!list && quiet(T('pwOfflineCopy'))}
        {/* A refresh that failed over a list already shown keeps the list. */}
        {!!failure && !!list && failure.code !== 'vault_not_set_up' && (
          <Group>
            <ListRow first boxed chevron={false} wash="red" icon="error" title={T('error')} note={failure.message}
              noteLines={3} right={<RowButton label={T('tryAgain')} onPress={() => void reload()} />} />
          </Group>
        )}
        {body}
        {!!list?.unreadable && quiet(T('pwUnreadable', { n: list.unreadable }))}
      </ScrollView>
    </Shell>
  );
});
