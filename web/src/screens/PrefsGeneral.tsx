/** General preferences: new-chat defaults and browser-local appearance, language and dictation. */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { T, useTheme } from '../lib/theme';
import { Button, Choice, Select } from '../ui/divan';
import { useFleet, type HostSlot } from '../lib/fleet';
import { defaultAgent, hostDefaults, providerDefaults, resolveDefaults, usePrefs } from '../lib/prefs';
import { listAgents } from '../lib/actions';
import { modelEfforts, modelRows } from '../lib/model-settings';
import {
  availability, cloudSpeechAllowed, setCloudSpeechAllowed, dictateEngine, dictateLang, install, langChoices, langName,
  setDictateEngine, setDictateLang, support, type Availability, type EnginePref,
} from '../lib/dictate';
import { LANG_LABEL, LANG_PREFS, langPref, setLangPref, t } from '../lib/i18n';
import { talkLang } from '../lib/talk';
import { useLang } from '../lib/use-lang';
import { PROVIDERS, TOOL_NAMES, type Agent } from '../lib/protocol';
import { accountName, Aside, Column, Columns, Group, PageHead, Setting } from './PrefsParts';

/** What the New chat dialog opens with. The tool, agent, account, model,
 *  effort and permissions are this panel's own (`usePrefs`); the folder is the
 *  computer's and is on its card under Computers. */
function NewChatGroup({ hostKey, slot }: { hostKey: string; slot: HostSlot }) {
  const { refreshAccounts } = useFleet();
  const defaults = usePrefs((s) => hostDefaults(s.defaults, hostKey));
  const setDefaults = usePrefs((s) => s.setDefaults);
  const setProviderDefaults = usePrefs((s) => s.setProviderDefaults);
  const online = slot.status === 'online';

  // account.list shells out to the CLIs, so it is asked for once and only
  // re-asked when something needs it.
  useEffect(() => {
    if (online && (!slot.accounts.length || slot.accountsError) && !slot.loading.accounts) {
      refreshAccounts(hostKey).catch(() => {});
    }
  }, [hostKey, online, slot.lastOnline]);

  const provider = defaults.provider;
  const pc = slot.catalog?.[provider] ?? null;
  const accounts = useMemo(
    () => slot.accounts.filter((a) => a.provider === provider && (a.logged_in || a.is_default)),
    [slot.accounts, provider],
  );
  // What New chat would open with right now, stored answers and all.
  const now = resolveDefaults(providerDefaults(defaults, provider), pc, accounts);
  const installed = PROVIDERS.filter((p) => slot.catalog?.[p]);
  const models = modelRows(pc);
  const efforts = modelEfforts(pc, now.model);
  const absent = online ? t('preferenNoneOnThisComputer') : t('preferenTheComputerIsOffline');
  // Which agents exist is a question for that computer and that sign-in, so the
  // list is read again when either changes. Only what was installed through
  // the app: the same list the New chat dialog offers.
  const [agents, setAgents] = useState<Agent[] | null>(null);
  useEffect(() => {
    if (!online) { setAgents(null); return undefined; }
    let alive = true;
    setAgents(null);
    listAgents(hostKey, now.account_id || null, undefined, provider)
      .then((r: any) => { if (alive) setAgents(((r?.agents ?? []) as Agent[]).filter((a) => a.installed)); })
      .catch(() => { if (alive) setAgents([]); });
    return () => { alive = false; };
  }, [hostKey, provider, now.account_id, online]);
  const agent = defaultAgent(agents ?? [], defaults.lastAgent);

  return (
    <Group label={t('prefsNewChatsStartWith')} foot={t('prefsChipsNote')}>
      {/* A choice only where there is more than one tool to choose between. */}
      {installed.length > 1 && (
        <Setting first title={t('toolRow')}>
          <Choice
            label={t('toolRow')} value={provider}
            options={installed.map((x) => ({ key: x, label: TOOL_NAMES[x] ?? x }))}
            onChange={(x) => setDefaults(hostKey, { provider: x })}
          />
        </Setting>
      )}
      <Setting first={installed.length <= 1} title={t('accountOptions')} meta={accounts.length ? null : absent}>
        {!!accounts.length && (
          <Select
            label={t('accountOptions')} value={now.account_id ?? ''} width={200}
            options={accounts.map((a) => ({ key: a.is_default ? '' : a.id, label: accountName(a) }))}
            onChange={(v) => setProviderDefaults(hostKey, provider, { account_id: v })}
          />
        )}
      </Setting>
      <Setting title={t('modelRow')} meta={models.length ? null : absent}>
        {!!models.length && (
          <Select
            label={t('modelRow')} value={now.model ?? ''} width={200}
            options={models.map((m) => ({ key: m.id, label: m.label || m.id }))}
            onChange={(v) => setProviderDefaults(hostKey, provider, { model: v })}
          />
        )}
      </Setting>
      {!!efforts.length && (
        <Setting title={t('effortRow')}>
          <Select
            label={t('effortRow')} value={now.effort ?? ''} width={200}
            options={efforts.map((e) => ({ key: e, label: e }))}
            onChange={(e) => setProviderDefaults(hostKey, provider, { effort: e })}
          />
        </Setting>
      )}
      {pc?.default_perm_mode ? (
        // The computer decides this one, and a control that changed a word
        // nothing reads would be a lie: the mode is picked per chat.
        <Setting title={t('preferenPermissions')} meta={pc.default_perm_mode}
          tone={now.perm_mode === 'bypass' ? 'amber' : undefined} />
      ) : !!pc?.perm_modes?.length && (
        <Setting title={t('preferenPermissions')}>
          <Choice
            label={t('permRow')} value={now.perm_mode ?? ''}
            options={pc.perm_modes.map((m) => ({ key: m, label: m }))}
            onChange={(m) => setProviderDefaults(hostKey, provider, { perm_mode: m })}
          />
        </Setting>
      )}
      <Setting title={t('chatDetaAgent')} meta={agents ? null : online ? t('preferenReading') : absent}>
        {!!agents && (
          <Select
            label={t('chatDetaAgent')} value={agent?.id ?? ''} width={200}
            options={[...agents.map((a) => ({ key: a.id, label: a.label || a.name })),
                      { key: '', label: t('prefsNoAgent') }]}
            // "No agent" is a real answer and is kept as one (`null`), so it
            // is not turned back into Hermes the next time.
            onChange={(v) => setDefaults(hostKey, { lastAgent: v || null })}
          />
        )}
      </Setting>
    </Group>
  );
}

