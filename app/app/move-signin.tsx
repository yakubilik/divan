import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useStore, useT } from '../src/store';
import { em, useColors } from '../src/theme';
import { BackBar, Button, Card, Icon, Label, Note, Radio, Spinner, Text } from '../src/components/ui';
import { alert } from '../src/components/overlay';
import { callHost } from '../src/reach';
import { clearCleanup, cleanupComputer, cleanupSource, finishCleanup, IMPORT_TIMEOUT_MS, readCleanup,
         type SignInCleanup } from '../src/signin-cleanup';
import type { CliAccount, Provider } from '../src/protocol';
import { TOOL_NAMES } from '../src/protocol';


/** One signed-in account on some other paired computer. */
type Source = { hostId: string; hostName: string; account: CliAccount };
type Step = 'idle' | 'export' | 'import' | 'verify' | 'cleanup';

/** How often the computer is asked whether a sign-in whose import went
 *  unanswered has landed there after all. */
const LOOK_EVERY_MS = 4000;

/** The import's answer was lost — the line dropped, or the computer was still
 *  proving the sign-in when the phone stopped waiting — and the computer may
 *  have gone on and installed it. Its account is read until the import would
 *  have ended whatever happened: signed in now, where it was not before (or as
 *  somebody else), is the sign-in moved. */
async function landedAnyway(targetId: string, before: CliAccount | undefined, began: number): Promise<boolean> {
  for (;;) {
    try {
      await useStore.getState().loadAccounts();
      const a = (useStore.getState().accounts ?? []).find((x) => x.id === targetId);
      if (a?.logged_in && (!before?.logged_in || a.detail !== before.detail)) return true;
    } catch { /* not back yet: the next look */ }
    if (Date.now() - began > IMPORT_TIMEOUT_MS) return false;
    await new Promise((r) => setTimeout(r, LOOK_EVERY_MS));
  }
}

