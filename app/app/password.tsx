import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Linking, ScrollView, View } from 'react-native';
import { useFocusEffect, useLocalSearchParams, useRouter } from 'expo-router';
import { useT } from '../src/store';
import { useNavGuard } from '../src/nav';
import { useTokens } from '../src/theme';
import { errText } from '../src/i18n';
import { client } from '../src/ws';
import { safeUrl } from '../src/widgets';
import { REVEAL_MS, useVault, type Secret } from '../src/vault';
import { EmptyState, Group, RowButton, Tap } from '../src/components/divan';
import { PageHead } from '../src/components/machine';
import { BackRow } from '../src/components/waiting';
import { Shell } from '../src/components/shell';
import { Icon } from '../src/components/icon';
import { Text } from '../src/components/text';
import { alert } from '../src/components/overlay';
import { copyForAMinute } from '../src/components/secret-chip';
import { behindVaultDoor } from '../src/components/vault-door';

/** What stands for a password nobody asked to see. Not its length: the list
 *  does not know it, and a row of dots that did would say it. */
const DOTS = '••••••••••••';

/** One item of the vault: its name, its username, its password as dots, its
 *  address and — once the password is shown — its notes, which come with it.
 *
 *  The password is asked of the computer (`vault.reveal`) only when it is to be
 *  shown or copied, and lives only in this screen's state: hidden again after
 *  `REVEAL_MS`, and gone with the screen. A copy goes through the same
 *  clipboard the chat's key chips use, which empties itself a minute later.
 *
 *  Changing an item and moving it to the trash are offered only where this
 *  account may (`edit`), and only while the computer answers. */