/** Dictation is this browser's, like the theme: the microphone is its, the
 *  speech model is its, and the language somebody speaks is not a fact about
 *  any of the computers in the list. Where it runs is the row the reference
 *  draws; the language, the consent to the browser's cloud service and the
 *  honest state of the engines (`lib/dictate.ts`) follow it, because they are
 *  not interchangeable and which one hears you is worth being told before you
 *  talk. */
function DictationRows() {
  const [cloud, setCloud] = useState(cloudSpeechAllowed);
  const [lang, setLang] = useState(dictateLang);
  const [engine, setEngine] = useState(dictateEngine);
  const [state, setState] = useState<Availability | null>(null);
  const [busy, setBusy] = useState(false);
  const canWhisper = useFleet((s) => Object.values(s.hosts).some((h) => h.info?.transcription));
  const talks = useFleet((s) => Object.values(s.hosts).some((h) => h.info?.transcription && h.info.talk));
  const s = support();

  const read = useCallback(() => {
    availability(lang, canWhisper, engine).then(setState);
  }, [lang, canWhisper, engine]);
  useEffect(read, [read]);

  const pick = (tag: string) => {
    setDictateLang(tag);
    setLang(tag);
  };
  const pickEngine = (e: EnginePref) => {
    setDictateEngine(e);
    setEngine(e);
  };

  const line = !s.secure
    ? t('preferenAMicrophoneNeedsA')
    : state === 'local'
      ? t('preferenIsOnThisComputer', { langName: langName(lang) })
      : state === 'downloadable'
        ? t('preferenThisBrowserCanFetch', { langName: langName(lang) })
        : state === 'cloud'
          ? t('preferenThisBrowserHasNo', { langName: langName(lang) })
          : state === 'whisper'
            ? t(talks && talkLang(lang) ? 'preferenTheComputerHearsYou' : 'preferenWhisperRunsOnThe')
            : t('preferenNothingHereCanTurn');

  return (
    <>
      {/* A choice only where there are two things to choose between. */}
      {s.secure && canWhisper && s.capture && s.speech && (
        <Setting title={t('prefsDictation')}>
          <Select
            label={t('preferenDictationRunsOn')} value={engine} width={200}
            options={[{ key: 'computer' as const, label: t('prefsOnTheComputer') },
                      { key: 'browser' as const, label: t('prefsInThisBrowser') }]}
            onChange={pickEngine}
          />
        </Setting>
      )}
      <Setting title={t('preferenDictationLanguage')}>
        <Select
          label={t('preferenDictationLanguage')} value={lang} width={200}
          options={langChoices(lang).map((tag) => ({ key: tag, label: `${langName(tag)} · ${tag}` }))}
          onChange={pick}
        />
      </Setting>
      {/* The panel's own on/off rather than a bare checkbox: it is the size of
          a fingertip on a phone, as every other answer on this page is. */}
      <Setting title={t('cloudSpeechAllow')} note={t('cloudSpeechConsent')}>
        <Choice
          label={t('cloudSpeechAllow')} value={cloud ? 'on' : 'off'}
          options={[{ key: 'off' as const, label: t('wordOff') }, { key: 'on' as const, label: t('chatPaneOn') }]}
          onChange={(v) => { setCloudSpeechAllowed(v === 'on'); setCloud(cloudSpeechAllowed()); }}
        />
      </Setting>
      <div className="dv-setting" style={{ borderTop: `1px solid ${T.line}` }}>
        <span className="dv-setting-what" style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3 }}>{line}</span>
        {state === 'downloadable' && (
          <Button
            small label={busy ? t('preferenFetching') : t('preferenFetchTheModel', { langName: langName(lang) })}
            disabled={busy}
            onClick={() => {
              setBusy(true);
              install(lang).finally(() => { setBusy(false); read(); });
            }}
          />
        )}
      </div>
    </>
  );
}

