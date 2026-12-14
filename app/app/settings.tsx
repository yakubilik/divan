import React from 'react';
import { ScrollView, View } from 'react-native';
import { useRouter } from 'expo-router';
import { useStore, useT } from '../src/store';
import { useTokens } from '../src/theme';
import { Group, ListRow, Switch, Tap } from '../src/components/divan';
import { MachineTabs, PageHead } from '../src/components/machine';
import { Shell } from '../src/components/shell';
import { newChatsNow } from '../src/compose';
import { TOOL_NAMES } from '../src/protocol';
import { Text } from '../src/components/text';
import { alert, measure, openMenu } from '../src/components/overlay';
import { LANG_PREFS, type Key, type LangPref } from '../src/i18n';
import app from '../app.json';

/** Each language setting's label (Settings › Language). */
const LANG_LABEL: Record<string, Key> = {
  system: 'langSystem', en: 'langEn', tr: 'langTr',
};

/** Machine › Settings: what a new chat starts as, in one row that opens its
 *  sheet, then this phone and when it is told something, then the version.
 *
 *  What belongs to one computer (its folder, its archive, its LAN shortcut,
 *  its software) is inside that computer's card on the Computers tab, and the
 *  tools are the grid under the cards; the sign-ins are the Accounts tab
 *  (approved mockups, 8 Dec 2026). */
export default function Settings() {
  const router = useRouter();
  const T = useT();
  const t = useTokens();
  const accounts = useStore((s) => s.accounts);
  const defaults = useStore((s) => s.defaults);
  const prefs = useStore((s) => s.prefs);
  const device = useStore((s) => s.device);
  const setPrefs = useStore((s) => s.setPrefs);
  const setDevicePrefs = useStore((s) => s.setDevicePrefs);
  const authenticate = useStore((s) => s.authenticate);
  const authAvailable = useStore((s) => s.authAvailable);
  const catalog = useStore((s) => s.catalog);
  const daemonVersion = useStore((s) => s.hostInfo?.daemon_version);

  async function toggleFaceId(key: 'faceIdLaunch' | 'faceIdBypass', v: boolean) {
    if (!authAvailable) return;
    if (!v) { const ok = await authenticate(T('authToDisable')); if (!ok) return; }
    await setPrefs(key === 'faceIdLaunch' ? { faceIdLaunch: v, faceIdLaunchChosen: true } : { [key]: v });
  }
  const err = (e: any) => alert(T('error'), e.message);

  const now = newChatsNow(catalog, defaults, accounts ?? []);
  const modelLabel = now.models.find((m) => m.id === now.model)?.label ?? now.model ?? T('stNoModel');
  const accountLabel = now.accounts.find((a) => a.value === now.account)?.label ?? (now.account || T('stOwnAccount'));
  const langRef = React.useRef<View>(null);
  const langNow: LangPref = prefs.lang ?? 'system';
  const pickLang = async () => {
    const anchor = await measure(langRef);
    openMenu({ anchor, align: 'right', items: LANG_PREFS.map((v) => ({
      label: T(LANG_LABEL[v]), checked: v === langNow, onPress: () => void setPrefs({ lang: v }) })) });
  };
  const version = [`Divan ${app.expo.version}`, daemonVersion ? `daemon ${daemonVersion}` : null]
    .filter(Boolean).join(' · ');

  return (
    <Shell place="machine">
      <ScrollView contentContainerStyle={{ flexGrow: 1, paddingTop: 8, paddingHorizontal: 16,
                                           paddingBottom: 40, gap: 10 }}>
        <MachineTabs here="settings" />
        <PageHead title={T('settings')} style={{ marginTop: 6, marginBottom: 2 }} />

        <Group label={T('stNewChats')}>
          <ListRow first boxed monoMeta={false}
            title={[TOOL_NAMES[now.tool] ?? now.tool, modelLabel, now.perm].join(' · ')}
            note={accountLabel}
            onPress={() => router.push({ pathname: '/model-sheet', params: { defaults: '1' } })} />
        </Group>

        <Group label={T('sgThisPhone')}>
          <View ref={langRef} collapsable={false}>
            <ListRow first boxed title={T('language')} monoMeta={false} meta={T(LANG_LABEL[langNow])}
              onPress={() => void pickLang()} />
          </View>
          <ListRow boxed chevron={false} title={T('faceIdLaunch')}
            right={<Switch label={T('faceIdLaunch')} disabled={!authAvailable} value={authAvailable && prefs.faceIdLaunch} onChange={(v) => void toggleFaceId('faceIdLaunch', v)} />} />
          <ListRow boxed chevron={false} title={T('faceIdBypass')}
            right={<Switch label={T('faceIdBypass')} disabled={!authAvailable} value={authAvailable && prefs.faceIdBypass} onChange={(v) => void toggleFaceId('faceIdBypass', v)} />} />
        </Group>

        <Group label={T('sgNotifyWhen')}>
          <ListRow first boxed chevron={false} title={T('pushApproval')}
            right={<Switch label={T('pushApproval')} value={device?.push_approval ?? true}
              onChange={(v) => void setDevicePrefs({ push_approval: v }).catch(err)} />} />
          <ListRow boxed chevron={false} title={T('pushDone')}
            right={<Switch label={T('pushDone')} value={device?.push_done ?? true}
              onChange={(v) => void setDevicePrefs({ push_done: v }).catch(err)} />} />
        </Group>

        {/* A development build opens the design system's own screen from here. */}
        <Tap onPress={__DEV__ ? () => router.push('/divan-gallery') : undefined}
          label={__DEV__ ? T('divanParts') : undefined} style={{ alignItems: 'center', paddingVertical: 10 }}>
          <Text mono style={{ fontSize: 12, color: t.ink3 }}>{version}</Text>
        </Tap>
      </ScrollView>
    </Shell>
  );
}