export default behindVaultDoor(function Password() {
  const router = useRouter();
  const go = useNavGuard();
  const T = useT();
  const t = useTokens();
  const { id } = useLocalSearchParams<{ id?: string }>();
  const { list, online } = useVault();
  const item = list?.items.find((it) => it.id === id) ?? null;
  const [secret, setSecret] = useState<Secret | null>(null);
  const [busy, setBusy] = useState<'show' | 'copy' | 'trash' | null>(null);
  const [copied, setCopied] = useState<'username' | 'password' | null>(null);

  useEffect(() => {
    if (!secret) return;
    const h = setTimeout(() => setSecret(null), REVEAL_MS);
    return () => clearTimeout(h);
  }, [secret]);
  // Let go when the screen goes out of view: the item may be changed from the
  // screen in front of it, and a copy on the way back would be of the old one.
  // An answer still on its way then is dropped as it lands.
  const views = useRef(0);
  useFocusEffect(useCallback(() => () => { views.current++; setSecret(null); }, []));
  useEffect(() => {
    if (!copied) return;
    const h = setTimeout(() => setCopied(null), 1800);
    return () => clearTimeout(h);
  }, [copied]);

  const fail = (e: any) => alert(T('error'), errText(e?.code, e?.message));
  const reveal = async (): Promise<Secret> => {
    const r = await client.call<Secret>('vault.reveal', { id });
    return { password: String(r?.password ?? ''), notes: String(r?.notes ?? '') };
  };
  const show = async () => {
    if (secret) { setSecret(null); return; }
    setBusy('show');
    const view = views.current;
    try {
      const got = await reveal();
      if (view === views.current) setSecret(got);
    } catch (e) { fail(e); } finally { setBusy(null); }
  };
  // Copied without being shown: what was asked for goes to the clipboard and
  // nowhere else.
  const copyPassword = async () => {
    setBusy('copy');
    try {
      await copyForAMinute(secret ? secret.password : (await reveal()).password);
      setCopied('password');
    } catch (e) { fail(e); } finally { setBusy(null); }
  };
  const copyUsername = async () => {
    try { await copyForAMinute(item?.username ?? ''); setCopied('username'); } catch (e) { fail(e); }
  };
  const trash = () => {
    if (!item) return;
    alert(T('pwTrashTitle', { name: item.name }), T('pwTrashBody'), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('pwTrash'), style: 'destructive', onPress: async () => {
        setBusy('trash');
        try { await client.call('vault.delete', { id: item.id }); router.back(); } catch (e) { fail(e); } finally { setBusy(null); }
      } },
    ]);
  };

  const link = item ? safeUrl(item.uri) : null;
  // Show is offered wherever the answer has something in it: notes come with
  // the password, and an item can have notes and no password. An item whose
  // collection hides its password has no answer for this account at all.
  const hidden = item?.view_password === false;
  const canShow = online && !hidden && !!(item?.has_password || item?.has_notes);
  const canCopy = online && !hidden && !!item?.has_password;
  return (
    <Shell place="machine">
      <ScrollView contentContainerStyle={{ flexGrow: 1, paddingTop: 8, paddingHorizontal: 16, paddingBottom: 32, gap: 10 }}>
        <BackRow label={T('pwTitle')} style={{ paddingHorizontal: 4 }}
          onPress={() => (router.canGoBack() ? router.back() : router.replace('/passwords'))} />
        {!item ? (
          list || !online ? <EmptyState title={T('pwGone')} />
            : <Text mono style={{ fontSize: 12, color: t.ink3, paddingHorizontal: 4 }}>{T('acLoading')}</Text>
        ) : (
          <>
            <PageHead title={item.name} lines={2} style={{ marginTop: 6, marginBottom: 2 }} />
            {(item.shared || !online) && (
              <Text mono style={{ fontSize: 12, lineHeight: 12 * 1.5, color: t.ink3, paddingHorizontal: 4 }}>
                {[item.shared ? [T('pwShared'), item.collections.join(', ')].filter(Boolean).join(' · ') : '',
                  online ? '' : T('pwOfflineCopy')].filter(Boolean).join('\n')}
              </Text>
            )}
            <Group>
              <Value first label={T('pwUsername')} value={item.username || '–'}
                right={item.username ? <RowButton label={copied === 'username' ? T('copied') : T('pwCopy')}
                  onPress={() => void copyUsername()} /> : null} />
              <Value label={T('pwPassword')} quiet={hidden}
                value={hidden ? T('errVaultHidden') : secret ? secret.password || '–' : item.has_password ? DOTS : '–'}
                spaced={!secret && !hidden} lines={secret || hidden ? 0 : 1}
                right={canShow ? (
                  <View style={{ flexDirection: 'row', gap: 6 }}>
                    <RowButton label={T(secret ? 'pwHide' : 'pwShow')} busy={busy === 'show'} onPress={() => void show()} />
                    {canCopy && (
                      <RowButton label={copied === 'password' ? T('copied') : T('pwCopy')} busy={busy === 'copy'}
                        onPress={() => void copyPassword()} />
                    )}
                  </View>
                ) : null} />
              {!!item.uri && (
                <Value label={T('pwAddress')} value={item.uri} openLabel={link ? T('pwOpenAddress') : undefined}
                  onPress={link ? () => void Linking.openURL(link).catch(fail) : undefined} />
              )}
              {item.has_notes && !hidden && (
                <Value label={T('pwNotes')} value={secret ? secret.notes : T('pwNotesHidden')} quiet={!secret}
                  lines={secret ? 0 : 1} />
              )}
            </Group>
            {online && item.edit && (
              <View style={{ flexDirection: 'row', gap: 8, paddingTop: 4 }}>
                <RowButton label={T('pwEdit')} icon="edit"
                  onPress={() => go(() => router.push({ pathname: '/password-edit', params: { id: item.id } }))} />
                <RowButton label={T('pwTrash')} icon="delete" face="danger" busy={busy === 'trash'} onPress={trash} />
              </View>
            )}
          </>
        )}
      </ScrollView>
    </Shell>
  );
});

/** A field of the item, drawn as `FieldRow` draws one — Web15 W18's row with
 *  the label where a title goes and the value under it — read rather than
 *  typed into, with what can be done to it at the end. A row that opens
 *  something is pressable as a whole and ends on the mark for it. */
function Value({ label, value, right, first, quiet, spaced, lines = 1, onPress, openLabel }: {
  label: string;
  value: string;
  right?: React.ReactNode;
  first?: boolean;
  /** Grey: a sentence about the value rather than the value. */
  quiet?: boolean;
  /** Dots, set apart as a hidden box sets them. */
  spaced?: boolean;
  /** 0: as many as it takes. */
  lines?: number;
  onPress?: () => void;
  openLabel?: string;
}) {
  const t = useTokens();
  return (
    <Tap onPress={onPress} label={openLabel}
      style={[{ flexDirection: 'row', alignItems: 'center', gap: 16, paddingVertical: 14, paddingHorizontal: 20 },
              !first && { borderTopWidth: 1, borderTopColor: t.line }]}>
      <View style={{ flex: 1, minWidth: 0, gap: 3 }}>
        <Text style={{ fontSize: 13, color: t.ink3 }}>{label}</Text>
        <Text mono={!quiet} numberOfLines={lines || undefined}
          style={{ fontSize: quiet ? 13 : 15, color: quiet ? t.ink3 : t.ink, letterSpacing: spaced ? 2 : 0 }}>{value}</Text>
      </View>
      {right}
      {!!onPress && <Icon name="open_in_new" size={17} color={t.ink3} />}
    </Tap>
  );
}