/** System (this browser's language), English or Turkish. Kept in this
 *  browser; the words of a language other than English are the computer's
 *  pack (lib/i18n.ts). */
function LanguageRow() {
  useLang();
  return (
    <Setting title={t('language')}>
      <Select
        label={t('language')} value={langPref()} width={200}
        options={LANG_PREFS.map((key) => ({ key, label: t(LANG_LABEL[key]) }))}
        onChange={(v) => setLangPref(v)}
      />
    </Setting>
  );
}

/** What is this browser's rather than any computer's: the theme, the
 *  language, dictation. */
export function AppearanceSection() {
  const { choice, set } = useTheme();
  return (
    <Group label={t('preferenThisBrowser')}>
      <Setting first title={t('preferenTheme')}>
        <Choice
          label={t('preferenTheme')} value={choice}
          options={[{ key: 'system' as const, label: t('themeSystem') },
                    { key: 'light' as const, label: t('themeLight') },
                    { key: 'dark' as const, label: t('themeDark') }]}
          onChange={(v) => set(v)}
        />
      </Setting>
      <LanguageRow />
      <DictationRows />
    </Group>
  );
}

export function GeneralSection({ hostKey, slot }: { hostKey: string | null; slot: HostSlot | null }) {
  return (
    <>
      <PageHead title={t('prefsGeneral')} />
      <Columns>
        <Column>
          {slot && hostKey ? <NewChatGroup hostKey={hostKey} slot={slot} />
            : <Aside>{t('preferenNoComputerPairedYet')}</Aside>}
        </Column>
        <Column><AppearanceSection /></Column>
      </Columns>
    </>
  );
}

