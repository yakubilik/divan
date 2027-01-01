import React, { useMemo, useRef, useState } from 'react';
import { Pressable, StyleSheet, useWindowDimensions, View } from 'react-native';
import Svg, { Circle } from 'react-native-svg';
import { useStore, useT } from '../store';
import { locale as appLocale, type Key } from '../i18n';
import { em, useColors, type Palette } from '../theme';
import { Dot, Icon, Text } from './ui';
import { alert, Layer, measure, noteClosed, type Rect } from './overlay';
import type { CliAccount, LimitWindow } from '../protocol';
import { TOOL_NAMES, type Provider } from '../protocol';

const NAME: Record<string, Key> = {
  five_hour: 'limFiveHour', seven_day: 'limWeekAll', seven_day_opus: 'limWeekOpus',
  seven_day_sonnet: 'limWeekSonnet', overage: 'limOverage',
};

/** What the tools call a tier, written the way the billing page writes it.
 *  Anything unrecognised is title-cased rather than dropped: a plan we have
 *  never heard of is still the plan the message is being charged to. */
const PLAN_NAMES: Record<string, string> = {
  max: 'Max', pro: 'Pro', plus: 'Plus', team: 'Team', enterprise: 'Enterprise',
  free: 'Free', api: 'API', business: 'Business',
};
export function planName(account: CliAccount | undefined, provider: string | undefined): string {
  const p = (account?.plan ?? '').trim();
  if (p) return PLAN_NAMES[p] ?? p.replace(/[_-]+/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase());
  // No tier from the tool — the account's own name still answers "which
  // sign-in is this", which is more than the vendor's name ever does.
  if (account && !account.is_default && account.label.trim()) return account.label.trim();
  return TOOL_NAMES[provider as Provider] ?? 'Claude';
}

/** Amber from 60 %, red from 90 %; below that the plain text colour. */
export function tone(u: number, c: Palette): string {
  if (u >= 0.9) return c.danger;
  if (u >= 0.6) return c.warn;
  return c.text2;
}

function resetLabel(ts: number | null, T: ReturnType<typeof useT>): string {
  if (!ts) return '';
  const ms = ts * 1000 - Date.now();
  if (ms <= 0) return T('limResetsNow');
  const h = Math.floor(ms / 3600000);
  if (h < 24) return T('limResetsIn', { h: String(h), m: String(Math.floor((ms % 3600000) / 60000)) });
  const d = new Date(ts * 1000);
  return T('limResetsAt', { when: `${d.toLocaleDateString(appLocale(), { weekday: 'short' })} ${d.toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit', hour12: false })}` });
}

/** How long ago the tool last measured. Shown because these numbers are only
 *  refreshed while a turn runs: after an idle hour the ring is a memory, not a
 *  reading, and saying so costs one line. */
function ageLabel(at: number | undefined, T: ReturnType<typeof useT>): string {
  if (!at) return '';
  const m = Math.floor((Date.now() / 1000 - at) / 60);
  if (m < 2) return T('limMeasuredNow');
  if (m < 60) return T('limMeasuredM', { m: String(m) });
  return T('limMeasuredH', { h: String(Math.floor(m / 60)) });
}

/** What the chat header wears: the plan being spent, a dot for the
 *  connection, and a ring for how much of the fullest window is gone. The
 *  whole chip is the tap target — a 30 pt ring beside a word is not one, and
 *  the word is the part the eye goes to. Until the tool has reported anything
 *  the ring is drawn empty, which is the difference between "you have used
 *  nothing" and "nobody has measured yet". A provider that never reports keeps
 *  the chip and loses only the ring. */