export default function MoveSignIn() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const T = useT();
  const c = useColors();
  const { provider, id } = useLocalSearchParams<{ provider?: Provider; id?: string }>();
  const { hosts, activeHostId, host, hostInfo, createAccount } = useStore();
  const [sources, setSources] = useState<Source[]>([]);
  const [scanning, setScanning] = useState(true);
  const [picked, setPicked] = useState<string | null>(null);
  const [step, setStep] = useState<Step>('idle');
  const [pending, setPending] = useState<SignInCleanup | null>(null);
  const [cleanupLoaded, setCleanupLoaded] = useState(false);
  const [cleanupError, setCleanupError] = useState(false);
  const [cleanupReload, setCleanupReload] = useState(0);
  const moving = useRef(false);
  // A move goes on after the screen is left, and its end must not close
  // whatever screen the person went to instead.
  const mounted = useRef(true);
  const verifyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const here = hostInfo?.name?.replace('.local', '') || host?.name || T('computer');

  const others = hosts.filter((h) => h.id !== activeHostId);

  useEffect(() => {
    let alive = true;
    setCleanupLoaded(false);
    setPending(null);
    setCleanupError(false);
    if (activeHostId) readCleanup(activeHostId, hosts).then((saved) => {
      if (alive) { setPending(saved); setCleanupLoaded(true); }
    }).catch(() => {
      if (alive) { setCleanupError(true); setCleanupLoaded(true); }
    });
    return () => { alive = false; };
  }, [activeHostId, cleanupReload]);

  // Every other computer is asked what it is signed in to. One that is off or
  // unreachable simply contributes nothing — it must not hold up the list.
  useEffect(() => {
    let alive = true;
    (async () => {
      const found: Source[] = [];
      await Promise.all(others.map(async (h) => {
        try {
          const r = await callHost<{ accounts: CliAccount[] }>(h, 'account.list', {});
          for (const a of r.accounts) {
            if ((!provider || a.provider === provider) && a.logged_in) found.push({ hostId: h.id, hostName: h.name, account: a });
          }
        } catch {}
      }));
      if (alive) {
        setSources(found);
        setScanning(false);
        if (found.length === 1) setPicked(`${found[0].hostId}:${found[0].account.id}`);
      }
    })();
    return () => { alive = false; };
  }, [hosts.length, activeHostId, provider]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; if (verifyTimer.current) clearTimeout(verifyTimer.current); };
  }, []);

  async function cleanup(saved: SignInCleanup) {
    setStep('cleanup');
    try {
      const source = cleanupSource(saved, hosts);
      if (!source || !activeHostId) throw new Error(T('moveSourceUnavailable'));
      await finishCleanup(activeHostId, saved, source);
      setPending(null);
      alert(T('moveDone'), T('moveDoneBody', { label: here, host: saved.sourceHostName }));
      if (mounted.current) router.back();
    } catch (e: any) {
      alert(T('moveCleanupPending'), `${T('moveCleanupBody', { host: saved.sourceHostName })}\n\n${e?.message ?? ''}`);
    } finally {
      setStep('idle');
    }
  }

  const move = useCallback(async (src: Source) => {
    const srcHost = hosts.find((h) => h.id === src.hostId);
    if (!srcHost || moving.current || pending || cleanupError || !cleanupLoaded) return;
    moving.current = true;
    const prov = src.account.provider;
    setStep('export');
    try {
      const exported = await callHost<{ credentials: Record<string, unknown>; label: string; cleanup_protocol?: number; cleanup_token?: string }>(
        srcHost, 'account.export', { account_id: src.account.id, cleanup_protocol: 1 });
      // Older daemons may ignore the request field. Require an explicit proof
      // before creating or importing anything on the destination.
      if (exported.cleanup_protocol !== 1 || typeof exported.cleanup_token !== 'string'
          || !/^[0-9a-f]{64}$/.test(exported.cleanup_token)) throw new Error(T('moveCleanupUpgrade'));

      // Into the account this screen was opened from, or a new one named after
      // the source. Never into the computer's own built-in account.
      let targetId = typeof id === 'string' ? id : '';
      if (!targetId) {
        const created = await createAccount(prov, src.account.is_default ? src.hostName : src.account.label);
        targetId = created.id;
      }

      // One request both writes the sign-in and proves it works here; the
      // proving is the part that takes time.
      setStep('import');
      verifyTimer.current = setTimeout(() => setStep((s) => (s === 'import' ? 'verify' : s)), 700);
      const before = (useStore.getState().accounts ?? []).find((a) => a.id === targetId);
      const began = Date.now();
      let r: { verified: boolean; verify_error?: string | null };
      try {
        r = await useStore.getState().importSignIn(targetId, exported.credentials);
      } catch (e: any) {
        // No answer is not a no: the computer is asked what it holds now.
        if (e?.code !== 'offline' || !(await landedAnyway(targetId, before, began))) throw e;
        r = { verified: true, verify_error: null };
      }
      if (verifyTimer.current) clearTimeout(verifyTimer.current);
      if (!r.verified) {
        alert(T('moveFailed'), `${r.verify_error ?? ''}\n\n${T('moveKeptSource', { host: src.hostName })}`.trim());
        setStep('idle');
        return;
      }
      const saved = { sourceHostId: src.hostId, sourceHostName: src.hostName, sourceComputer: cleanupComputer(srcHost),
        sourceAccountId: src.account.id, targetAccountId: targetId, cleanupToken: exported.cleanup_token };
      setPending(saved);
      await cleanup(saved);
    } catch (e: any) {
      if (verifyTimer.current) clearTimeout(verifyTimer.current);
      alert(T('moveFailed'), e?.message ?? '');
      setStep('idle');
    } finally {
      moving.current = false;
    }
  }, [hosts, id, host?.name, pending, cleanupError, cleanupLoaded, activeHostId]); // eslint-disable-line react-hooks/exhaustive-deps

  function acknowledgeCleanup() {
    const target = activeHostId;
    if (!target || moving.current) return;
    alert(T('moveCleanupReview'), T('moveCleanupReviewBody'), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('moveCleanupReviewed'), onPress: () => {
        if (moving.current) return;
        moving.current = true;
        setStep('cleanup');
        void clearCleanup(target).then(() => {
          if (useStore.getState().activeHostId !== target) return;
          setPending(null);
          setCleanupError(false);
        }).catch((e) => alert(T('moveFailed'), e.message)).finally(() => {
          moving.current = false;
          setStep('idle');
        });
      } },
    ]);
  }

  function confirm() {
    const src = sources.find((s) => `${s.hostId}:${s.account.id}` === picked);
    if (!src) return;
    alert(T('moveConfirm'), T('moveConfirmBody', { host: src.hostName, label: src.account.is_default ? T('useDefaultAccount') : src.account.label }), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('moveButton'), onPress: () => void move(src) },
    ]);
  }

  const busy = step !== 'idle';
  const src = sources.find((s) => `${s.hostId}:${s.account.id}` === picked);
  const order: Step[] = ['export', 'import', 'verify', 'cleanup'];
  const at = order.indexOf(step);
  const st = (i: number): 'done' | 'now' | 'later' => (at > i ? 'done' : at === i ? 'now' : 'later');

  return (
    <View style={{ flex: 1, backgroundColor: c.bg, paddingTop: insets.top }}>
      <BackBar onPress={() => router.back()} />
      <ScrollView contentContainerStyle={{ flexGrow: 1 }}>
        <View style={{ paddingTop: 4, paddingHorizontal: 20, paddingBottom: 14 }}>
          <Text style={{ fontSize: 26, fontWeight: '600', letterSpacing: em(26, -0.02), lineHeight: 30 }}>{T('moveSignIn')}</Text>
        </View>
        <Note icon="warning" style={{ marginHorizontal: 16 }}>{T('moveWarn')}</Note>
        <View style={{ paddingTop: 16, paddingHorizontal: 16, gap: 6 }}>
          <Label style={{ paddingTop: 10 }}>{T('moveSource')}</Label>
          <Card>
            {scanning ? (
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 14, paddingHorizontal: 14 }}>
                <Spinner />
                <Text style={{ fontSize: 14, color: c.muted }}>{T('moveLoadingHost')}</Text>
              </View>
            ) : others.length === 0 || sources.length === 0 ? (
              <View style={{ paddingVertical: 14, paddingHorizontal: 14 }}>
                <Text style={{ fontSize: 14, color: c.muted }}>{others.length === 0 ? T('moveNoHosts') : T('moveNoAccounts')}</Text>
              </View>
            ) : sources.map((s, i) => {
              const key = `${s.hostId}:${s.account.id}`;
              const name = s.account.is_default ? T('ownShort') : s.account.label;
              return (
                <Pressable key={key} disabled={busy || !!pending} onPress={() => setPicked(key)}
                  style={[{ flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 11, paddingHorizontal: 14 },
                    i < sources.length - 1 && { borderBottomWidth: 1, borderBottomColor: c.line }]}>
                  <Radio on={picked === key} />
                  <View style={{ flex: 1, minWidth: 0, gap: 2 }}>
                    <Text numberOfLines={1} style={{ fontSize: 15 }}>
                      {s.hostName} · {s.account.is_default ? name : <Text style={{ fontWeight: '600' }}>{name}</Text>}
                    </Text>
                    <Text numberOfLines={1} style={{ fontSize: 12, color: c.muted }}>
                      {[TOOL_NAMES[s.account.provider], s.account.detail].filter(Boolean).join(' · ')}
                    </Text>
                  </View>
                </Pressable>
              );
            })}
          </Card>
        </View>

        {busy && src && !pending && (
          <View style={{ paddingTop: 16, paddingHorizontal: 20, gap: 8 }}>
            <Line state={st(0)} text={at > 0 ? T('moveExported', { host: src.hostName }) : T('moveExporting', { host: src.hostName })} />
            <Line state={st(1)} text={T('moveImported', { host: here })} />
            <Line state={st(2)} text={T('moveVerifying')} />
          </View>
        )}

        {cleanupError && <Note icon="warning" style={{ marginHorizontal: 16, marginTop: 16 }}>{T('moveCleanupUnreadable')}</Note>}
        {pending && <Note icon="warning" style={{ marginHorizontal: 16, marginTop: 16 }}>{T('moveCleanupBody', { host: pending.sourceHostName })}</Note>}

        <View style={{ marginTop: 'auto', paddingTop: 24, paddingHorizontal: 16, paddingBottom: insets.bottom + 10 }}>
          <Button title={busy ? T('moveWorking') : cleanupError ? T('tryAgain') : pending ? T('moveRetryCleanup') : T('moveButton')} kind={busy ? 'busy' : 'primary'}
            onPress={cleanupError ? () => setCleanupReload((n) => n + 1) : pending ? () => { if (!moving.current) { moving.current = true; void cleanup(pending).finally(() => { moving.current = false; }); } } : confirm}
            disabled={busy || !cleanupLoaded || (!cleanupError && !pending && !picked)} />
          {(pending || cleanupError) && <Button title={T('moveCleanupReview')} kind="outline"
            onPress={acknowledgeCleanup} disabled={busy} style={{ marginTop: 12 }} />}
        </View>
      </ScrollView>
    </View>
  );
}

function Line({ state, text }: { state: 'done' | 'now' | 'later'; text: string }) {
  const c = useColors();
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
      {state === 'done' ? <Icon name="check" size={18} color={c.ok} /> : state === 'now' ? <View style={{ width: 18, alignItems: 'center' }}><Spinner /></View> : <View style={{ width: 18 }} />}
      <Text style={{ fontSize: 14, fontWeight: state === 'now' ? '600' : '400', color: state === 'later' ? c.faint : c.ink }}>{text}</Text>
    </View>
  );
}