export function LimitsRing({ chatId, accountId, provider, label, sub, dot, onOpenChange, compact }: {
  chatId?: string; accountId?: string | null; provider?: string; label: string; sub?: string; dot: string;
  onOpenChange?: (open: boolean) => void;
  /** The ring alone, for a header whose middle is taken by something else (an
   *  agent's home chat, where the agent is). The card it opens is the same. */
  compact?: boolean;
}) {
  const T = useT();
  const c = useColors();
  const all = useStore((s) => s.limits);
  const accounts = useStore((s) => s.accounts);
  const locked = useStore((s) => s.locked);
  const busy = useStore((s) => (chatId ? !!s.busy[chatId] : false));
  const updateChat = useStore((s) => s.updateChat);
  const [open, setOpenState] = useState<Rect | null>(null);
  const [tick, setTick] = useState(0);
  const screen = useWindowDimensions();
  const setOpen = (r: Rect | null) => { if (!r) noteClosed(); setOpenState(r); onOpenChange?.(!!r); };
  React.useEffect(() => { if (locked && open) setOpen(null); }, [locked]); // eslint-disable-line react-hooks/exhaustive-deps
  const chip = useRef<View>(null);
  const key = accountId || `default-${provider ?? 'claude'}`;
  // The chip already names the account being spent, so this is where a reader
  // looks to change it. Only sign-ins that can actually run a turn are offered.
  const others = useMemo(
    () => (chatId ? accounts.filter((a) => a.provider === provider && a.logged_in) : []),
    [accounts, provider, chatId]);

  /** Moving a chat to another account starts a new thread there: a resume id
   *  belongs to one account's transcript store, and the daemon drops it on the
   *  way over. That is a whole conversation's memory, so it is asked first. */
  function switchTo(a: CliAccount) {
    const next = a.is_default ? null : a.id;
    const name = a.is_default ? T('useDefaultAccount') : a.label;
    setOpen(null);
    if ((accountId ?? null) === next) return;
    if (busy) { alert(T('acctSwitch'), T('acctSwitchBusy')); return; }
    alert(T('acctSwitch'), T('acctSwitchBody', { name }), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('acctSwitchGo'), onPress: () => {
          updateChat(chatId!, { account_id: next } as any).catch((e: any) => alert(T('error'), e.message));
        } },
    ]);
  }
  const nowMs = Date.now();
  const liveWindow = (w: LimitWindow) => typeof w.utilization === 'number' && (w.resets_at == null || w.resets_at * 1000 > nowMs);
  const windows = (all[key] ?? []).filter(liveWindow)
    .sort((a, b) => (b.utilization ?? 0) - (a.utilization ?? 0));
  const nextResetMs = useMemo(() => {
    let soonest = Infinity;
    for (const list of Object.values(all)) {
      for (const w of list ?? []) {
        if (w.resets_at != null && w.resets_at * 1000 > nowMs) soonest = Math.min(soonest, w.resets_at * 1000);
      }
    }
    return soonest;
  }, [all, nowMs]);
  React.useEffect(() => {
    if (!Number.isFinite(nextResetMs)) return;
    const delay = Math.min(2_147_483_647, Math.max(50, nextResetMs - Date.now() + 25));
    const timer = setTimeout(() => setTick((n) => n + 1), delay);
    return () => clearTimeout(timer);
  }, [nextResetMs, tick]);
  // Every window of one report is measured at the same instant, so a window
  // lagging the newest reading is one the tool has stopped reporting. A daemon
  // new enough to know that has already dropped it; against an older one the
  // row stays, and this is what stops it from reading as current.
  const newest = useMemo(
    () => windows.reduce((n, w) => Math.max(n, w.at ?? 0), 0), [windows]);
  // Claude reports its windows in a turn; Gemini's are read off `agy usage` (usage.py).
  const reports = !provider || provider === 'claude' || provider === 'gemini';

  const top: LimitWindow | undefined = windows[0];
  const pct = Math.max(0, Math.min(1, top?.utilization ?? 0));
  const col = top ? tone(pct, c) : c.faint;
  const r = 13.25, circ = 2 * Math.PI * r;
  const lineOpen = open ? c.lineStrong : c.line;
  // The card lists windows in the order the plan names them, not by how full.
  const ordered = useMemo(() => {
    const order = ['five_hour', 'seven_day', 'seven_day_opus', 'seven_day_sonnet', 'overage'];
    return [...windows].sort((a, b) => (order.indexOf(a.window) + 1 || 99) - (order.indexOf(b.window) + 1 || 99));
  }, [windows]);
  const measured = windows.reduce((m, w) => Math.max(m, w.at ?? 0), 0);
  // The ring alone, for a tool that reports no limits, would be an empty button.
  if (compact && !reports) return null;

  return (
    <>
      <Pressable ref={chip} hitSlop={6} accessibilityLabel={compact ? label : undefined}
        onPress={() => void measure(chip).then(setOpen)}
        style={compact ? { padding: 2 } : { flexDirection: 'row', alignItems: 'center', gap: 7, backgroundColor: c.card, borderWidth: 1, borderColor: lineOpen, borderRadius: 999,
                 paddingVertical: 4, paddingRight: reports ? 5 : 11, paddingLeft: 11, boxShadow: open ? undefined : c.shadow.pill, maxWidth: 240 }}>
        {!compact && <Dot color={dot} size={7} />}
        {!compact && <Text numberOfLines={1} style={{ fontSize: 14, fontWeight: '600' }}>{label}</Text>}
        {!compact && !!sub && <Text numberOfLines={1} style={{ fontSize: 13, color: c.muted, flexShrink: 1 }}>{sub}</Text>}
        {reports && (
          <View style={{ width: 30, height: 30, alignItems: 'center', justifyContent: 'center' }}>
            <Svg width={30} height={30} viewBox="0 0 30 30" style={StyleSheet.absoluteFill}>
              <Circle cx="15" cy="15" r={r} fill="none" stroke={lineOpen} strokeWidth={3.5} />
              {top && <Circle cx="15" cy="15" r={r} fill="none" stroke={col} strokeWidth={3.5}
                strokeDasharray={`${circ * pct} ${circ}`} transform="rotate(-90 15 15)" />}
            </Svg>
            <Text mono style={{ fontSize: 9, fontWeight: '600', color: col }}>{top ? Math.round(pct * 100) : '–'}</Text>
          </View>
        )}
      </Pressable>

      {open && !locked && (
      <Layer onRequestClose={() => setOpen(null)}>
        <Pressable style={StyleSheet.absoluteFill} onPress={() => setOpen(null)} />
        {(
          // Under the ring when it is up in a header, over it when it sits
          // beside the composer's model pill at the foot of the screen.
          <View style={{ position: 'absolute', ...(open.y > screen.height / 2 ? { bottom: screen.height - open.y + 12 } : { top: open.y + open.height + 32 }), left: 16, right: 16, backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong,
                         borderRadius: 16, padding: 16, gap: 14, boxShadow: c.shadow.menu }}>
            <View style={{ flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between' }}>
              <Text style={{ fontSize: 15, fontWeight: '600' }}>{T('limTitle')}</Text>
              {!!measured && <Text mono style={{ fontSize: 11, color: c.faint }}>{ageLabel(measured, T)}</Text>}
            </View>
            {ordered.length === 0 && <Text style={{ fontSize: 13, color: c.muted, lineHeight: 19 }}>{T('limNone')}</Text>}
            {ordered.map((w, i) => {
              const p = Math.max(0, Math.min(1, w.utilization ?? 0));
              const t = tone(p, c);
              return (
                <View key={w.window} style={{ gap: 6 }}>
                  <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                    <Text style={{ fontSize: 13 }}>{NAME[w.window] ? T(NAME[w.window]) : w.window}</Text>
                    <Text mono style={{ fontSize: 13, color: t }}>{Math.round(p * 100)}%</Text>
                  </View>
                  <View style={{ height: 5, borderRadius: 3, backgroundColor: c.lineStrong }}>
                    <View style={{ width: `${p * 100}%`, height: '100%', borderRadius: 3, backgroundColor: t }} />
                  </View>
                  {(!!w.resets_at || i === 0 || newest - (w.at ?? 0) > 60) && (
                    <Text style={{ fontSize: 12, color: c.faint }}>
                      {/* When it resets, and how old the reading is — the second
                          on the top row, which is the one the ring draws, and on
                          any row a newer report has stopped mentioning. Those
                          are the two cases where "when" explains the number. */}
                      {w.resets_at ? resetLabel(w.resets_at, T) : ''}
                      {i === 0 || newest - (w.at ?? 0) > 60
                        ? `${w.resets_at ? ' · ' : ''}${ageLabel(w.at, T)}` : ''}
                    </Text>
                  )}
                </View>
              );
            })}
            {others.length > 1 && (
              <>
                <View style={{ height: 1, backgroundColor: c.lineStrong }} />
                <Text mono style={{ fontSize: 11, letterSpacing: em(11, 0.08), textTransform: 'uppercase', color: c.faint }}>{T('acctForChat')}</Text>
                <View style={{ gap: 2 }}>
                  {others.map((a) => {
                    const on = (accountId ?? null) === (a.is_default ? null : a.id);
                    const util = (all[a.id] ?? []).filter(liveWindow).reduce((m, w) => Math.max(m, w.utilization ?? 0), 0);
                    const plan = (a.detail.split(' · ').pop() || '').trim();
                    const extra = [plan, !on && util ? `${Math.round(util * 100)}%` : ''].filter(Boolean).join(' · ');
                    return (
                      <Pressable key={a.id} onPress={() => switchTo(a)} style={{ flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 8 }}>
                        <Text numberOfLines={1} style={{ fontSize: 14, flex: 1, color: on ? c.ink : c.muted }}>
                          {a.is_default ? T('useDefaultAccount') : a.label}
                          {!!extra && <Text style={{ color: c.faint }}> · {extra}</Text>}
                        </Text>
                        {on && <Icon name="check" size={18} weight={400} />}
                      </Pressable>
                    );
                  })}
                </View>
                <Text style={{ fontSize: 12, color: c.faint, lineHeight: 12 * 1.4 }}>{T('acctSwitchHint')}</Text>
              </>
            )}
          </View>
        )}
      </Layer>
      )}
    </>
  );
}
